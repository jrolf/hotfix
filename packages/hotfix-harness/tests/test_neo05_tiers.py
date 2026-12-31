"""Tier names resolve to generations, pins store the typed tier, and a tier cannot equal a generation id."""

import os
import tempfile
import unittest

from hotfix_harness.generations import (
    current_pin,
    normalize_generation_id,
    resolve_tier,
    save_harness_pin,
)


class TierNameTests(unittest.TestCase):
    """A tier is a pointer. A generation id is an exact pin."""

    def test_tier_resolves_and_generation_id_resolves(self):
        self.assertEqual(resolve_tier("hfx-spark"), "neo-05a")
        self.assertEqual(normalize_generation_id("hfx-flame"), "neo-05b")
        self.assertEqual(normalize_generation_id("neo-05c"), "neo-05c")
        self.assertEqual(normalize_generation_id("neo-04b"), "neo-04b")

    def test_a_tier_name_equal_to_a_generation_id_is_refused(self):
        self.assertEqual(resolve_tier("neo-05a"), "")
        self.assertEqual(resolve_tier("hfx-v7b"), "")

    def test_the_pin_stores_the_typed_tier_name(self):
        home = tempfile.mkdtemp()
        written = save_harness_pin("hfx-blaze", home_dir=home)
        self.assertEqual(written, "hfx-blaze")
        self.assertEqual(current_pin(home_dir=home), "hfx-blaze")
        self.assertEqual(normalize_generation_id(current_pin(home_dir=home)), "neo-05c")


if __name__ == "__main__":
    unittest.main()
