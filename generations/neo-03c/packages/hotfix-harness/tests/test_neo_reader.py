"""NEO-03C cold reader: parse, one reopen, and the cases that must not call it."""

import json
import os
import subprocess
import sys
import unittest

from hotfix_harness.neo.reader import parse_verdict, reopen_notice

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply

DONE = json.dumps({"verdict": "done", "score": 90, "unmet": []})
NOT_DONE = json.dumps({"verdict": "not_done", "score": 20, "unmet": ["handle empty input"]})
FIXED = "def task_func(x):\n    return x\n"


class ParseTests(unittest.TestCase):
    """The reader reply is JSON, and an unreadable reply cannot reopen."""

    def test_not_done_keeps_the_unmet_items(self):
        verdict, score, unmet, parsed = parse_verdict("note\n" + NOT_DONE)
        self.assertEqual(verdict, "not_done")
        self.assertEqual(score, 20)
        self.assertEqual(unmet, ["handle empty input"])
        self.assertTrue(parsed)

    def test_unreadable_reply_counts_as_done(self):
        verdict, score, unmet, parsed = parse_verdict("still thinking")
        self.assertEqual((verdict, score, unmet, parsed), ("done", 50, [], False))

    def test_notice_names_the_unmet_items(self):
        note = reopen_notice(["handle empty input"])
        self.assertIn("handle empty input", note)
        self.assertIn("reply with your summary again", note)


class ReaderSessionTests(unittest.TestCase):
    """The reader inside a scripted eval turn."""

    def setUp(self):
        self.root = make_workspace({"solution.py": "def task_func(x):\n    pass\n", "TASK.md": "Return x.\n"})
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"],
            cwd=self.root,
            check=True,
        )

    def tearDown(self):
        remove_workspace(self.root)

    def _turn(self, script, **config):
        session, chat, events = make_session(
            self.root, script, profile="eval", neo_force_clones=False, **config
        )
        session.run_turn("Return x.")
        return chat, events

    def _reader_calls(self, chat):
        found = []
        for request in chat.requests:
            text = " ".join(str(message.get("content") or "") for message in request["messages"])
            if "TASK STATEMENT" in text and "FINAL DIFF" in text:
                found.append(request)
        return found

    def test_not_done_reopens_once(self):
        chat, events = self._turn([
            reply(calls=[("write", {"path": "solution.py", "content": FIXED})]),
            reply("Done."),
            reply(NOT_DONE),
            reply("Done again."),
        ])
        records = events_of(events, "hotfix_neo_reader")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["verdict"], "not_done")
        self.assertTrue(records[0]["reopened"])
        self.assertEqual(len(self._reader_calls(chat)), 1)
        notices = [
            message for message in chat.requests[-1]["messages"]
            if "reports these as unmet" in str(message.get("content") or "")
        ]
        self.assertTrue(notices)

    def test_done_does_not_reopen(self):
        chat, events = self._turn([
            reply(calls=[("write", {"path": "solution.py", "content": FIXED})]),
            reply("Done."),
            reply(DONE),
        ])
        records = events_of(events, "hotfix_neo_reader")
        self.assertEqual(records[0]["verdict"], "done")
        self.assertFalse(records[0]["reopened"])
        self.assertEqual(len(self._reader_calls(chat)), 1)

    def test_unparsable_reply_does_not_reopen(self):
        _chat, events = self._turn([
            reply(calls=[("write", {"path": "solution.py", "content": FIXED})]),
            reply("Done."),
            reply("I cannot tell."),
        ])
        records = events_of(events, "hotfix_neo_reader")
        self.assertFalse(records[0]["parsed"])
        self.assertFalse(records[0]["reopened"])

    def test_no_reader_call_when_nothing_changed(self):
        chat, events = self._turn([
            reply("No change needed."),
            reply("Still no change."),
        ])
        self.assertEqual(events_of(events, "hotfix_neo_reader"), [])
        self.assertEqual(self._reader_calls(chat), [])

    def test_no_reader_call_at_85_percent_of_budget(self):
        chat, events = self._turn(
            [
                reply(calls=[("write", {"path": "solution.py", "content": FIXED})]),
                reply("Done."),
            ],
            trial_token_budget=120,
        )
        self.assertEqual(events_of(events, "hotfix_neo_reader"), [])
        self.assertEqual(self._reader_calls(chat), [])
