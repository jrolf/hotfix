"""Pin the certified V7A harness defaults that ship to new installs.

V7A is the built-in harness generation until another generation beats it on
SAGE-50-V1. The V7B experiment (parked on branch ``v7b``) raised output ceilings
and turned these gates off; these tests fail if any of that leaks back into the
default configuration.
"""

import os
import tempfile
import unittest

from hotfix_harness import HARNESS_GENERATION, HARNESS_ID
from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.roles.draft_gate import check_executor_draft_gate
from hotfix_harness.tools.bash_scoped import make_bash_scoped_tool


class TestV7aPinnedDefaults(unittest.TestCase):
    """Verify the identity, output ceilings, and circuit breakers match certified V7A."""

    def test_identity_is_v7g(self):
        """This tree reports itself as V7G so it can run side by side with V7A."""
        self.assertEqual(HARNESS_GENERATION, "HFX-V7G")
        self.assertEqual(HARNESS_ID, "hfx-v7g")

    def test_role_output_ceilings_match_v7a(self):
        """Builder and debugger stay at 10240 tokens and the verifier at 4096 (V7B raised them)."""
        ceilings = DEFAULT_CONFIG["role_max_output_tokens"]
        self.assertEqual(ceilings["builder"], 10240)
        self.assertEqual(ceilings["debugger"], 10240)
        self.assertEqual(ceilings["verifier"], 4096)

    def test_default_config_enforces_draft_gate_and_recon_redirect(self):
        """Lane B draft cap and the third consecutive recon shell call both block.

        An experiment that turned both off saw Lane B builders read and run shell
        until the budget ended and leave an empty diff. These are the circuit breaker.
        """
        self.assertTrue(DEFAULT_CONFIG["enable_executor_draft_gate"])
        self.assertEqual(DEFAULT_CONFIG["bash_recon_max_consecutive"], 2)

        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "mod.py")
            with open(sample, "w", encoding="utf-8") as handle:
                handle.write("x = 1\ny = 2\n")
            cfg = load_config(cwd=tmp, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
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
