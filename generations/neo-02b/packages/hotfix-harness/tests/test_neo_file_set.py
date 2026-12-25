"""NEO-02B named file-set close, driven by a scripted model."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply


def _last_user_text(messages):
    for message in reversed(messages):
        if message.get("role") == "user":
            return str(message.get("content"))
    return ""


class FileSetCloseTests(unittest.TestCase):
    """The live write set refuses done until each member is written or skipped."""

    def tearDown(self):
        remove_workspace(self.root)

    def setUp(self):
        self.root = make_workspace({
            "TASK.md": "Change a.py, b.py, and c.py.\n",
            "a.py": "A = 1\n",
            "b.py": "B = 2\n",
            "c.py": "C = 3\n",
            "README.md": "# demo\n",
        })

    def test_done_refused_until_each_named_file_is_written_or_skipped(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("edit", {"path": "a.py", "old": "A = 1", "new": "A = 2"})]),
                reply("All three files are fixed."),
                reply(calls=[("edit", {"path": "b.py", "old": "B = 2", "new": "B = 3"})]),
                reply("skip c.py"),
                reply("Done for real."),
            ],
            profile="eval",
        )
        result = session.run_turn("Fix a.py, b.py, and c.py")
        refused = _last_user_text(chat.requests[2]["messages"])
        self.assertIn("Finish refused", refused)
        self.assertIn("b.py", refused)
        self.assertIn("c.py", refused)
        pending_line = refused[refused.index("Finish refused"):]
        self.assertNotIn("a.py", pending_line.split("before")[0])
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        file_set_events = events_of(events, "hotfix_neo_file_set")
        self.assertTrue(file_set_events)
        last = file_set_events[-1]
        self.assertEqual(last["pending"], [])
        self.assertIn("a.py", last["written"])
        self.assertIn("b.py", last["written"])
        self.assertIn("c.py", last["skipped"])

    def test_readme_read_does_not_enter_the_set(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("read", {"path": "README.md"})]),
                reply(calls=[("edit", {"path": "a.py", "old": "A = 1", "new": "A = 9"})]),
                reply(calls=[("edit", {"path": "b.py", "old": "B = 2", "new": "B = 9"})]),
                reply(calls=[("edit", {"path": "c.py", "old": "C = 3", "new": "C = 9"})]),
                reply("Finished."),
            ],
            profile="eval",
        )
        session.run_turn("Fix a.py, b.py, and c.py")
        for event in events_of(events, "hotfix_neo_file_set"):
            members = event["pending"] + event["written"] + event["skipped"]
            self.assertNotIn("README.md", members)

    def test_failing_test_adds_indexes_even_when_task_omits_it(self):
        root = make_workspace({
            "TASK.md": "Fix the table bug.\n",
            "indexes.py": "IDX = 0\n",
            "tests/test_table.py": (
                "# failing path names indexes.py\n"
                "def test_indexes():\n"
                "    import indexes\n"
                "    assert indexes.IDX == 1\n"
                "\n"
                "if __name__ == '__main__':\n"
                "    test_indexes()\n"
            ),
        })
        self.root = root
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("shell", {"command": "python3 tests/test_table.py", "wait_s": 30})]),
                reply(calls=[("edit", {"path": "indexes.py", "old": "IDX = 0", "new": "IDX = 1"})]),
                reply("Indexes fixed."),
            ],
            profile="eval",
        )
        result = session.run_turn("Fix the table bug.")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        added = False
        for event in events_of(events, "hotfix_neo_file_set"):
            if "indexes.py" in event["pending"] + event["written"] + event["skipped"]:
                added = True
        self.assertTrue(added)
        self.assertEqual(result["changed_files"], ["indexes.py"])

    def test_switch_off_restores_neo02_land_write_close(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("edit", {"path": "a.py", "old": "A = 1", "new": "A = 2"})]),
                reply("Only touched a.py."),
            ],
            profile="eval",
            neo_file_set=False,
        )
        result = session.run_turn("Fix a.py, b.py, and c.py")
        self.assertEqual(len(chat.requests), 2)
        self.assertNotIn("Finish refused", _last_user_text(chat.requests[1]["messages"]))
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        self.assertEqual(events_of(events, "hotfix_neo_file_set"), [])