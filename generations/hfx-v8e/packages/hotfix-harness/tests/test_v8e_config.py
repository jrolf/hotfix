"""V8E config defaults. Every clock and latch has a kill switch and a documented default."""

import unittest

from hotfix_harness.config import DEFAULT_CONFIG


class V8EConfigDefaultsTests(unittest.TestCase):
    """The V8E keys exist and carry the values the master plan names."""

    def test_kill_switches_default_on(self):
        switches = (
            "enable_v8e_shell_reaper",
            "enable_v8e_budget_ceiling",
            "enable_v8e_green_close",
            "enable_v8e_dwell_stall",
            "enable_v8e_signature_sweep",
            "enable_v8e_draft_nudge",
            "enable_v8e_output_budget",
        )
        for key in switches:
            self.assertTrue(DEFAULT_CONFIG.get(key), key)

    def test_clock_defaults(self):
        expected = {
            "v8e_shell_teardown_s": 3,
            "v8e_call_budget_share": 0.35,
            "v8e_explore_floor_s": 30,
            "v8e_check_floor_s": 60,
            "v8e_other_floor_s": 45,
            "v8e_green_close_extra_calls": 2,
            "v8e_post_green_check_cap_s": 60,
            "v8e_stall_min_readonly_turns": 8,
            "v8e_stall_min_stage_share": 0.15,
            "v8e_stall_scout_wall_s": 45,
            "v8e_stall_scout_max_iters": 4,
            "v8e_sweep_mode": "signature",
            "v8e_draft_nudge_share": 0.40,
            "v8e_output_budget_share": 0.25,
        }
        for key, value in expected.items():
            self.assertEqual(DEFAULT_CONFIG.get(key), value, key)

    def test_v8d_fallback_keys_remain(self):
        self.assertEqual(DEFAULT_CONFIG.get("v8d_scout_stall_turns"), 5)
        self.assertTrue(DEFAULT_CONFIG.get("v8d_critic_on_sweep_hits_only"))
        self.assertEqual(DEFAULT_CONFIG.get("v8d_blast_radius_files"), 3)
