"""The agent loop: tool steps, parallel reads, notices, finish checks, limits, and errors."""

import json
import os
import sys
import threading
import time
import unittest

from hotfix_harness.neo.context import fit_context
from thoughtflow.llm_chat import ChatError

# The forge runs discovery from the build root (``-t .``), so the fixture module is found by path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import ScriptedChat, events_of, make_session, make_workspace, remove_workspace, reply


def _last_user_text(messages):
    for message in reversed(messages):
        if message.get("role") == "user":
            return str(message.get("content"))
    return ""


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"calc.py": "def add(a, b):\n    return a - b\n", "b.py": "B = 2\n"})

    def tearDown(self):
        remove_workspace(self.root)

    def test_read_edit_answer_flow(self):
        session, chat, events = make_session(self.root, [
            reply(calls=[("file_read", {"path": "calc.py"})]),
            reply(calls=[("file_edit", {"path": "calc.py", "old": "a - b", "new": "a + b"})]),
            reply("Fixed add in calc.py."),
        ])
        result = session.run_turn("Fix add")
        self.assertEqual(result["reply"], "Fixed add in calc.py.")
        self.assertEqual(result["changed_files"], ["calc.py"])
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        self.assertEqual(result["metrics"]["steps"], 3)
        starts = events_of(events, "tool_execution_start")
        self.assertEqual([e["toolName"] for e in starts], ["file_read", "file_edit"])
        self.assertEqual(starts[0]["role"], "owner")
        self.assertEqual(starts[0]["hop"], 0)
        self.assertEqual(len(events_of(events, "hotfix_mmu_telemetry")), 3)
        self.assertEqual(len(events_of(events, "hotfix_neo_route")), 1)
        self.assertEqual(len(events_of(events, "hotfix_neo_close")), 1)

    def test_independent_reads_run_in_one_step(self):
        session, chat, events = make_session(self.root, [
            reply(calls=[("file_read", {"path": "calc.py"}), ("file_read", {"path": "b.py"})]),
            reply("Both read."),
        ])
        session.run_turn("Read both")
        second = chat.requests[1]["messages"]
        tool_results = [m for m in second if m.get("role") == "tool"]
        self.assertEqual(len(tool_results), 2)
        self.assertIn("B = 2", tool_results[1]["content"])
        ends = events_of(events, "tool_execution_end")
        self.assertTrue(all("elapsed_s" in e for e in ends))

    def test_background_job_result_arrives_as_a_notice(self):
        def _slow_step(messages):
            time.sleep(0.6)
            return reply(calls=[("file_read", {"path": "b.py"})])

        def _check_notice(messages):
            text = _last_user_text(messages)
            return reply("saw notice" if "[Harness notice]" in text and "build done" in text else "no notice")

        session, chat, events = make_session(self.root, [
            reply(calls=[("shell", {"command": "sleep 0.2; echo build done", "wait_s": 0})]),
            _slow_step,
            _check_notice,
        ])
        result = session.run_turn("Build")
        self.assertEqual(result["reply"], "saw notice")
        self.assertEqual(result["metrics"]["background_jobs"], 1)
        self.assertEqual(len(events_of(events, "hotfix_neo_notice")), 1)

    def test_interactive_reply_keeps_jobs_running_with_a_footer(self):
        session, chat, events = make_session(self.root, [
            reply(calls=[("shell", {"command": "sleep 5", "wait_s": 0})]),
            reply("Started the build."),
        ])
        result = session.run_turn("Build")
        self.assertEqual(len(chat.requests), 2)
        self.assertIn("Still running: j1", result["reply"])
        self.assertEqual(session.jobs.get("j1")["status"], "running")
        session.close()

    def test_eval_reply_reaps_jobs_after_one_reminder(self):
        session, chat, events = make_session(self.root, [
            reply(calls=[("file_edit", {"path": "b.py", "old": "B = 2", "new": "B = 3"})]),
            reply(calls=[("shell", {"command": "sleep 5", "wait_s": 0})]),
            reply("Done."),
            reply("Done anyway."),
        ], profile="eval")
        result = session.run_turn("Change B")
        self.assertIn("will be stopped when you reply", _last_user_text(chat.requests[3]["messages"]))
        self.assertEqual(result["reply"], "Done anyway.")
        self.assertEqual(session.jobs.get("j1")["status"], "stopped")

    def test_length_cutoff_is_not_treated_as_done(self):
        session, chat, events = make_session(self.root, [
            reply("here is a huge unfinished solution dump", finish="length"),
            reply(calls=[("file_edit", {"path": "calc.py", "old": "a - b", "new": "a + b"})]),
            reply("Fixed add in calc.py."),
        ], profile="eval")
        result = session.run_turn("Fix add")
        self.assertEqual(result["reply"], "Fixed add in calc.py.")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        self.assertIn("cut off at the output token limit", _last_user_text(chat.requests[1]["messages"]))
        self.assertEqual(result["changed_files"], ["calc.py"])

    def test_truncated_tool_arguments_stay_valid_json_in_history(self):
        # A length-cut write used to leave unterminated JSON in the next request,
        # and CoreWeave answered HTTP 400 instead of letting the trial continue.
        truncated = '{"path": "calc.py", "content": "unterminated'
        session, chat, events = make_session(self.root, [
            reply(calls=[("file_write", {"path": "calc.py"})], finish="length", raw_arguments=truncated),
            reply(calls=[("file_edit", {"path": "calc.py", "old": "a - b", "new": "a + b"})]),
            reply("Fixed add in calc.py."),
        ], profile="eval")
        result = session.run_turn("Fix add")
        self.assertEqual(result["reply"], "Fixed add in calc.py.")
        assistant = None
        for message in chat.requests[1]["messages"]:
            if message.get("role") == "assistant" and message.get("tool_calls"):
                assistant = message
                break
        self.assertIsNotNone(assistant)
        raw = assistant["tool_calls"][0]["function"]["arguments"]
        parsed = json.loads(raw)
        self.assertIsInstance(parsed, dict)
        self.assertIn("cut off at the output token limit", _last_user_text(chat.requests[1]["messages"]))

    def test_eval_finish_without_change_gets_one_reminder(self):
        session, chat, events = make_session(self.root, [reply("Nothing to do."), reply("Still nothing.")], profile="eval")
        result = session.run_turn("Fix add")
        self.assertEqual(len(chat.requests), 2)
        self.assertIn("without having changed any file", _last_user_text(chat.requests[1]["messages"]))
        self.assertIn("Write the change now", _last_user_text(chat.requests[1]["messages"]))
        self.assertEqual(result["reply"], "Still nothing.")
        self.assertTrue(result["metrics"]["empty_done_refused"])

    def test_step_limit_warns_on_the_last_step_then_stops(self):
        always_read = [reply(calls=[("file_read", {"path": "b.py"})]) for _ in range(5)]
        session, chat, events = make_session(self.root, always_read, neo_max_steps=2)
        result = session.run_turn("Loop")
        self.assertEqual(result["metrics"]["stop_reason"], "step_limit")
        self.assertIn("last step", _last_user_text(chat.requests[1]["messages"]))
        self.assertIn("step limit", result["reply"])

    def test_cancel_stops_before_the_model_is_called(self):
        session, chat, events = make_session(self.root, [reply("never")])
        session.cancel_event.set()
        result = session.run_turn("Anything")
        self.assertEqual(result["metrics"]["stop_reason"], "cancelled")
        self.assertEqual(chat.requests, [])

    def test_wall_budget_stops_the_loop(self):
        def _slow_read(messages):
            time.sleep(0.1)
            return reply(calls=[("file_read", {"path": "b.py"})])

        session, chat, events = make_session(self.root, [_slow_read, reply("never")], trial_wall_budget_seconds=0.05)
        result = session.run_turn("Anything")
        self.assertEqual(len(chat.requests), 1)
        self.assertEqual(result["metrics"]["stop_reason"], "wall_budget")
        self.assertIn("wall budget", result["reply"])

    def test_token_budget_after_prose_names_the_stop(self):
        # Earlier prose used to hide a token-budget stop, so a cut-off trial
        # could look finished.
        session, chat, events = make_session(
            self.root,
            [reply("Working on it.", calls=[("file_read", {"path": "b.py"})]), reply("never")],
            trial_token_budget=50,
        )
        result = session.run_turn("Go")
        self.assertEqual(result["metrics"]["stop_reason"], "token_budget")
        self.assertIn("Working on it.", result["reply"])
        self.assertIn("token budget", result["reply"])


