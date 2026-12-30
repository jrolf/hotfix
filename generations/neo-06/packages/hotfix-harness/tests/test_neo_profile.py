"""The NEO-06 parameter surface resolves to neo-04b values until a profile moves a setting."""

import os
import unittest

from hotfix_harness.neo.policy import policy_for
from hotfix_harness.neo.profile import (
    BASE_EVAL,
    BASE_INTERACTIVE,
    PROFILES,
    SURFACE_SETTINGS,
    resolve_profile,
    resolve_settings,
)


# The table in the build plan, section 1.1. These are the neo-04b values.
_EVAL_TABLE = {
    "frame": "classic",
    "skills_deck": "none",
    "convergence_clock": True,
    "clock_write_deadline": 0.35,
    "clock_write_grace_steps": 6,
    "clock_idle_notice": 0.10,
    "clock_idle_stop": 0.15,
    "clock_cap_notice": 0.50,
    "clock_cap_stop": 0.60,
    "single_file_write_deadline": False,
    "budget_warn_fraction": 0.85,
    "max_steps": 60,
    "shell_default_wait_s": 20,
    "shell_wait_cap_s": 120,
    "writable_clones": True,
    "auto_clone": True,
    "auto_clone_explore_steps": 14,
    "clone_context": "warm",
    "max_parallel_clones": 3,
    "max_clones_per_request": 6,
    "clone_max_steps": 12,
    "clones_at_reply": "stop",
    "delegate_wall_fraction": 0.75,
    "elide_at_fraction": 0.80,
    "elide_to_fraction": 0.50,
    "keep_recent_steps": 6,
    "land_write": True,
    "require_change": True,
    "protect_baseline_tests": True,
    "look_before_delegate": False,
    "read_before_overwrite": False,
    "ledger_shell_reads": False,
    "close_sweep": False,
    "play_scout": False,
    "play_draft": False,
    "play_split": False,
    "play_race": False,
    "play_review": False,
    "specialists": [],
    "plan_board": False,
    "visible_check_required": False,
    "reproduction_check": False,
    "cold_review": False,
    "assurance_authority": "shadow",
    "spend_ceiling": 1.0,
    "branch_budget_share": 1.0,
    "branch_min_share": 0.15,
}

_INTERACTIVE_TABLE = dict(_EVAL_TABLE)
_INTERACTIVE_TABLE.update({
    "frame": "delegate_first",
    "skills_deck": "all",
    "max_steps": 200,
    "clones_at_reply": "outlive",
    "require_change": False,
    "protect_baseline_tests": False,
})

_MODEL_MARKERS = (
    "qwen",
    "deepseek",
    "nemotron",
    "gpt-oss",
    "gemma",
    "inkling",
    "openai/",
    "google/",
    "nvidia/",
)


