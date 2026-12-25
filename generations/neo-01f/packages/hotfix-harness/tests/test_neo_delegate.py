"""Delegation: the harness-side gate, read-only clones, and receipts delivered as notices."""

import os
import sys
import time
import unittest

# The forge runs discovery from the build root (``-t .``), so the fixture module is found by path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply


class DelegateTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"lib.py": "def helper():\n    return 1\n", "main.py": "from lib import helper\n"})

    def tearDown(self):
        remove_workspace(self.root)

    def test_clone_runs_read_only_and_its_receipt_reaches_the_owner(self):
        def _wait_then_check(messages):
            waited = str(messages[-1].get("content"))
            return reply("owner saw: " + ("receipt" if "helper is defined in lib.py" in waited else "nothing"))

        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "Where is helper defined?", "where": ["."], "done_when": "file and line"})]),
                reply(calls=[("job", {"id": "j1", "wait_s": 5})]),
                _wait_then_check,
            ],
            clone_script=[
                reply(calls=[("search", {"pattern": "def helper"})]),
                reply("helper is defined in lib.py line 1."),
            ],
        )
        result = session.run_turn("Find helper")
        self.assertEqual(result["reply"], "owner saw: receipt")
        clone_requests = [r for r in chat.requests if r["clone"]]
        self.assertEqual(clone_requests[0]["tools"], ["read", "search"])
        started = [e for e in events_of(events, "hotfix_neo_delegate") if e["decision"] == "started"]
        self.assertEqual(len(started), 1)
        clone_tools = [e for e in events_of(events, "tool_execution_start") if e["role"] == "clone"]
        self.assertEqual(clone_tools[0]["hop"], 1)
        self.assertEqual(result["metrics"]["clones"], 1)

    def test_empty_goal_is_refused(self):
        session, chat, events = make_session(self.root, [reply(calls=[("delegate", {"goal": " "})]), reply("ok")])
        session.run_turn("x")
        refused = events_of(events, "hotfix_neo_delegate")
        self.assertEqual(refused[0]["decision"], "refused")
        tool_text = [m for m in chat.requests[1]["messages"] if m.get("role") == "tool"][0]["content"]
        self.assertIn("needs a goal", tool_text)

    def test_duplicate_goal_returns_the_same_clone(self):
        brief = {"goal": "Where is helper defined?"}
        session, chat, events = make_session(
            self.root,
            [reply(calls=[("delegate", brief), ("delegate", brief)]), reply("ok")],
            clone_script=[reply("lib.py line 1")],
        )
        session.run_turn("x")
        started = [e for e in events_of(events, "hotfix_neo_delegate") if e["decision"] == "started"]
        self.assertEqual(len(started), 1)

    def test_capacity_limit_refuses_extra_parallel_clones(self):
        goals = [("delegate", {"goal": "question %d" % i}) for i in range(4)]
        session, chat, events = make_session(
            self.root,
            [reply(calls=goals), reply("ok")],
            clone_script=[reply("a"), reply("b"), reply("c"), reply("d")],
        )
        chat.delay_s = 0.2
        session.run_turn("x")
        decisions = [e["decision"] for e in events_of(events, "hotfix_neo_delegate")]
        self.assertEqual(decisions.count("started"), 3)
        self.assertEqual(decisions.count("refused"), 1)

    def test_late_delegation_is_refused_past_the_wall_fraction(self):
        def _late(messages):
            time.sleep(0.4)
            return reply(calls=[("delegate", {"goal": "late question"})])

        session, chat, events = make_session(self.root, [_late, reply("done")], trial_wall_budget_seconds=0.5)
        session.run_turn("x")
        refused = events_of(events, "hotfix_neo_delegate")
        self.assertEqual(refused[0]["decision"], "refused")
        self.assertIn("too little time", refused[0]["reason"])

    def test_owner_reply_stops_running_clones(self):
        session, chat, events = make_session(
            self.root,
            [reply(calls=[("delegate", {"goal": "slow question"})]), reply("Answered without it.")],
            clone_script=[reply(calls=[("read", {"path": "lib.py"})]), reply("late")],
        )
        chat.delay_s = 0.3
        started = time.monotonic()
        result = session.run_turn("x")
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(result["reply"], "Answered without it.")
        clone = [job for job in session.jobs.list() if job["kind"] == "agent"][0]
        self.assertEqual(clone["status"], "stopped")

    def test_clones_never_see_the_delegate_tool(self):
        session, chat, events = make_session(
            self.root,
            [reply(calls=[("delegate", {"goal": "g"})]), reply("ok")],
            clone_script=[reply(calls=[("delegate", {"goal": "nested"})]), reply("clone done")],
        )
        session.run_turn("x")
        clone_tool_ends = [e for e in events_of(events, "tool_execution_end") if e["role"] == "clone"]
        self.assertEqual(clone_tool_ends[0]["error_code"], "denied_by_mode")


if __name__ == "__main__":
    unittest.main()
