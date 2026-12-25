"""NEO-02C clone receipt merge at owner close."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply


class CloneMergeTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({
            "lib.py": "def helper():\n    return 1\n",
            "main.py": "from lib import helper\n",
        })

    def tearDown(self):
        remove_workspace(self.root)

    def test_done_refused_until_owner_reads_changed_file(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "Change helper to return 2.", "where": ["lib.py"]})]),
                reply(calls=[("job", {"id": "j1", "wait_s": 5})]),
                reply("I am done."),
                reply(calls=[("read", {"path": "lib.py"})]),
                reply("Finished now."),
            ],
            clone_script=[
                reply(calls=[("write", {"path": "lib.py", "content": "def helper():\n    return 2\n"})]),
                reply("Changed lib.py."),
            ],
            neo_land_write=False,
            neo_require_change=False,
            neo_clone_merge=True,
        )
        result = session.run_turn("Fix helper")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        self.assertEqual(result["reply"], "Finished now.")
        merge_events = events_of(events, "hotfix_neo_clone_merge")
        self.assertEqual(len(merge_events), 1)
        self.assertEqual(merge_events[0]["status"], "merged")
        self.assertIn("lib.py", merge_events[0]["files_changed"])
        self.assertGreaterEqual(len(chat.requests), 5)

    def test_accept_receipt_without_read_allows_done(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "Change helper.", "where": ["lib.py"]})]),
                reply(calls=[("job", {"id": "j1", "wait_s": 5})]),
                reply("accept receipt j1. Wrapping up."),
            ],
            clone_script=[
                reply(calls=[("write", {"path": "lib.py", "content": "def helper():\n    return 2\n"})]),
                reply("Changed lib.py."),
            ],
            neo_land_write=False,
            neo_require_change=False,
            neo_clone_merge=True,
        )
        result = session.run_turn("Fix helper")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        self.assertIn("Wrapping up", result["reply"])

    def test_empty_receipt_produces_failed_slice_notice(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "Change helper.", "where": ["lib.py"]})]),
                reply(calls=[("job", {"id": "j1", "wait_s": 5})]),
                reply("done."),
                reply("skip receipt j1."),
                reply("owner moved on."),
            ],
            clone_script=[reply("I only read the file; no write.")],
            neo_land_write=False,
            neo_require_change=False,
            neo_clone_merge=True,
        )
        session.run_turn("Fix helper")
        notices = []
        for request in chat.requests:
            for message in request["messages"]:
                content = str(message.get("content") or "")
                if message.get("role") == "user" and "Harness notice" in content:
                    notices.append(content)
        blob = "\n".join(notices)
        self.assertIn("without changing any file", blob)
        merge_events = events_of(events, "hotfix_neo_clone_merge")
        self.assertEqual(merge_events[0]["status"], "empty")
        self.assertEqual(merge_events[0]["files_changed"], [])

    def test_two_receipts_on_same_path_conflict_until_read(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "slice one", "where": ["lib.py"]})]),
                reply(calls=[("job", {"id": "j1", "wait_s": 5})]),
                reply(calls=[("delegate", {"goal": "slice two", "where": ["lib.py"]})]),
                reply(calls=[("job", {"id": "j2", "wait_s": 5})]),
                reply("done."),
                reply(calls=[("read", {"path": "lib.py"})]),
                reply("reconciled."),
            ],
            clone_script=[
                reply(calls=[("write", {"path": "lib.py", "content": "def helper():\n    return 2\n"})]),
                reply("wrote two"),
                reply(calls=[("write", {"path": "lib.py", "content": "def helper():\n    return 3\n"})]),
                reply("wrote three"),
            ],
            neo_land_write=False,
            neo_require_change=False,
            neo_clone_merge=True,
        )
        result = session.run_turn("parallel slices")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        statuses = [event["status"] for event in events_of(events, "hotfix_neo_clone_merge")]
        self.assertIn("conflict", statuses)
        self.assertIn("merged", statuses)
        conflict_noticed = False
        for request in chat.requests:
            for message in request["messages"]:
                content = str(message.get("content") or "")
                if "conflict on lib.py" in content.lower() or "conflict on lib" in content.lower():
                    conflict_noticed = True
        self.assertTrue(conflict_noticed)

    def test_switch_off_restores_neo02_close(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "Change helper.", "where": ["lib.py"]})]),
                reply(calls=[("job", {"id": "j1", "wait_s": 5})]),
                reply("Done without reading the receipt files."),
            ],
            clone_script=[
                reply(calls=[("write", {"path": "lib.py", "content": "def helper():\n    return 2\n"})]),
                reply("Changed lib.py."),
            ],
            neo_land_write=False,
            neo_require_change=False,
            neo_clone_merge=False,
        )
        result = session.run_turn("Fix helper")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        self.assertEqual(events_of(events, "hotfix_neo_clone_merge"), [])


if __name__ == "__main__":
    unittest.main()