"""V7c C4: refusals name their replacement, and the own-workspace false positive is gone.

The repeat-refusal escalation itself is covered in ``test_v7c_closing.py``; this file pins
the refusal texts and the host-scan masking (docs/HOTFIX_V7C_MASTER_PLAN.md C4).
"""

import os
import tempfile
import unittest

from hotfix_harness.roles.mmu_agent import extract_tool_error_code
from hotfix_harness.tools.bash_scoped import _mask_own_paths, calibrate_bash_command
from hotfix_harness.tools.common import ToolError, check_path_lease


EVAL_CFG = {"eval_enforcement": True, "profile": "eval"}


class V7cRefusalTests(unittest.TestCase):
    """Each refusal carries a code and the exact alternative."""

    def test_mask_own_paths_masks_workspace_and_scratch_spellings(self):
        """Workspace and scratch roots (with /private twins) become '.'; other paths stay."""
        cfg = {"scratch_root": "/private/var/folders/xy/scratch"}
        masked = _mask_own_paths("ls /work/app/src /var/folders/xy/scratch/t.py /Users/other", "/work/app", cfg)
        self.assertEqual(masked, "ls ./src ./t.py /Users/other")

    def test_listing_own_workspace_by_absolute_path_is_not_a_host_scan(self):
        """`ls <own workspace>` passes the guard; a scan of another home folder is still refused."""
        with tempfile.TemporaryDirectory() as tmp:
            workspace = os.path.join(tmp, "Users", "me", "app")
            os.makedirs(workspace)
            own = calibrate_bash_command("ls %s" % workspace, workspace, config=EVAL_CFG)
            self.assertFalse(own and "[CALIBRATION_REFUSED]" in own)

            foreign = calibrate_bash_command("grep -r key /Users/someone/else", workspace, config=EVAL_CFG)
            self.assertIn("[CALIBRATION_REFUSED]", foreign)
            self.assertIn("grep(pattern=..., path='.')", foreign)

    def test_protected_test_refusal_is_coded_and_names_the_scratch_route(self):
        """The write-lease refusal for a baseline test carries its code and the @scratch copy."""
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ToolError) as ctx:
                check_path_lease(
                    "tests/test_core.py",
                    allowed_paths=["**"],
                    cwd=tmp,
                    config={"protected_paths": ["tests/test_core.py"]},
                )
            message = str(ctx.exception)
            self.assertEqual(extract_tool_error_code(message), "PROTECTED_TEST_DENIED")
            self.assertIn("write(path='@scratch/test_core.py'", message)


if __name__ == "__main__":
    unittest.main()
