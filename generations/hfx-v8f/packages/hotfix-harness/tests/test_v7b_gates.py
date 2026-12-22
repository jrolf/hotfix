"""Unit tests for Hotfix V7b Slice S4 (draft gate and recon redirect kept on)."""

import os
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.roles.draft_gate import check_executor_draft_gate
from hotfix_harness.tools.bash_scoped import make_bash_scoped_tool


class TestV7bSlice4GatesStayOn(unittest.TestCase):
    """Verify DRAFT_GATE_LOCKED and RECON_REDIRECT stay on under the V7b defaults.

    Phase 1 turned both off. Lane B builders then read and ran shell until the
    budget ended and left an empty diff. These defaults are the circuit breaker.
    """

    def test_default_config_enforces_draft_gate_and_recon_redirect(self):
        """Lane B draft cap and the third consecutive recon shell call both block."""
        self.assertTrue(DEFAULT_CONFIG["enable_executor_draft_gate"])
        self.assertEqual(DEFAULT_CONFIG["bash_recon_max_consecutive"], 2)

        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "mod.py")
            with open(sample, "w", encoding="utf-8") as handle:
                handle.write("x = 1\ny = 2\n")
            cfg = load_config(cwd=tmp, overrides={
                "bare": True,
                "profile": "eval",
                "eval_enforcement": True,
                "enable_v8f_recon_translation": False,
            })
            self.assertTrue(cfg["enable_executor_draft_gate"])
            self.assertEqual(cfg["bash_recon_max_consecutive"], 2)

            # One step under the Lane B cap (default 8) is still open.
            under = check_executor_draft_gate(
                config=cfg,
                role_name="builder",
                has_draft=False,
                consecutive_readonly_steps=7,
                own_tokens=1000,
                stage_token_limit=500000,
                tool_name="read_slice",
                has_evidence_pointers=True,
            )
            self.assertEqual(under, "")

            # The Lane B cap forces the first edit. Schemas stay frozen; the call is rejected.
            locked = check_executor_draft_gate(
                config=cfg,
                role_name="builder",
                has_draft=False,
                consecutive_readonly_steps=8,
                own_tokens=1000,
                stage_token_limit=500000,
                tool_name="read_slice",
                has_evidence_pointers=True,
            )
            self.assertIn("DRAFT_GATE_LOCKED", locked)

            # A real edit unlocks the same read immediately.
            unlocked = check_executor_draft_gate(
                config=cfg,
                role_name="builder",
                has_draft=True,
                consecutive_readonly_steps=20,
                own_tokens=300000,
                stage_token_limit=500000,
                tool_name="read_slice",
                has_evidence_pointers=True,
            )
            self.assertEqual(unlocked, "")

            bash_tool = make_bash_scoped_tool({"cwd": tmp, "config": cfg})
            first = bash_tool.fn(command="sed -n '1,2p' mod.py")
            second = bash_tool.fn(command="sed -n '1,2p' mod.py")
            third = bash_tool.fn(command="sed -n '1,2p' mod.py")
            self.assertIn("[exit_code=0]", first)
            self.assertNotIn("RECON_REDIRECT", first)
            self.assertIn("[exit_code=0]", second)
            self.assertNotIn("RECON_REDIRECT", second)
            self.assertIn("RECON_REDIRECT", third)


if __name__ == "__main__":
    unittest.main()
