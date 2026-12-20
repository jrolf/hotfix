"""Anti-regression tests for historical V7 shell and path guard false positives.

Every case in this file corresponds to a documented false-positive refusal from the
SAGE-50 V7 matrix or interactive sessions. Keeping them green ensures guards remain
effect-based rather than brittle lexical heuristics.
"""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.tools.bash_scoped import calibrate_bash_command, make_bash_scoped_tool
from hotfix_harness.tools.common import normalize_rel_or_workspace_path


class GuardFalsePositiveTests(unittest.TestCase):
    """Verify historical false-positive commands pass pre-flight while real mutations are stopped."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cwd = self._tmp.name
        subprocess.run(["git", "init", "-q"], cwd=self.cwd, check=True)
        subprocess.run(["git", "config", "user.email", "test@hotfix.local"], cwd=self.cwd, check=True)
        subprocess.run(["git", "config", "user.name", "Hotfix Test"], cwd=self.cwd, check=True)
        os.makedirs(os.path.join(self.cwd, "tests", "admin_widgets"), exist_ok=True)
        with open(os.path.join(self.cwd, "tests", "admin_widgets", "tests.py"), "w", encoding="utf-8") as fh:
            fh.write("def test_ok():\n    assert True\n")
        with open(os.path.join(self.cwd, "public_tests.json"), "w", encoding="utf-8") as fh:
            json.dump([1, 2, 3], fh)
        with open(os.path.join(self.cwd, ".sage_baseline_tests.json"), "w", encoding="utf-8") as fh:
            json.dump(["tests/admin_widgets/tests.py", "public_tests.json"], fh)
        subprocess.run(["git", "add", "tests", "public_tests.json"], cwd=self.cwd, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=self.cwd, check=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _bash_tool(self, profile="eval"):
        cfg = dict(DEFAULT_CONFIG)
        cfg.update({
            "profile": profile,
            "eval_enforcement": profile == "eval",
            "protect_baseline_tests": True,
        })
        ctx = {"cwd": self.cwd, "config": cfg}
        return make_bash_scoped_tool(ctx)

    def test_running_protected_test_with_redirect_is_allowed(self):
        """Running a protected test with ``2>&1 | tail`` must not trigger PROTECTED_TEST_DENIED."""
        tool = self._bash_tool("eval")
        out = tool.fn(command="python3 -c \"print('ok')\" # tests/admin_widgets/tests.py 2>&1 | tail -20")
        self.assertNotIn("PROTECTED_TEST_DENIED", out)
        self.assertIn("[exit_code=0]", out)

    def test_reading_protected_json_fixture_allowed_while_real_write_reverted(self):
        """Reading ``public_tests.json`` in python succeeds; mutating it is reverted by SHA-256."""
        tool = self._bash_tool("eval")
        read_out = tool.fn(command="python3 -c \"import json; print(len(json.load(open('public_tests.json'))))\"")
        self.assertIn("[exit_code=0]", read_out)
        self.assertIn("3", read_out)

        mut_out = tool.fn(command="echo bad >> public_tests.json")
        self.assertIn("automatically reverted to HEAD", mut_out)
        with open(os.path.join(self.cwd, "public_tests.json"), "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), [1, 2, 3])

    def test_own_trial_cwd_under_var_folders_not_blocked_as_host_scan(self):
        """Listing a file inside the trial's own ``/var/folders/...`` cwd must pass in eval."""
        with open(os.path.join(self.cwd, "TASK.md"), "w", encoding="utf-8") as fh:
            fh.write("# Task\n")
        cfg = {"profile": "eval", "eval_enforcement": True}
        refusal = calibrate_bash_command("ls -la %s/TASK.md" % self.cwd, self.cwd, config=cfg)
        self.assertEqual(refusal, "")

    def test_site_packages_read_allowed_and_write_refused_in_eval(self):
        """Read-only site-packages inspection passes; actual writes to site-packages are refused."""
        cfg = {"profile": "eval", "eval_enforcement": True}
        self.assertEqual(
            calibrate_bash_command(
                "python3 -c \"import os, json; print(os.path.dirname(json.__file__))\"",
                self.cwd,
                config=cfg,
            ),
            "",
        )
        self.assertEqual(calibrate_bash_command("pip show pip", self.cwd, config=cfg), "")
        refusal = calibrate_bash_command("cp foo.py /usr/lib/python3/site-packages/bar.py", self.cwd, config=cfg)
        self.assertIn("CALIBRATION_REFUSED", refusal)

    def test_bounded_find_in_home_and_timeout_tail_allowed(self):
        """Bounded ``find ~ -maxdepth 2`` and ``timeout 5 tail -f`` are permitted."""
        cfg = {"profile": "interactive", "eval_enforcement": False}
        self.assertEqual(calibrate_bash_command("find ~ -maxdepth 2 -name \"pyproject.toml\"", self.cwd, config=cfg), "")
        self.assertEqual(calibrate_bash_command("timeout 5 tail -f /tmp/app.log", self.cwd, config=cfg), "")

    def test_normalize_preserves_dot_folders_and_relativizes_workspace_paths(self):
        """``normalize_rel_or_workspace_path`` must never strip leading dots from ``.github``."""
        self.assertEqual(normalize_rel_or_workspace_path("./.github/workflows/ci.yml", cwd=self.cwd), ".github/workflows/ci.yml")
        abs_inside = os.path.join(self.cwd, "tests", "admin_widgets", "tests.py")
        self.assertEqual(normalize_rel_or_workspace_path(abs_inside, cwd=self.cwd), "tests/admin_widgets/tests.py")


if __name__ == "__main__":
    unittest.main()