class NeoProfileTests(unittest.TestCase):
    """The base profile is neo-04b, and every later row stays on the known surface."""

    def test_base_eval_settings_equal_neo_04b(self):
        """Resolved eval settings for neo-06 equal the plan table."""
        settings = resolve_settings({"profile": "eval", "neo_profile": "neo-06"})
        self.assertEqual(resolve_profile({"profile": "eval", "neo_profile": "neo-06"}), "neo-06")
        for key, value in _EVAL_TABLE.items():
            self.assertEqual(settings[key], value, key)

    def test_base_interactive_settings_equal_neo_04b(self):
        """Resolved interactive settings for neo-06 equal the plan table."""
        settings = resolve_settings({"profile": "interactive", "neo_profile": "neo-06"})
        for key, value in _INTERACTIVE_TABLE.items():
            self.assertEqual(settings[key], value, key)

    def test_old_force_clones_setting_sets_both_halves(self):
        """The old combined switch still turns writable clones and auto-clone off together."""
        settings = resolve_settings({"profile": "eval", "neo_force_clones": False})
        self.assertFalse(settings["writable_clones"])
        self.assertFalse(settings["auto_clone"])
        self.assertFalse(settings["neo_force_clones"])
        policy = policy_for({"profile": "eval", "neo_force_clones": False})
        self.assertFalse(policy["writable_clones"])
        self.assertFalse(policy["auto_clone"])

    def test_profile_differences_apply_after_the_base_and_before_config(self):
        """A profile difference overrides the base, and a config key overrides the profile."""
        original = dict(PROFILES["neo-06"]["eval"])
        PROFILES["neo-06"]["eval"]["max_steps"] = 40
        try:
            after_profile = resolve_settings({"profile": "eval", "neo_profile": "neo-06"})
            self.assertEqual(after_profile["max_steps"], 40)
            after_config = resolve_settings({"profile": "eval", "neo_profile": "neo-06", "neo_max_steps": 12})
            self.assertEqual(after_config["max_steps"], 12)
        finally:
            PROFILES["neo-06"]["eval"].clear()
            PROFILES["neo-06"]["eval"].update(original)

    def test_every_profile_names_only_known_settings(self):
        """A profile row may only name settings the surface already holds."""
        known = set(SURFACE_SETTINGS)
        for profile_id, row in PROFILES.items():
            for kind in ("eval", "interactive"):
                for key in (row.get(kind) or {}):
                    self.assertIn(key, known, "%s %s names unknown setting %s" % (profile_id, kind, key))

    def test_no_profile_names_a_model(self):
        """The surface is model-blind. A family or vendor name in profile.py is a defect."""
        path = os.path.join(os.path.dirname(__file__), "..", "src", "hotfix_harness", "neo", "profile.py")
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read().lower()
        for marker in _MODEL_MARKERS:
            self.assertNotIn(marker, text, marker)

    def test_variant_settings_match_the_table(self):
        """Each variant moves only the first-build settings from the plan table."""
        spark = resolve_settings({"profile": "eval", "neo_profile": "neo-06a"})
        self.assertEqual(spark["frame"], "lean")
        self.assertEqual(spark["clock_write_deadline"], 0.25)
        self.assertEqual(spark["clock_idle_notice"], 0.07)
        self.assertEqual(spark["clock_idle_stop"], 0.10)
        self.assertEqual(spark["clock_cap_notice"], 0.38)
        self.assertEqual(spark["clock_cap_stop"], 0.45)
        self.assertFalse(spark["auto_clone"])
        self.assertTrue(spark["writable_clones"])
        self.assertEqual(spark["skills_deck"], "spark")
        self.assertEqual(spark["spend_ceiling"], 1.0)
        flame = resolve_settings({"profile": "eval", "neo_profile": "neo-06b"})
        self.assertEqual(flame["frame"], "classic")
        self.assertEqual(flame["clock_write_deadline"], 0.35)
        self.assertFalse(flame["auto_clone"])
        self.assertEqual(flame["skills_deck"], "flame")
        self.assertEqual(flame["spend_ceiling"], 1.5)
        blaze = resolve_settings({"profile": "eval", "neo_profile": "neo-06c"})
        self.assertEqual(blaze["frame"], "conductor")
        self.assertEqual(blaze["clock_write_deadline"], 0.45)
        self.assertEqual(blaze["clock_idle_stop"], 0.25)
        self.assertEqual(blaze["clock_cap_stop"], 0.80)
        self.assertFalse(blaze["auto_clone"])
        self.assertEqual(blaze["skills_deck"], "blaze")
        self.assertEqual(blaze["spend_ceiling"], 4.0)
        spark_i = resolve_settings({"profile": "interactive", "neo_profile": "neo-06a"})
        self.assertEqual(spark_i["frame"], "lean")
        self.assertEqual(spark_i["skills_deck"], "spark")
        self.assertTrue(spark_i["auto_clone"])

    def test_policy_for_matches_resolve_settings(self):
        """policy_for is the surface. Callers that still import it see the same dict."""
        self.assertEqual(policy_for({"profile": "eval"})["frame"], resolve_settings({"profile": "eval"})["frame"])
        self.assertEqual(BASE_EVAL["max_steps"], 60)
        self.assertEqual(BASE_INTERACTIVE["max_steps"], 200)


if __name__ == "__main__":
    unittest.main()
