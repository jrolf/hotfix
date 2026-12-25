"""Terminal-Bench graded-tree delivery: detect, refuse once, sync, visible check.

The fake ``tb_exec`` is a tiny script in a temp workspace. These tests never
start Docker and never talk to a live container.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply

from hotfix_harness.neo.graded import is_tbench_workspace


FAKE_TB_EXEC = """#!/usr/bin/env python3
import os
import sys

root = os.path.dirname(os.path.abspath(__file__))
log_path = os.path.join(root, "tb_exec.log")
command = sys.argv[1] if len(sys.argv) > 1 else ""
with open(log_path, "a", encoding="utf-8") as handle:
    handle.write(command + "\\n")
if command.startswith("mkdir "):
    raise SystemExit(0)
if command.startswith("cat > "):
    rel = command[len("cat > "):].strip().strip("'\\"")
    dest_root = os.path.join(root, "fake_container")
    dest = os.path.join(dest_root, rel)
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    data = sys.stdin.buffer.read()
    with open(dest, "wb") as out:
        out.write(data)
    sys.stdout.write("synced %s\\n" % rel)
    raise SystemExit(0)
sys.stdout.write("visible-check-ok\\n")
raise SystemExit(0)
"""


def _install_tb_exec(root):
    """Write an executable fake ``tb_exec`` that records invocations."""
    path = os.path.join(root, "tb_exec")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(FAKE_TB_EXEC)
    os.chmod(path, 0o755)
    return path


def _last_user_text(messages):
    """Return the last user message content from a chat request."""
    for message in reversed(messages):
        if message.get("role") == "user":
            return str(message.get("content"))
    return ""


def _log_text(root):
    """Return the fake tb_exec log, or ``""`` when the wrapper never ran."""
    path = os.path.join(root, "tb_exec.log")
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


class GradedSyncTests(unittest.TestCase):
    def tearDown(self):
        remove_workspace(self.root)

    def test_detects_tbench_workspace_from_markers_without_docker(self):
        self.root = make_workspace({"container_workdir/app.py": "VALUE = 1\n"})
        self.assertTrue(is_tbench_workspace(self.root))
        plain = make_workspace({"calc.py": "X = 1\n"})
        try:
            self.assertFalse(is_tbench_workspace(plain))
        finally:
            remove_workspace(plain)

    def test_mirror_edit_refuses_done_until_sync_and_emits_event(self):
        self.root = make_workspace({"container_workdir/app.py": "VALUE = 1\n"})
        _install_tb_exec(self.root)
        log_path = os.path.join(self.root, "tb_exec.log")

        def _after_refuse(messages):
            text = _last_user_text(messages)
            self.assertIn("[Harness notice]", text)
            self.assertIn("container_workdir", text)
            self.assertIn("./tb_exec", text)
            # Sync must not have run before the owner is told to sync and check.
            self.assertFalse(os.path.isfile(log_path))
            return reply("Synced and checked.")

        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "container_workdir/app.py", "content": "VALUE = 2\n"})]),
            reply("Finished."),
            _after_refuse,
        ], profile="eval")
        result = session.run_turn("Fix the container app")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        self.assertEqual(result["reply"], "Synced and checked.")
        log = _log_text(self.root)
        self.assertIn("cat > app.py", log)
        self.assertIn("pwd", log)
        synced = os.path.join(self.root, "fake_container", "app.py")
        self.assertTrue(os.path.isfile(synced))
        with open(synced, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "VALUE = 2\n")
        delivered = events_of(events, "hotfix_neo_graded_sync")
        self.assertEqual(len(delivered), 1)
        event = delivered[0]
        self.assertEqual(event["container_path"], "/app")
        self.assertTrue(event["synced"])
        self.assertIn("app.py", event["synced_files"])
        self.assertIn("visible-check-ok", event["visible_check"])
        self.assertIn("visible-check-ok", event["check_result"])

    def test_non_tbench_workspace_is_unchanged(self):
        self.root = make_workspace({"calc.py": "def add(a, b):\n    return a - b\n"})
        session, chat, events = make_session(self.root, [
            reply(calls=[("edit", {"path": "calc.py", "old": "a - b", "new": "a + b"})]),
            reply("Fixed add in calc.py."),
        ], profile="eval")
        result = session.run_turn("Fix add")
        self.assertEqual(result["reply"], "Fixed add in calc.py.")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        # Owner edit, owner finish, then the cold reader.
        self.assertEqual(len(chat.requests), 3)
        self.assertEqual(events_of(events, "hotfix_neo_graded_sync"), [])

    def test_switch_off_restores_01a_close(self):
        self.root = make_workspace({"container_workdir/app.py": "VALUE = 1\n"})
        _install_tb_exec(self.root)
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "container_workdir/app.py", "content": "VALUE = 2\n"})]),
            reply("Finished."),
        ], profile="eval", neo_graded_sync=False)
        result = session.run_turn("Fix the container app")
        self.assertEqual(result["reply"], "Finished.")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        # Owner write, owner finish, then the cold reader.
        self.assertEqual(len(chat.requests), 3)
        self.assertEqual(_log_text(self.root), "")
        self.assertEqual(events_of(events, "hotfix_neo_graded_sync"), [])


if __name__ == "__main__":
    unittest.main()
