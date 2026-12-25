"""V8F config defaults and identity. Every new behavior has a kill switch."""

import unittest

from hotfix_harness import HARNESS_ID
from hotfix_harness.config import DEFAULT_CONFIG


class V8FConfigDefaultsTests(unittest.TestCase):
    """The V8F keys exist and carry the values the master plan names."""

    def test_harness_id_is_v8f(self):
        self.assertEqual(HARNESS_ID, "hfx-v8f")

    def test_kill_switches_default_on(self):
        switches = (
            "enable_v8f_container_alias",
            "enable_v8f_recon_translation",
            "enable_v8f_definition_search",
            "enable_v8f_workspace_primer",
            "enable_v8f_verification_brief",
            "enable_v8f_ledger_handoff",
            "enable_v8f_background_scout",
            "enable_v8f_critic_evidence",
        )
        for key in switches:
            self.assertTrue(DEFAULT_CONFIG.get(key), key)

    def test_numeric_defaults(self):
        expected = {
            "v8f_definition_max_lines": 120,
            "v8f_primer_max_chars": 6000,
            "v8f_primer_file_max_chars": 4000,
        }
        for key, value in expected.items():
            self.assertEqual(DEFAULT_CONFIG.get(key), value, key)

    def test_v8e_fallback_keys_remain(self):
        # Off-path: V8E clocks stay in the config so a V8F switch set False
        # still has the V8E defaults to restore.
        self.assertTrue(DEFAULT_CONFIG.get("enable_v8e_output_budget"))
        self.assertEqual(DEFAULT_CONFIG.get("v8e_output_budget_share"), 0.25)
