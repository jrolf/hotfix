"""The NEO-06 parameter surface: the base never branches, and the variants differ by propensity."""

import os
import unittest

from hotfix_harness.neo.policy import policy_for
from hotfix_harness.neo.profile import (
    BASE_EVAL,
    BASE_INTERACTIVE,
    DEFAULT_DOUBT_WEIGHTS,
    PROFILES,
    SURFACE_SETTINGS,
    resolve_profile,
    resolve_settings,
)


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
    "budget_warn_fraction": 0.85,
    "max_steps": 200,
    "shell_default_wait_s": 20,
    "shell_wait_cap_s": 120,
    "writable_clones": True,
    "auto_clone": False,
    "auto_clone_explore_steps": 14,
    "clone_context": "cold",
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
    "specialists": [],
    "plan_board": False,
    "branch_threshold": 2.0,
    "branch_max_attempts": 1,
    "branch_min_token_fraction": 0.35,
    "branch_parallel": False,
    "referee_min_token_fraction": 0.06,
    "referee_max_steps": 12,
    "max_reply_tokens": 10000,
}

_INTERACTIVE_TABLE = dict(_EVAL_TABLE)
_INTERACTIVE_TABLE.update({
    "frame": "delegate_first",
    "skills_deck": "all",
    "max_steps": 200,
    "clones_at_reply": "outlive",
    "require_change": False,
    "protect_baseline_tests": False,
    "auto_clone": True,
    "clone_context": "warm",
    "max_reply_tokens": 0,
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

_BRANCH_SETTINGS = (
    "branch_threshold",
    "branch_max_attempts",
    "branch_min_token_fraction",
    "referee_min_token_fraction",
    "referee_max_steps",
    "doubt_weights",
    "max_reply_tokens",
    "branch_parallel",
)


class NeoProfileTests(unittest.TestCase):
    """The base never branches, and every later row stays on the known surface."""

    def test_base_eval_settings_equal_the_plan_table(self):
        """Resolved eval settings for neo-06 equal the plan table."""
        settings = resolve_settings({"profile": "eval", "neo_profile": "neo-06"})
        self.assertEqual(resolve_profile({"profile": "eval", "neo_profile": "neo-06"}), "neo-06")
        for key, value in _EVAL_TABLE.items():
            self.assertEqual(settings[key], value, key)
        self.assertEqual(settings["doubt_weights"], DEFAULT_DOUBT_WEIGHTS)

    def test_base_interactive_settings_equal_the_plan_table(self):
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
        """The three eval rows share frame and clock and differ in propensity."""
        spark = resolve_settings({"profile": "eval", "neo_profile": "neo-06a"})
        flame = resolve_settings({"profile": "eval", "neo_profile": "neo-06b"})
        blaze = resolve_settings({"profile": "eval", "neo_profile": "neo-06c"})
        for row in (spark, flame, blaze):
            self.assertEqual(row["frame"], "lean")
            self.assertEqual(row["clock_write_deadline"], 0.20)
            self.assertEqual(row["clock_idle_notice"], 0.07)
            self.assertEqual(row["clock_idle_stop"], 0.10)
            self.assertEqual(row["clock_cap_notice"], 0.25)
            self.assertEqual(row["clock_cap_stop"], 0.30)
            self.assertEqual(row["skills_deck"], "none")
            self.assertEqual(row["specialists"], [])
        self.assertEqual(spark["branch_threshold"], 0.95)
        self.assertEqual(spark["branch_max_attempts"], 2)
        self.assertEqual(flame["branch_threshold"], 0.75)
        self.assertEqual(flame["branch_max_attempts"], 2)
        self.assertEqual(blaze["branch_threshold"], 0.05)
        self.assertEqual(blaze["branch_max_attempts"], 3)
        spark_i = resolve_settings({"profile": "interactive", "neo_profile": "neo-06a"})
        self.assertEqual(spark_i["frame"], "lean")
        self.assertEqual(spark_i["skills_deck"], "spark")
        flame_i = resolve_settings({"profile": "interactive", "neo_profile": "neo-06b"})
        self.assertEqual(flame_i["frame"], "delegate_first")
        self.assertEqual(flame_i["skills_deck"], "flame")
        blaze_i = resolve_settings({"profile": "interactive", "neo_profile": "neo-06c"})
        self.assertEqual(blaze_i["frame"], "conductor")
        self.assertEqual(blaze_i["skills_deck"], "blaze")

    def test_base_never_branches(self):
        """A threshold above 1 means the base never starts a second attempt."""
        settings = resolve_settings({"profile": "eval", "neo_profile": "neo-06"})
        self.assertGreater(settings["branch_threshold"], 1.0)
        self.assertEqual(settings["branch_max_attempts"], 1)

    def test_interactive_paths_stay_open_unless_the_person_confines_them(self):
        """Interactive sessions may leave the workspace. A setting can confine them."""
        opened = resolve_settings({"profile": "interactive", "neo_profile": "neo-06b"})
        self.assertFalse(opened["confine_to_workspace"])
        confined = resolve_settings({
            "profile": "interactive",
            "neo_profile": "neo-06b",
            "neo_confine_to_workspace": True,
        })
        self.assertTrue(confined["confine_to_workspace"])
        eval_settings = resolve_settings({"profile": "eval", "neo_profile": "neo-06b"})
        self.assertTrue(eval_settings["confine_to_workspace"])

    def test_every_surface_setting_is_read_by_code(self):
        """Each surface name appears quoted in a .py file other than profile.py.

        Branch settings may be unread until Phase 5 wires them. Until then this
        test still requires every other surface name to be read.
        """
        pkg = os.path.join(os.path.dirname(__file__), "..", "src", "hotfix_harness")
        texts = []
        for dirpath, _dirs, files in os.walk(pkg):
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                if os.path.basename(path) == "profile.py":
                    continue
                with open(path, "r", encoding="utf-8") as handle:
                    texts.append(handle.read())
        blob = "\n".join(texts)
        missing = []
        for name in SURFACE_SETTINGS:
            if name in _BRANCH_SETTINGS:
                continue
            quoted = '"%s"' % name
            alt = "'%s'" % name
            if quoted not in blob and alt not in blob:
                missing.append(name)
        self.assertEqual(missing, [])

    def test_policy_for_matches_resolve_settings(self):
        """policy_for is the surface. Callers that still import it see the same dict."""
        self.assertEqual(policy_for({"profile": "eval"})["frame"], resolve_settings({"profile": "eval"})["frame"])
        self.assertEqual(BASE_EVAL["max_steps"], 200)
        self.assertEqual(BASE_INTERACTIVE["max_steps"], 200)


if __name__ == "__main__":
    unittest.main()
