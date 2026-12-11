"""Unit tests for Hotfix V7b Slice S5 (shell guard false positives and per-trial MPLCONFIGDIR)."""

import os
import sys
import tempfile
import unittest

from hotfix_harness.config import load_config
from hotfix_harness.tools.bash_scoped import _execute_scrubbed_shell, calibrate_bash_command


class TestV7bSlice5ShellGuards(unittest.TestCase):
    """Verify V7b shell guard false-positive fixes and Matplotlib scratch isolation."""

    def test_site_packages_read_with_null_redirect_allowed_but_copy_blocked(self):
        """Read-only `2>&1` / `> /dev/null` mentioning site-packages is allowed; `cp` is blocked."""
        with tempfile.TemporaryDirectory() as ws:
            cfg = load_config(cwd=ws, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            ok_cmd = 'python -c "import sys; print(sys.path)" 2>&1 | grep site-packages'
            self.assertEqual(calibrate_bash_command(ok_cmd, ws, config=cfg), "")

            bad_cmd = "cp x.py /opt/venv/lib/python3.12/site-packages/pkg/x.py"
            refusal = calibrate_bash_command(bad_cmd, ws, config=cfg)
            self.assertIn("CALIBRATION_REFUSED", refusal)

    def test_own_workspace_paths_allowed_but_external_and_meta_blocked(self):
        """Own absolute/private cwd paths are allowed; external host scans and metadata are blocked."""
        with tempfile.TemporaryDirectory() as ws:
            cfg = load_config(cwd=ws, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            abs_ws = os.path.abspath(ws)
            priv_ws = abs_ws if abs_ws.startswith("/private/") else "/private" + abs_ws

            self.assertEqual(calibrate_bash_command("ls %s/src" % abs_ws, ws, config=cfg), "")
            self.assertEqual(calibrate_bash_command("cat %s/TASK.md" % priv_ws, ws, config=cfg), "")

            self.assertIn("CALIBRATION_REFUSED", calibrate_bash_command("ls /Users/someone/data", ws, config=cfg))
            self.assertIn(
                "CALIBRATION_REFUSED",
                calibrate_bash_command("cat ../../sage_raw/bigcodebench/hard.jsonl", ws, config=cfg),
            )
            self.assertIn(
                "CALIBRATION_REFUSED",
                calibrate_bash_command("cat .sage_baseline_tests.json", ws, config=cfg),
            )

    def test_scratch_dir_sets_mplconfigdir_and_agg_backend(self):
        """_execute_scrubbed_shell sets MPLCONFIGDIR inside scratch_dir and MPLBACKEND=Agg."""
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            cmd = '%s -c "import os; print(os.environ.get(\'MPLCONFIGDIR\')); print(os.environ.get(\'MPLBACKEND\'))"' % sys.executable
            rc, out = _execute_scrubbed_shell(cmd, cwd=ws, scratch_dir=scratch)
            self.assertEqual(rc, 0)
            lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            self.assertEqual(lines[0], os.path.join(scratch, "mplconfig"))
            self.assertEqual(lines[1], "Agg")


if __name__ == "__main__":
    unittest.main()
