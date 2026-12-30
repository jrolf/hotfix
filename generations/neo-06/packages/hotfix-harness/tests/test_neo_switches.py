"""The four NEO-04B switches: off by default, and each does its one job when on."""

import os
import unittest

from hotfix_harness.neo.agent import sweep_binaries
from hotfix_harness.neo.policy import SWITCHES, policy_for
from hotfix_harness.neo.tools import shell_read_labels
from neo_fixtures import make_session, make_workspace, reply


ON = {
    "neo_look_before_delegate": True,
    "neo_read_before_overwrite": True,
    "neo_ledger_shell_reads": True,
    "neo_close_sweep": True,
}


class SwitchTests(unittest.TestCase):
    """Each switch is off in both profiles until config turns it on."""

    def setUp(self):
        self.root = make_workspace({
            "TASK.md": "Change solution.py.\n",
            "solution.py": "def f():\n    return 1\n",
        })

    def test_switches_are_off_by_default_and_config_turns_them_on(self):
        for profile in ("eval", "interactive"):
            policy = policy_for({"profile": profile})
            for name in SWITCHES:
                self.assertFalse(policy[name], (profile, name))
            policy = policy_for(dict(ON, profile=profile))
            for name in SWITCHES:
                self.assertTrue(policy[name], (profile, name))

    def test_look_before_delegate_refuses_only_the_opening_delegation(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "first"})]),
                reply(calls=[("file_read", {"path": "TASK.md"})]),
                reply(calls=[("delegate", {"goal": "second"})]),
                reply("done"),
            ],
            clone_script=[reply("clone done")],
            profile="eval",
            neo_require_change=False,
            **ON
        )
        session.run_turn("x")
        refused = [event for event in events if event.get("type") == "hotfix_neo_delegate" and event.get("decision") == "refused"]
        started = [event for event in events if event.get("type") == "hotfix_neo_delegate" and event.get("decision") == "started"]
        self.assertEqual(len(refused), 1)
        self.assertIn("look at the task first", refused[0]["reason"])
        self.assertEqual([event["goal"] for event in started], ["second"])

    def test_read_before_overwrite_refuses_once_then_allows(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("file_write", {"path": "solution.py", "content": "blind\n"})]),
                reply(calls=[("file_write", {"path": "solution.py", "content": "again\n"})]),
                reply("done"),
            ],
            profile="eval",
            neo_require_change=False,
            **ON
        )
        session.run_turn("x")
        with open(os.path.join(self.root, "solution.py"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "again\n")
        # The second model call carries the refusal as its last tool result.
        refusal = chat.requests[1]["messages"][-1]
        self.assertEqual(refusal["role"], "tool")
        self.assertIn("have not read it", refusal["content"])

    def test_read_before_overwrite_allows_a_file_already_read(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("file_read", {"path": "solution.py"})]),
                reply(calls=[("file_write", {"path": "solution.py", "content": "seen\n"})]),
                reply("done"),
            ],
            profile="eval",
            neo_require_change=False,
            **ON
        )
        session.run_turn("x")
        with open(os.path.join(self.root, "solution.py"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "seen\n")

    def test_shell_read_labels_finds_plain_prints_only(self):
        found = shell_read_labels("sed -n 1,5p solution.py && cat TASK.md | head -3; echo hi > out.txt", self.root)
        self.assertEqual(found, ["solution.py", "TASK.md"])
        self.assertEqual(shell_read_labels("cat solution.py > copy.py", self.root), [])
        self.assertEqual(shell_read_labels("python solution.py", self.root), [])

    def test_ledger_shell_reads_counts_a_printed_file_as_read(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("shell", {"command": "cat solution.py"})]),
                reply(calls=[("file_write", {"path": "solution.py", "content": "after cat\n"})]),
                reply("done"),
            ],
            profile="eval",
            neo_require_change=False,
            **ON
        )
        session.run_turn("x")
        with open(os.path.join(self.root, "solution.py"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "after cat\n")

    def test_close_sweep_removes_only_new_unnamed_binaries(self):
        with open(os.path.join(self.root, "kept.bin"), "wb") as handle:
            handle.write(b"\0old")
        rt = {"tool_ctx": {"cwd": self.root}, "files_at_start": {"kept.bin", "TASK.md", "solution.py"}}
        with open(os.path.join(self.root, "_ext.so"), "wb") as handle:
            handle.write(b"\x7fELF\0\0")
        with open(os.path.join(self.root, "notes.txt"), "w", encoding="utf-8") as handle:
            handle.write("text\n")
        removed = sweep_binaries(rt)
        self.assertEqual(removed, ["_ext.so"])
        self.assertTrue(os.path.exists(os.path.join(self.root, "kept.bin")))
        self.assertTrue(os.path.exists(os.path.join(self.root, "notes.txt")))

    def test_close_sweep_runs_at_the_end_of_a_turn(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("shell", {"command": "printf 'a\\0b' > built.bin"})]),
                reply(calls=[("file_edit", {"path": "solution.py", "old": "return 1", "new": "return 2"})]),
                reply("done"),
            ],
            profile="eval",
            **ON
        )
        result = session.run_turn("x")
        self.assertFalse(os.path.exists(os.path.join(self.root, "built.bin")))
        self.assertIn("Removed build files", result["reply"])


if __name__ == "__main__":
    unittest.main()
