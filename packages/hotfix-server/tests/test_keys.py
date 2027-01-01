"""API key mint, shape check order, and digest."""

import unittest

from hotfix_server import keys


class KeyTests(unittest.TestCase):
    """Shape checks run length, then prefix, then characters."""

    def test_mint_has_the_required_shape(self):
        key = keys.mint()
        self.assertEqual(len(key), 41)
        self.assertTrue(key.startswith(keys.PREFIX))
        self.assertEqual(keys.shape_problem(key), "")

    def test_shape_problem_reports_the_first_failure(self):
        self.assertEqual(keys.shape_problem("short"), "length")
        self.assertEqual(keys.shape_problem("x" * 41), "prefix")
        bad = keys.PREFIX + ("a" * 32) + "-"
        self.assertEqual(len(bad), 41)
        self.assertEqual(keys.shape_problem(bad), "characters")

    def test_digest_is_stable_sha256_hex(self):
        first = keys.digest("hfx_key_" + ("a" * 33))
        second = keys.digest("hfx_key_" + ("a" * 33))
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertNotEqual(first, keys.digest("hfx_key_" + ("b" * 33)))
