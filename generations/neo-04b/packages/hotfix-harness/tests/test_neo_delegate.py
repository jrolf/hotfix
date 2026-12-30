"""Delegation: writable warm-spine clones, depth, auto-clone, and receipts."""

import os
import sys
import threading
import time
import unittest

# The forge runs discovery from the build root (``-t .``), so the fixture module is found by path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply


FULL_CLONE_TOOLS = ["delegate", "shell", "job", "file_read", "file_search", "file_edit", "file_write"]


def _clone_brief(messages):
    """Return the latest clone brief in ``messages``, or ``""``.

    A warm grandchild inherits the parent clone brief, so the last matching
    user message is the brief for the agent that is speaking now.
    """
    brief = ""
    for message in messages:
        if message.get("role") == "user" and "You are a clone" in str(message.get("content")):
            brief = str(message.get("content"))
    return brief


def _messages_after_brief(messages):
    """Return messages after the latest clone brief.

    A warm clone inherits the parent's tool calls, so a helper that asks
    whether this agent already delegated must ignore the inherited spine.
    """
    last = -1
    for index, message in enumerate(messages):
        if message.get("role") == "user" and "You are a clone" in str(message.get("content")):
            last = index
    if last < 0:
        return list(messages)
    return list(messages[last + 1:])


def _assistant_called(messages, name):
    """Return True when this clone, after its brief, called ``name``."""
    for message in _messages_after_brief(messages):
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            if (call.get("function") or {}).get("name") == name:
                return True
    return False


class DelegateTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"lib.py": "def helper():\n    return 1\n", "main.py": "from lib import helper\n"})

    def tearDown(self):
        remove_workspace(self.root)

    def test_clone_can_write_and_receipt_lists_files_changed(self):
        def _wait_then_check(messages):
            waited = str(messages[-1].get("content"))
            saw_receipt = "Files changed:" in waited and "lib.py" in waited
            return reply("owner saw: " + ("receipt" if saw_receipt else "nothing"))

        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "Change helper to return 2.", "where": ["lib.py"], "done_when": "files_changed"})]),
                reply(calls=[("job", {"id": "j1", "wait_s": 5})]),
                _wait_then_check,
            ],
            clone_script=[
                reply(calls=[("file_write", {"path": "lib.py", "content": "def helper():\n    return 2\n"})]),
                reply("Changed lib.py."),
            ],
        )
        result = session.run_turn("Fix helper")
        self.assertEqual(result["reply"], "owner saw: receipt")
        clone_requests = [r for r in chat.requests if r["clone"]]
        self.assertEqual(clone_requests[0]["tools"], FULL_CLONE_TOOLS)
        started = [e for e in events_of(events, "hotfix_neo_delegate") if e["decision"] == "started"]
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0]["source"], "owner")
        self.assertEqual(started[0]["capability"], "full")
        self.assertEqual(started[0]["context"], "warm_spine")
        self.assertEqual(started[0]["depth"], 1)
        self.assertGreater(started[0]["forked_messages"], 1)
        clone_tools = [e for e in events_of(events, "tool_execution_start") if e["role"] == "clone"]
        self.assertEqual(clone_tools[0]["hop"], 1)
        self.assertEqual(result["metrics"]["clones"], 1)
        with open(os.path.join(self.root, "lib.py"), encoding="utf-8") as handle:
            self.assertIn("return 2", handle.read())
        job = [job for job in session.jobs.list() if job["kind"] == "agent"][0]
        self.assertIn("lib.py", (job.get("receipt") or {}).get("files_changed") or [])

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

    def test_manifest_A1_interactive_reply_leaves_clones_working_and_follows_up(self):
        session, chat, events = make_session(
            self.root,
            [reply(calls=[("delegate", {"goal": "slow question"})]), reply("Answered without it.")],
            clone_script=[reply(calls=[("file_read", {"path": "lib.py"})]), reply("late")],
        )
        chat.delay_s = 0.2
        woken = threading.Event()
        notes = []
        session.on_background_done = lambda text: (notes.append(text), woken.set())
        result = session.run_turn("x")
        self.assertIn("Still working in the background: j1", result["reply"])
        self.assertTrue(woken.wait(5.0))
        self.assertIn("Background work finished: j1", notes[0])
        phases = [event["phase"] for event in events_of(events, "hotfix_delegation_node")]
        self.assertEqual(phases, ["started", "finished"])

    def test_manifest_A1_eval_reply_stops_running_clones_as_neo_03a_did(self):
        def _slow_clone(messages):
            time.sleep(1.5)
            return reply("clone answer")

        session, chat, events = make_session(
            self.root,
            [reply(calls=[("delegate", {"goal": "slow question"})]), reply("Too early.")],
            clone_script=[_slow_clone],
            profile="eval",
            neo_require_change=False,
        )
        result = session.run_turn("x")
        # The owner replied without waiting for the slow clone, and the reply ended it.
        self.assertEqual(result["reply"], "Too early.")
        clone = [job for job in session.jobs.list() if job["kind"] == "agent"][0]
        self.assertEqual(clone["status"], "stopped")

    def test_one_shot_collects_the_receipt_before_it_replies(self):
        def _owner_after(messages):
            return reply("saw receipt" if "Files read:" in str(messages[-1].get("content")) else "nothing")

        session, chat, events = make_session(
            self.root,
            [reply(calls=[("delegate", {"goal": "slow question"})]), reply("Too early."), _owner_after],
            clone_script=[reply("clone answer")],
            profile="interactive",
            one_shot=True,
        )
        chat.delay_s = 0.2
        result = session.run_turn("x")
        self.assertEqual(result["reply"], "saw receipt")

    def test_abort_stops_background_clones_without_a_follow_up(self):
        session, chat, events = make_session(
            self.root,
            [reply(calls=[("delegate", {"goal": "slow question"})]), reply("Answered without it.")],
            clone_script=[reply(calls=[("file_read", {"path": "lib.py"})]), reply("late")],
        )
        chat.delay_s = 0.3
        notes = []
        session.on_background_done = notes.append
        session.run_turn("x")
        session.stop_background("aborted")
        time.sleep(0.6)
        clone = [job for job in session.jobs.list() if job["kind"] == "agent"][0]
        self.assertEqual(clone["status"], "stopped")
        self.assertEqual(notes, [])

    def test_depth_one_clone_can_delegate(self):
        def _clone_side(messages):
            brief = _clone_brief(messages)
            if "nested slice" in brief:
                return reply("grandchild finished nested slice")
            if not _assistant_called(messages, "delegate"):
                return reply(calls=[("delegate", {"goal": "nested slice", "where": ["lib.py"]})])
            if not _assistant_called(messages, "job"):
                return reply(calls=[("job", {"id": "j2", "wait_s": 5})])
            return reply("clone finished after nested")

        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "parent slice", "where": ["main.py"]})]),
                reply(calls=[("job", {"id": "j1", "wait_s": 5})]),
                reply("owner collected"),
            ],
            clone_script=[_clone_side, _clone_side, _clone_side, _clone_side],
        )
        session.run_turn("split the work")
        started = [e for e in events_of(events, "hotfix_neo_delegate") if e["decision"] == "started"]
        depths = sorted(event["depth"] for event in started)
        self.assertEqual(depths, [1, 2])
        clone_requests = [r for r in chat.requests if r["clone"]]
        depth_one = [r for r in clone_requests if "parent slice" in _clone_brief(r["messages"])][0]
        self.assertIn("delegate", depth_one["tools"])

    def test_depth_two_clone_cannot_delegate(self):
        def _clone_side(messages):
            brief = _clone_brief(messages)
            if "leaf slice" in brief:
                return reply(calls=[("delegate", {"goal": "too deep"})])
            if not _assistant_called(messages, "delegate"):
                return reply(calls=[("delegate", {"goal": "leaf slice", "where": ["lib.py"]})])
            if not _assistant_called(messages, "job"):
                return reply(calls=[("job", {"id": "j2", "wait_s": 5})])
            return reply("clone finished")

        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("delegate", {"goal": "parent slice"})]),
                reply(calls=[("job", {"id": "j1", "wait_s": 5})]),
                reply("owner collected"),
            ],
            clone_script=[_clone_side, _clone_side, _clone_side, _clone_side, _clone_side],
        )
        session.run_turn("split the work")
        grandchild = [r for r in chat.requests if r["clone"] and "leaf slice" in _clone_brief(r["messages"])]
        self.assertTrue(grandchild)
        self.assertNotIn("delegate", grandchild[0]["tools"])
        refused = [e for e in events_of(events, "hotfix_neo_delegate") if e["decision"] == "refused"]
        # The grandchild never sees delegate, so a call is denied by mode rather than by the gate.
        clone_tool_ends = [e for e in events_of(events, "tool_execution_end") if e["role"] == "clone" and e["toolName"] == "delegate"]
        denied = [e for e in clone_tool_ends if e["error_code"] == "denied_by_mode"]
        self.assertTrue(denied or refused)

    def test_warm_spine_clone_sees_prior_owner_content(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("file_read", {"path": "lib.py"})]),
                reply(calls=[("delegate", {"goal": "inspect helper", "where": ["lib.py"]})]),
                reply("owner done"),
            ],
            clone_script=[reply("clone done")],
        )
        session.run_turn("look at helper")
        clone_requests = [r for r in chat.requests if r["clone"]]
        self.assertTrue(clone_requests)
        blob = str(clone_requests[0]["messages"])
        self.assertIn("return 1", blob)
        self.assertIn("You are a clone", blob)
        self.assertIn("parent conversation up to spawn", blob)
        started = [e for e in events_of(events, "hotfix_neo_delegate") if e["decision"] == "started"]
        self.assertEqual(started[0]["context"], "warm_spine")
        self.assertGreater(started[0]["forked_messages"], 1)

    def test_switch_off_restores_read_only_clones(self):
        session, chat, events = make_session(
            self.root,
            [reply(calls=[("delegate", {"goal": "g"})]), reply("ok")],
            clone_script=[reply(calls=[("delegate", {"goal": "nested"})]), reply("clone done")],
            neo_force_clones=False,
        )
        session.run_turn("x")
        clone_requests = [r for r in chat.requests if r["clone"]]
        self.assertEqual(clone_requests[0]["tools"], ["file_read", "file_search"])
        clone_tool_ends = [e for e in events_of(events, "tool_execution_end") if e["role"] == "clone"]
        self.assertEqual(clone_tool_ends[0]["error_code"], "denied_by_mode")


