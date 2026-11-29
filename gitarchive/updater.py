"""Safe background release checks and verified installer downloads for GitArchive.

The updater never executes an installer. It downloads only the named GitHub
Release asset, requires GitHub's SHA-256 digest, verifies it, and leaves
installation to an explicit user action.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from PySide6.QtCore import QObject, QRunnable, Signal

from . import __version__

REPOSITORY = "MAKAKAIglitch/GitArchive"
LATEST_RELEASE_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
INSTALLER_NAME = "GitArchive-Setup.exe"
MAX_INSTALLER_SIZE = 250 * 1024 * 1024
_USER_AGENT = "GitArchive-Updater"


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag: str
    name: str
    body: str
    release_url: str
    installer_path: Path


def _version_tuple(value: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", value.strip(), re.IGNORECASE)
    if not match:
        raise ValueError("Unsupported release version")
    return tuple(int(part or 0) for part in match.groups())


def is_newer_version(candidate: str, current: str) -> bool:
    return _version_tuple(candidate) > _version_tuple(current)


def _request(url: str, *, accept: str = "application/vnd.github+json"):
    request = Request(url, headers={
        "User-Agent": _USER_AGENT,
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    return urlopen(request, timeout=20)


def _trusted_download_host(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "github.com"
        or host.endswith(".githubusercontent.com")
    )


def _read_release_metadata() -> dict[str, Any]:
    with _request(LATEST_RELEASE_API) as response:
        if response.geturl() != LATEST_RELEASE_API:
            raise ValueError("GitHub release metadata redirected unexpectedly")
        payload = response.read(2 * 1024 * 1024 + 1)
    if len(payload) > 2 * 1024 * 1024:
        raise ValueError("GitHub release metadata is unexpectedly large")
    release = json.loads(payload.decode("utf-8"))
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        raise ValueError("GitHub did not return a stable release")
    return release


def check_and_download_update(download_dir: Path) -> UpdateInfo | None:
    release = _read_release_metadata()
    tag = str(release.get("tag_name") or "").strip()
    if not re.fullmatch(r"v?\d+\.\d+(?:\.\d+)?", tag, re.IGNORECASE):
        raise ValueError("Release tag does not contain a supported stable version")
    version = tag[1:] if tag.lower().startswith("v") else tag
    if not is_newer_version(version, __version__):
        return None

    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Release assets are missing")
    asset = next(
        (item for item in assets if isinstance(item, dict) and item.get("name") == INSTALLER_NAME),
        None,
    )
    if asset is None:
        raise ValueError(f"Release does not contain {INSTALLER_NAME}")
    if asset.get("state") != "uploaded":
        raise ValueError("GitHub release installer is not fully uploaded")

    digest = str(asset.get("digest") or "")
    digest_match = re.fullmatch(r"sha256:([0-9a-fA-F]{64})", digest)
    if not digest_match:
        raise ValueError("Release asset has no valid SHA-256 digest")
    expected_hash = digest_match.group(1).lower()

    try:
        size = int(asset.get("size", 0))
    except (TypeError, ValueError):
        size = 0
    if not 1 <= size <= MAX_INSTALLER_SIZE:
        raise ValueError("Installer size is outside the accepted limit")

    download_url = str(asset.get("browser_download_url") or "")
    parsed = urlparse(download_url)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        raise ValueError("Installer URL is not an official HTTPS GitHub release URL")
    expected_path = f"/{REPOSITORY}/releases/download/"
    if not parsed.path.startswith(expected_path):
        raise ValueError("Installer URL does not belong to the GitArchive release")

    safe_tag = tag.replace(".", "_")
    download_dir.mkdir(parents=True, exist_ok=True)
    destination = download_dir / f"GitArchive-{safe_tag}-Setup.exe"

    if destination.is_file() and destination.stat().st_size == size:
        hasher = hashlib.sha256()
        with destination.open("rb") as existing:
            for chunk in iter(lambda: existing.read(1024 * 1024), b""):
                hasher.update(chunk)
        if hasher.hexdigest() == expected_hash:
            return UpdateInfo(
                version=version,
                tag=tag,
                name=str(release.get("name") or tag),
                body=str(release.get("body") or ""),
                release_url=str(release.get("html_url") or ""),
                installer_path=destination,
            )

    temp_path: Path | None = None
    try:
        with _request(download_url, accept="application/octet-stream") as response:
            final_url = response.geturl()
            if not _trusted_download_host(final_url):
                raise ValueError("Installer download redirected to an untrusted host")
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix="gitarchive-update-", suffix=".part",
                dir=download_dir, delete=False,
            ) as temporary:
                temp_path = Path(temporary.name)
                hasher = hashlib.sha256()
                total = 0
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > size or total > MAX_INSTALLER_SIZE:
                        raise ValueError("Installer download exceeded the declared size")
                    hasher.update(chunk)
                    temporary.write(chunk)
                temporary.flush()
                os.fsync(temporary.fileno())
        if total != size:
            raise ValueError("Installer size does not match GitHub release metadata")
        if hasher.hexdigest() != expected_hash:
            raise ValueError("Installer SHA-256 verification failed")
        os.replace(temp_path, destination)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    return UpdateInfo(
        version=version,
        tag=tag,
        name=str(release.get("name") or tag),
        body=str(release.get("body") or ""),
        release_url=str(release.get("html_url") or ""),
        installer_path=destination,
    )


class UpdateSignals(QObject):
    completed = Signal(object, str)


class UpdateWorker(QRunnable):
    def __init__(self, download_dir: Path) -> None:
        super().__init__()
        self.download_dir = download_dir
        self.signals = UpdateSignals()

    def run(self) -> None:
        try:
            self.signals.completed.emit(
                check_and_download_update(self.download_dir), ""
            )
        except Exception as error:
            self.signals.completed.emit(None, str(error))
