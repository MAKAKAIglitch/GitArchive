import unittest

from gitarchive.updater import is_newer_version, _version_tuple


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


if __name__ == "__main__":
    unittest.main()
