"""Unit tests for V4c Slice E: scoped verifier checks and the scratch quota."""

import os
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.tools.bash_scoped import (
    _enforce_scratch_quota,
    _verifier_scratch_dir,
    _whole_repo_go_test,
    make_run_checks_tool,
)

EVAL_ON = {"eval_enforcement": True, "profile": "eval"}


def _run(cwd, command, config):
    full_config = dict(DEFAULT_CONFIG)
    full_config.update(config)
    tool = make_run_checks_tool({"cwd": cwd, "config": full_config})
    return tool.fn(command)


class CheckGuardTests(unittest.TestCase):
    def test_whole_repo_go_test_detection(self):
        self.assertTrue(_whole_repo_go_test("go test ./..."))
        self.assertTrue(_whole_repo_go_test("cd app && go test -v ./... 2>&1"))
        self.assertFalse(_whole_repo_go_test("go test ./pkg/x -run TestY"))
        self.assertFalse(_whole_repo_go_test("pytest tests/"))

    def test_run_checks_refuses_whole_repo_go_only_under_enforcement(self):
        with tempfile.TemporaryDirectory() as cwd:
            refused = _run(cwd, "go test ./...", EVAL_ON)
            self.assertIn("refuses 'go test ./...'", refused)
            allowed = _run(cwd, "echo go test ./...", {"profile": "interactive"})
            self.assertIn("exit_code=0", allowed)

    def test_scratch_dir_is_exported_under_enforcement_and_not_otherwise(self):
        with tempfile.TemporaryDirectory() as cwd:
            enforced = _run(cwd, "echo $TMPDIR", EVAL_ON)
            self.assertIn(_verifier_scratch_dir(cwd), enforced)
            plain = _run(cwd, "echo $TMPDIR", {"profile": "interactive"})
            self.assertNotIn("tfc_verifier_scratch", plain)

    def test_quota_deletes_an_oversized_scratch_dir(self):
        with tempfile.TemporaryDirectory() as root:
            scratch = os.path.join(root, "scratch")
            os.makedirs(scratch)
            with open(os.path.join(scratch, "big.bin"), "wb") as handle:
                handle.write(b"x" * (2 * 1024 * 1024))
            self.assertEqual(_enforce_scratch_quota(scratch, quota_mb=10), 0.0)
            self.assertTrue(os.path.isdir(scratch))
            removed = _enforce_scratch_quota(scratch, quota_mb=1)
            self.assertGreaterEqual(removed, 2.0)
            self.assertFalse(os.path.exists(scratch))


if __name__ == "__main__":
    unittest.main()
