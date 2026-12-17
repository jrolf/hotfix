"""Workspace jail, git checkpoints, and arena scratch tests."""

import os
import shutil
import subprocess
import tempfile
import unittest

from hotfix_studio import arena, workspace_fs


class WorkspaceArenaTests(unittest.TestCase):
    def test_safe_path_rejects_sibling_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "proj")
            os.makedirs(root)
            os.makedirs(os.path.join(tmp, "proj-secrets"))
            with self.assertRaises(PermissionError):
                workspace_fs.safe_path(os.path.join(tmp, "proj-secrets"), [root])

    def test_scratch_arena_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=tmp, check=True)
            with open(os.path.join(tmp, "a.txt"), "w", encoding="utf-8") as handle:
                handle.write("one\n")
            subprocess.run(["git", "add", "a.txt"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)
            scratch = arena.create_scratch_arena_run(tmp, "test", slot_id="slot-a")
            target = os.path.join(scratch["path"], "a.txt")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("two\n")
            diff = arena.diff_scratch_vs_origin(scratch)
            self.assertIn("two", diff["diff"])
            adopt = arena.adopt_scratch_changes("slot-a")
            self.assertTrue(adopt["applied"])
            with open(os.path.join(tmp, "a.txt"), encoding="utf-8") as handle:
                self.assertIn("two", handle.read())
            arena.discard_scratch_copy("slot-a")
            self.assertFalse(os.path.isdir(scratch["path"]))

    def test_git_checkpoint_roundtrip(self):
        ws = workspace_fs.create_scratch_sandbox()
        try:
            cp = workspace_fs.create_checkpoint(ws, label="turn")
            workspace_fs.write_file(ws, "app.py", "def add(a, b):\n    return 999\n")
            workspace_fs.restore_checkpoint(ws, cp)
            data = workspace_fs.read_file(ws, "app.py")
            self.assertIn("return a + b", data["content"])
        finally:
            shutil.rmtree(ws, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()