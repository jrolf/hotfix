"""Config checks."""

import unittest

from lantern.config import reset_hour, store_path
from lantern.errors import ConfigError


class ConfigTests(unittest.TestCase):
    def test_default_reset_hour(self):
        self.assertEqual(reset_hour(21), 21)

    def test_bad_reset_hour(self):
        with self.assertRaises(ConfigError):
            reset_hour(99)

    def test_store_override(self):
        path = store_path("/tmp/lantern-tasks.json")
        self.assertTrue(path.endswith("lantern-tasks.json"))
