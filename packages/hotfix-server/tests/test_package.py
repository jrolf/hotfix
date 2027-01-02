"""The empty package reports a version and imports on its own."""

import unittest

import hotfix_server


class PackageTests(unittest.TestCase):
    """The first contract of the new package: it is importable and versioned."""

    def test_version_is_a_non_empty_string(self):
        self.assertIsInstance(hotfix_server.__version__, str)
        self.assertTrue(hotfix_server.__version__)
