"""Unit tests for Hotfix V7b Slice S4 (draft gate and recon redirect disabled by default)."""

import os
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.roles.draft_gate import check_executor_draft_gate
from hotfix_harness.tools.bash_scoped import make_bash_scoped_tool


class TestV7bSlice4GatesDefaultOff(unittest.TestCase):
    """Verify DRAFT_GATE_LOCKED and RECON_REDIRECT are off by default under eval enforcement."""

    def test_default_config_never_triggers_draft_gate_or_recon_redirect(self):
        """20 consecutive read-only builder steps and 5 recon shell calls are never blocked."""
        self.assertFalse(DEFAULT_CONFIG["enable_executor_draft_gate"])
        self.assertEqual(DEFAULT_CONFIG["bash_recon_max_consecutive"], 0)

        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "mod.py")
            with open(sample, "w", encoding="utf-8") as handle:
                handle.write("x = 1\ny = 2\n")
            cfg = load_config(cwd=tmp, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})

            for step in range(1, 21):
                err = check_executor_draft_gate(
                    config=cfg,
                    role_name="builder",
                    has_draft=False,
                    consecutive_readonly_steps=step,
                    own_tokens=300000,
                    stage_token_limit=500000,
                    tool_name="read_slice",
                    has_evidence_pointers=True,
                )
                self.assertEqual(err, "")

            bash_tool = make_bash_scoped_tool({"cwd": tmp, "config": cfg})
            for _ in range(5):
                out = bash_tool.fn(command="sed -n '1,2p' mod.py")
                self.assertIn("[exit_code=0]", out)
                self.assertNotIn("RECON_REDIRECT", out)


if __name__ == "__main__":
    unittest.main()