class LandWriteTests(unittest.TestCase):
    """Ported NEO-01D owner-loop stop and write policy, driven by a scripted model."""

    def setUp(self):
        self.root = make_workspace({
            "TASK.md": "Fix add in calc.py. The failing test names calc.py.\n",
            "calc.py": "def add(a, b):\n    return a - b\n",
            "b.py": "B = 2\n",
        })

    def tearDown(self):
        remove_workspace(self.root)

    def test_named_file_read_then_search_is_refused(self):
        session, chat, events = make_session(self.root, [
            reply(calls=[("file_read", {"path": "calc.py"})]),
            reply(calls=[("file_search", {"pattern": "add"})]),
            reply(calls=[("file_edit", {"path": "calc.py", "old": "a - b", "new": "a + b"})]),
            reply("Fixed add in calc.py."),
        ], profile="eval")
        result = session.run_turn("Fix add in calc.py")
        refused = None
        for message in chat.requests[2]["messages"]:
            if message.get("role") == "tool" and "Search refused" in str(message.get("content")):
                refused = message["content"]
        self.assertIsNotNone(refused)
        self.assertIn("calc.py", refused)
        self.assertEqual(result["changed_files"], ["calc.py"])
        commits = events_of(events, "hotfix_neo_write_commit")
        self.assertEqual(len(commits), 1)
        self.assertEqual(commits[0]["path"], "calc.py")
        self.assertEqual(commits[0]["action"], "write")

    def test_skip_receipt_unblocks_search(self):
        session, chat, events = make_session(self.root, [
            reply(calls=[("file_read", {"path": "calc.py"})]),
            reply("skip calc.py", calls=[("file_search", {"pattern": "B = 2"})]),
            reply(calls=[("file_edit", {"path": "b.py", "old": "B = 2", "new": "B = 3"})]),
            reply("Skipped calc.py and changed B."),
        ], profile="eval")
        result = session.run_turn("Fix add in calc.py")
        search_results = []
        for message in chat.requests[2]["messages"]:
            if message.get("role") == "tool":
                search_results.append(str(message.get("content")))
        self.assertTrue(any("b.py" in text and "Search refused" not in text for text in search_results))
        commits = events_of(events, "hotfix_neo_write_commit")
        self.assertEqual(commits[0]["action"], "skip")
        self.assertEqual(commits[0]["path"], "calc.py")
        self.assertEqual(result["metrics"]["stop_reason"], "done")

    def test_empty_done_is_refused_once(self):
        session, chat, events = make_session(
            self.root,
            [reply("Nothing to do."), reply("Still nothing.")],
            profile="eval",
        )
        result = session.run_turn("Fix add in calc.py")
        self.assertEqual(len(chat.requests), 2)
        self.assertIn("Write the change now", _last_user_text(chat.requests[1]["messages"]))
        self.assertEqual(result["reply"], "Still nothing.")
        self.assertEqual(result["changed_files"], [])
        self.assertTrue(result["metrics"]["empty_done_refused"])

    def test_token_budget_after_a_write_leaves_the_file_changed(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("file_edit", {"path": "calc.py", "old": "a - b", "new": "a + b"})]),
                reply("never"),
            ],
            profile="eval",
            trial_token_budget=50,
        )
        result = session.run_turn("Fix add in calc.py")
        self.assertEqual(result["metrics"]["stop_reason"], "token_budget")
        with open(os.path.join(self.root, "calc.py"), encoding="utf-8") as handle:
            self.assertIn("a + b", handle.read())
        self.assertTrue(result["metrics"]["kept_last_diff"])
        close = events_of(events, "hotfix_neo_close")[0]
        self.assertTrue(close["kept_last_diff"])

    def test_switch_off_restores_01c_search_and_finish(self):
        session, chat, events = make_session(
            self.root,
            [
                reply(calls=[("file_read", {"path": "calc.py"})]),
                reply(calls=[("file_search", {"pattern": "add"})]),
                reply("Nothing to do."),
                reply("Still nothing."),
            ],
            profile="eval",
            neo_land_write=False,
        )
        result = session.run_turn("Fix add in calc.py")
        search_text = ""
        for message in chat.requests[2]["messages"]:
            if message.get("role") == "tool":
                search_text = str(message.get("content"))
        self.assertNotIn("Search refused", search_text)
        self.assertIn("if no change is truly needed", _last_user_text(chat.requests[3]["messages"]))
        self.assertEqual(result["reply"], "Still nothing.")
        self.assertFalse(result["metrics"]["empty_done_refused"])
        self.assertEqual(events_of(events, "hotfix_neo_write_commit"), [])


class ModelErrorTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"a.py": "A = 1\n"})

    def tearDown(self):
        remove_workspace(self.root)

    def _failing_chat(self, retryable, failures):
        chat = ScriptedChat([reply("recovered")])
        original = chat.chat
        state = {"left": failures}

        def _chat(messages, tools=None, params=None, stream=False, cancel=None):
            if state["left"] > 0:
                state["left"] -= 1
                raise ChatError("upstream 503", retryable=retryable)
            return original(messages, tools=tools, params=params, stream=stream, cancel=cancel)

        chat.chat = _chat
        return chat

    def test_retryable_error_is_retried_once(self):
        chat = self._failing_chat(True, 1)
        session, _, _ = make_session(self.root, chat=chat)
        self.assertEqual(session.run_turn("hi")["reply"], "recovered")

    def test_non_retryable_error_stops_with_model_error(self):
        chat = self._failing_chat(False, 1)
        session, _, _ = make_session(self.root, chat=chat)
        result = session.run_turn("hi")
        self.assertEqual(result["metrics"]["stop_reason"], "model_error")
        self.assertIn("upstream 503", result["reply"])

    def test_model_error_after_prose_still_names_the_failure(self):
        # A later hung call used to keep the earlier sentence and hide the timeout.
        chat = ScriptedChat([
            reply("I'll start by inspecting the workspace.", calls=[("file_read", {"path": "a.py"})]),
        ])
        original = chat.chat
        state = {"calls": 0}

        def _chat(messages, tools=None, params=None, stream=False, cancel=None):
            state["calls"] += 1
            if state["calls"] > 1:
                raise ChatError("LLM chat call exceeded 150s wall-clock timeout", retryable=False)
            return original(messages, tools=tools, params=params, stream=stream, cancel=cancel)

        chat.chat = _chat
        session, _, _ = make_session(self.root, chat=chat)
        result = session.run_turn("hi")
        self.assertEqual(result["metrics"]["stop_reason"], "model_error")
        self.assertIn("I'll start by inspecting the workspace.", result["reply"])
        self.assertIn("exceeded 150s wall-clock timeout", result["reply"])
        self.assertIn("model error", result["reply"])

    def test_timeout_is_retried_once_then_recovers(self):
        chat = ScriptedChat([reply("recovered")])
        original = chat.chat
        state = {"left": 1}

        def _chat(messages, tools=None, params=None, stream=False, cancel=None):
            if state["left"] > 0:
                state["left"] -= 1
                raise TimeoutError("LLM chat call exceeded 150s wall-clock timeout")
            return original(messages, tools=tools, params=params, stream=stream, cancel=cancel)

        chat.chat = _chat
        session, _, _ = make_session(self.root, chat=chat)
        self.assertEqual(session.run_turn("hi")["reply"], "recovered")

    def test_second_timeout_stops_with_model_error(self):
        chat = ScriptedChat([reply("never")])
        original = chat.chat

        def _chat(messages, tools=None, params=None, stream=False, cancel=None):
            raise TimeoutError("LLM chat call exceeded 150s wall-clock timeout")

        chat.chat = _chat
        session, _, _ = make_session(self.root, chat=chat)
        result = session.run_turn("hi")
        self.assertEqual(result["metrics"]["stop_reason"], "model_error")
        self.assertIn("exceeded 150s wall-clock timeout", result["reply"])


