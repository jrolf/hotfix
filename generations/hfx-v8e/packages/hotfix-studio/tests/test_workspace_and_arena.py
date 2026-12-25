"""Workspace jail, git checkpoints, and arena scratch tests."""

import os
import shutil
import subprocess
import tempfile
import unittest

from hotfix_harness.tools.common import ToolError, check_path_lease, resolve_workspace_path, studio_package_root
from hotfix_studio import arena, editor_ops, workspace_fs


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

    def test_search_symbols_hunk_and_inline_transform(self):
        ws = workspace_fs.create_scratch_sandbox()
        try:
            hits = workspace_fs.search_workspace(ws, "multiply")
            self.assertTrue(any(hit["path"] == "app.py" for hit in hits))
            symbols = workspace_fs.workspace_symbols(ws, "add")
            self.assertTrue(any(row["name"] == "add" for row in symbols))
            inserted = workspace_fs.replace_line_range(ws, "app.py", 1, 0, "# note")
            self.assertTrue(inserted.startswith("# note\n"))
            saved = workspace_fs.apply_hunk(ws, "app.py", 2, 2, "    return a - b")
            self.assertTrue(saved["ok"])
            changed = workspace_fs.read_file(ws, "app.py")["content"]
            self.assertIn("return a - b", changed)
            graph = {"nodes": [{"id": "core", "files": ["app.py"], "rationale": "arithmetic"}]}
            causal = workspace_fs.causal_diff(ws, work_graph=graph, verifier_gates=[{"task_id": "core", "passed": True}])
            self.assertEqual(causal["files"][0]["path"], "app.py")
            self.assertEqual(causal["files"][0]["task_id"], "core")
            self.assertTrue(causal["files"][0]["verifier"]["passed"])

            def fake_complete(instruction, selection, path):
                return "    return a + b + 1"

            before = workspace_fs.read_file(ws, "app.py")["content"]
            proposal = editor_ops.propose_inline_transform(
                ws, "app.py", "add one", 2, 2, complete_fn=fake_complete
            )
            self.assertIn("return a + b + 1", proposal["replacement"])
            self.assertIn("app.py", proposal["diff"])
            self.assertEqual(workspace_fs.read_file(ws, "app.py")["content"], before)
            checkpoint = workspace_fs.create_checkpoint(ws, label="inline")
            timeline = workspace_fs.record_checkpoint(ws, checkpoint, label="inline")
            self.assertEqual(timeline[-1]["id"], checkpoint)
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def test_studio_alias_is_read_only(self):
        root = studio_package_root()
        self.assertTrue(root)
        self.assertTrue(root.endswith("hotfix_studio"))
        resolved, label = resolve_workspace_path(".", "@studio/server.py", allow_self_read=True)
        self.assertTrue(resolved.endswith("server.py"))
        self.assertTrue(label.startswith("@studio/"))
        with self.assertRaises(ToolError):
            resolve_workspace_path(".", "@studio/server.py", allow_self_read=False)
        with self.assertRaises(ToolError):
            check_path_lease("@studio/server.py", None, cwd=".")
        import inspect

        from hotfix_harness.ext.version_forge import fork_harness_version, test_harness_version

        self.assertIn("hotfix_studio", inspect.getsource(fork_harness_version))
        self.assertIn("studio_import_ok", inspect.getsource(test_harness_version))


if __name__ == "__main__":
    unittest.main()