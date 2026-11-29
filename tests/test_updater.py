import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gitarchive import updater
from gitarchive.updater import is_newer_version, _version_tuple


class FakeResponse(io.BytesIO):
    def __init__(self, payload, url):
        super().__init__(payload)
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def geturl(self):
        return self.url


class VersionComparisonTests(unittest.TestCase):
    def test_release_tag_with_v_prefix(self):
        self.assertEqual(_version_tuple("v1.0"), (1, 0, 0))

    def test_two_component_version(self):
        self.assertEqual(_version_tuple("0.2"), (0, 2, 0))

    def test_newer_release(self):
        self.assertTrue(is_newer_version("v1.1", "1.0.0"))

    def test_carbon_release_matches_application_version(self):
        self.assertFalse(is_newer_version("v1.0", "1.0.0"))

    def test_same_version_is_not_newer(self):
        self.assertFalse(is_newer_version("v1.0.0", "1.0.0"))

    def test_older_version_is_not_newer(self):
        self.assertFalse(is_newer_version("0.9.9", "1.0.0"))

    def test_unsupported_version_rejected(self):
        with self.assertRaises(ValueError):
            _version_tuple("latest")


class VerifiedDownloadTests(unittest.TestCase):
    def make_release(self, payload):
        digest = hashlib.sha256(payload).hexdigest()
        return {
            "tag_name": "v1.1",
            "name": "Carbon II",
            "body": "Release notes",
            "html_url": "https://github.com/MAKAKAIglitch/GitArchive/releases/tag/v1.1",
            "draft": False,
            "prerelease": False,
            "assets": [{
                "name": "GitArchive-Setup.exe",
                "state": "uploaded",
                "size": len(payload),
                "digest": f"sha256:{digest}",
                "browser_download_url": "https://github.com/MAKAKAIglitch/GitArchive/releases/download/v1.1/GitArchive-Setup.exe",
            }],
        }

    def test_download_is_saved_only_after_hash_verification(self):
        payload = b"test installer bytes"
        release = self.make_release(payload)
        response = FakeResponse(
            payload,
            "https://release-assets.githubusercontent.com/github-production-release-asset/test",
        )
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(updater, "_read_release_metadata", return_value=release), \
                 patch.object(updater, "_request", return_value=response):
                result = updater.check_and_download_update(Path(temporary))
            self.assertEqual(result.name, "Carbon II")
            self.assertEqual(result.installer_path.read_bytes(), payload)

    def test_hash_mismatch_rejects_download(self):
        payload = b"modified installer bytes"
        release = self.make_release(b"expected bytes")
        response = FakeResponse(
            payload,
            "https://release-assets.githubusercontent.com/github-production-release-asset/test",
        )
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(updater, "_read_release_metadata", return_value=release), \
                 patch.object(updater, "_request", return_value=response):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    updater.check_and_download_update(Path(temporary))
            self.assertEqual(list(Path(temporary).glob("*.exe")), [])

    def test_untrusted_redirect_is_rejected(self):
        payload = b"test installer bytes"
        release = self.make_release(payload)
        response = FakeResponse(payload, "https://example.invalid/payload.exe")
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(updater, "_read_release_metadata", return_value=release), \
                 patch.object(updater, "_request", return_value=response):
                with self.assertRaisesRegex(ValueError, "untrusted host"):
                    updater.check_and_download_update(Path(temporary))

    def test_missing_github_digest_is_rejected(self):
        release = self.make_release(b"test")
        release["assets"][0]["digest"] = None
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(updater, "_read_release_metadata", return_value=release):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    updater.check_and_download_update(Path(temporary))


if __name__ == "__main__":
    unittest.main()
