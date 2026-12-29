"""Playtest key states, paste_key refusal, and record scrubbing.

These tests use fake values and seeded draws. They do not mount the app,
start Docker, or call a model.
"""

import os
import random
import unittest

from hotfix_coder.playtest.driver import paste_key_allowed
from hotfix_coder.playtest.facts import scrub_secrets
from hotfix_coder.playtest.generate import build_first_run, build_first_setup
from hotfix_coder.playtest.world import key_state, product_hides_key


class KeyStateTests(unittest.TestCase):
    def test_old_no_key_is_none_and_a_missing_field_is_ready(self):
        """The old flag still means none. A normal session stays ready."""
        self.assertEqual(key_state({}), "ready")
        self.assertEqual(key_state({"world": {"no_key": True}}), "none")
        self.assertEqual(key_state({"world": {"key": "in_hand"}}), "in_hand")
        self.assertTrue(product_hides_key({"world": {"key": "in_hand"}}))
        self.assertFalse(product_hides_key({"world": {"key": "ready"}}))

    def test_paste_key_is_refused_outside_in_hand(self):
        """paste_key is refused when the scenario is not in_hand, even on an input."""
        field = type("Input", (), {})()
        self.assertFalse(paste_key_allowed({"world": {"key": "ready"}}, field))
        self.assertFalse(paste_key_allowed({"world": {"key": "none"}}, field))
        self.assertTrue(paste_key_allowed({"world": {"key": "in_hand"}}, field))
        self.assertFalse(paste_key_allowed({"world": {"key": "in_hand"}}, None))

    def test_scrub_replaces_the_exact_key_value(self):
        """A fake key is replaced with [key] and does not remain in the record."""
        fake = "sk-or-v1-playtestfakekey99"
        record = {"text": "pasted " + fake, "nested": [{"viewport": fake}]}
        cleaned = scrub_secrets(record, [fake])
        blob = str(cleaned)
        self.assertNotIn(fake, blob)
        self.assertIn("[key]", cleaned["text"])
        self.assertEqual(cleaned["nested"][0]["viewport"], "[key]")


class FirstLaunchKeyDrawTests(unittest.TestCase):
    def test_most_first_launch_draws_have_a_key(self):
        """Across 200 seeded draws, between 70% and 90% of first-launch sessions have a key."""
        have_key = 0
        total = 0
        rng = random.Random(11)
        for index in range(100):
            for builder in (build_first_run, build_first_setup):
                document = builder(rng, 10, index + 1)
                total += 1
                state = document["world"]["key"]
                self.assertIn(state, ("ready", "in_hand", "none"))
                self.assertTrue(document["world"]["first_run"])
                if state in ("ready", "in_hand"):
                    have_key += 1
        share = have_key / float(total)
        self.assertGreaterEqual(share, 0.70)
        self.assertLessEqual(share, 0.90)
        self.assertEqual(total, 200)