class ContextTests(unittest.TestCase):
    def test_old_tool_results_are_elided_past_the_cap(self):
        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
        for step in range(10):
            messages.append({"role": "assistant", "content": "", "tool_calls": [{"id": "c%d" % step, "type": "function", "function": {"name": "file_read", "arguments": "{}"}}]})
            messages.append({"role": "tool", "tool_call_id": "c%d" % step, "content": "x" * 3500})
        elided = fit_context(messages, cap_tokens=10000)
        self.assertGreater(elided, 0)
        tool_messages = [m for m in messages if m["role"] == "tool"]
        self.assertTrue(tool_messages[0]["content"].startswith("[older tool result elided"))
        self.assertEqual(tool_messages[-1]["content"], "x" * 3500)
        self.assertEqual(tool_messages[0]["tool_call_id"], "c0")

    def test_small_context_is_untouched(self):
        messages = [{"role": "user", "content": "short"}]
        self.assertEqual(fit_context(messages, cap_tokens=10000), 0)

    def test_trace_args_rewrite_an_absolute_workspace_path(self):
        from hotfix_harness.neo.events import trace_args

        root = make_workspace({"solution.py": "VALUE = 1\n"})
        try:
            traced = trace_args("file_search", {"path": root, "pattern": "VALUE"}, cwd=root)
            self.assertEqual(traced["path"], ".")
            self.assertEqual(traced["pattern"], "VALUE")
            nested = trace_args("file_read", {"path": os.path.join(root, "solution.py")}, cwd=root)
            self.assertEqual(nested["path"], "solution.py")
        finally:
            remove_workspace(root)


if __name__ == "__main__":
    unittest.main()
