"""Restoring files (G3) and keeping parallel editors apart (G2)."""

import os
import shutil
import subprocess
import tempfile
import unittest

from hotfix_harness.extras import gitrees, worktrees
from hotfix_harness.session_factory import build_session

from tests.neo_fixtures import ScriptedChat, builder_for, make_workspace, remove_workspace, reply


def _git(root, *args):
    subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t"] + list(args), cwd=root, check=True, capture_output=True)


def _read(root, name):
    path = os.path.join(root, name)
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def _write(root, name, text):
    with open(os.path.join(root, name), "w", encoding="utf-8") as handle:
        handle.write(text)


class _Base(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"a.txt": "one\n\n\n\n\n\nsix\n", "gone.txt": "keep\n"})
        self.home = tempfile.mkdtemp(prefix="neo-test-home-")

    def tearDown(self):
        remove_workspace(self.root)
        shutil.rmtree(self.home, ignore_errors=True)

    def _session(self, script=None, clone_script=None, **config):
        settings = {"profile": "interactive", "neo_profile": "neo-06"}
        settings.update(config)
        session = build_session(self.root, settings, home_dir=self.home, emit_event=lambda event: None)
        chat = ScriptedChat(script or [], clone_script or [])
        session.llm_builder = builder_for(chat)
        self.addCleanup(session.close)
        return session, chat

    def _repo(self):
        _git(self.root, "init", "-q")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "start")


class RestoreTests(_Base):
    def _change_and_restore(self):
        calls = [
            ("file_edit", {"path": "a.txt", "old": "one", "new": "uno"}),
            ("file_write", {"path": "new.txt", "content": "made\n"}),
            ("shell", {"command": "rm gone.txt"}),
        ]
        session, _chat = self._session([reply(calls=calls), reply("done")])
        session.run_turn("change things")
        _write(self.root, "new.txt", "the person's edit\n")
        first = session.checkpoints.listing()[-1]["id"]
        preview = session.checkpoints.preview(first)
        flagged = [row["path"] for row in preview["files"] if row["changed_after"]]
        self.assertEqual(flagged, ["new.txt"])
        self.assertTrue(preview["warning"])
        session.checkpoints.restore(first)
        return session

    def test_manifest_G3_one_restore_returns_edit_create_and_delete_in_a_plain_folder(self):
        self._change_and_restore()
        self.assertTrue(_read(self.root, "a.txt").startswith("one"))
        self.assertEqual((_read(self.root, "gone.txt"), _read(self.root, "new.txt")), ("keep\n", None))

    def test_manifest_G3_restore_in_git_leaves_the_index_and_history_alone(self):
        self._repo()
        head = gitrees.git(self.root, ["rev-parse", "HEAD"])[1]
        self._change_and_restore()
        self.assertEqual((_read(self.root, "gone.txt"), _read(self.root, "new.txt")), ("keep\n", None))
        self.assertEqual(gitrees.git(self.root, ["rev-parse", "HEAD"])[1], head)
        self.assertEqual(gitrees.git(self.root, ["diff", "--cached", "--name-only"])[1], b"")


class IsolationTests(_Base):
    def _box(self, session, name):
        return worktrees.Isolation(session, self.home).box(name, ["a.txt"], self.root)

    def test_manifest_G2_separate_edits_all_survive_and_the_same_line_conflicts(self):
        self._repo()
        _write(self.root, "gone.txt", "uncommitted\n")
        session, _chat = self._session()
        first, second, third = (self._box(session, name) for name in ("j1", "j2", "j3"))
        self.assertEqual(_read(first["cwd"], "gone.txt"), "uncommitted\n")
        text = _read(self.root, "a.txt")
        _write(first["cwd"], "a.txt", text.replace("one", "uno"))
        _write(second["cwd"], "a.txt", text.replace("six", "seis"))
        _write(third["cwd"], "a.txt", text.replace("one", "eins"))
        for box in (first, second):
            receipt = box["finish"]({"status": "done", "outcome": ""})
            self.assertEqual(receipt["files_changed"], ["a.txt"])
        receipt = third["finish"]({"status": "done", "outcome": ""})
        self.assertEqual(receipt["status"], "conflict")
        self.assertTrue(os.path.isdir(third["cwd"]))
        self.assertFalse(os.path.isdir(first["cwd"]))
        self.assertEqual(_read(self.root, "a.txt"), text.replace("one", "uno").replace("six", "seis"))
        self.assertEqual(_read(self.root, "gone.txt"), "uncommitted\n")

    def test_manifest_G2_without_git_a_clone_cannot_edit_another_clones_file(self):
        session, _chat = self._session()
        isolation = worktrees.Isolation(session, self.home)
        isolation.box("j1", ["a.txt"], self.root)
        other = isolation.box("j2", ["gone.txt"], self.root)
        check = other["before_tool"](None)
        self.assertIn("j1", check("file_edit", {"path": "a.txt"}))
        self.assertEqual(check("file_edit", {"path": "gone.txt"}), "")

    def test_manifest_G2_a_delegated_edit_is_made_in_a_copy_and_merged(self):
        self._repo()
        goal = {"goal": "create made.txt"}
        clone = [reply(calls=[("file_write", {"path": "made.txt", "content": "by clone\n"})]), reply("made it")]
        session, chat = self._session([reply(calls=[("delegate", goal)]), reply("ok")], clone, one_shot=True)
        result = session.run_turn("go")
        self.assertEqual(_read(self.root, "made.txt"), "by clone\n")
        self.assertIn("made.txt", result["changed_files"])
        self.assertIn("your own copy", str(chat.requests))


if __name__ == "__main__":
    unittest.main()