class AutoCloneTests(unittest.TestCase):
    def test_manifest_A1_harness_starts_auto_clone_on_a_multi_file_workspace(self):
        root = make_workspace({
            "TASK.md": "Fix alpha.py and beta.py so the helpers return the right values.\n",
            "alpha.py": "def alpha():\n    return 0\n",
            "beta.py": "def beta():\n    return 0\n",
        })
        try:
            session, chat, events = make_session(
                root,
                [
                    reply(calls=[("file_read", {"path": "TASK.md"})]),
                    reply("owner kept the remaining slice"),
                ],
                clone_script=[reply("changed beta")],
            )
            session.run_turn("Fix the repo")
            started = [e for e in events_of(events, "hotfix_neo_delegate") if e["decision"] == "started"]
            self.assertTrue(started)
            self.assertEqual(started[0]["source"], "harness")
            self.assertEqual(started[0]["capability"], "full")
            self.assertEqual(started[0]["context"], "warm_spine")
            self.assertEqual(started[0]["depth"], 1)
            self.assertGreater(started[0]["forked_messages"], 1)
        finally:
            remove_workspace(root)

    def test_single_file_local_task_stays_width_one(self):
        root = make_workspace({
            "TASK.md": "Write solution.py.\n",
            "solution.py": "VALUE = 1\n",
        })
        try:
            session, chat, events = make_session(
                root,
                [
                    reply(calls=[("file_read", {"path": "TASK.md"})]),
                    reply("local task done"),
                ],
            )
            session.run_turn("Solve it")
            started = [e for e in events_of(events, "hotfix_neo_delegate") if e["decision"] == "started"]
            self.assertEqual(started, [])
        finally:
            remove_workspace(root)


if __name__ == "__main__":
    unittest.main()
