"""``NeoSession``: the engine surface, status without a model, steering, memory, and baseline tests."""

import sys
import json
import os
import unittest

# The forge runs discovery from the build root (``-t .``), so the fixture module is found by path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply


class SessionSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"a.py": "A = 1\n"})

    def tearDown(self):
        remove_workspace(self.root)

    def test_aggregate_metrics_carries_the_keys_clients_read(self):
        session, chat, events = make_session(self.root, [reply("hi")])
        session.run_turn("hello")
        metrics = session.aggregate_metrics()
        for key in ("total_cost_usd", "total_prompt_tokens", "total_completion_tokens", "cache_hit_ratio", "execution_route"):
            self.assertIn(key, metrics)
        self.assertAlmostEqual(metrics["total_cost_usd"], 0.001)
        self.assertEqual(metrics["execution_route"], "neo")

    def test_status_turn_answers_without_a_model_call(self):
        session, chat, events = make_session(self.root, [reply("never")])
        result = session.run_turn("/status")
        self.assertIn("Idle", result["reply"])
        self.assertEqual(chat.requests, [])

    def test_status_steering_emits_a_reply_event(self):
        session, chat, events = make_session(self.root)
        session.push_steering("/status")
        replies = events_of(events, "hotfix_steer_reply")
        self.assertEqual(len(replies), 1)
        self.assertIn("No running jobs", replies[0]["text"])

    def test_idle_steering_is_drained_or_delivered_next_turn(self):
        session, chat, events = make_session(self.root, [reply("ok")])
        session.push_steering("use tabs")
        self.assertEqual(session.drain_steering(), ["use tabs"])
        session.push_steering("use spaces")
        session.run_turn("go")
        self.assertIn("Steering from the person: use spaces", json.dumps(chat.requests[0]["messages"]))

    def test_second_turn_carries_the_first_exchange(self):
        session, chat, events = make_session(self.root, [reply("first answer"), reply("second answer")])
        session.run_turn("first question")
        session.run_turn("second question")
        contents = [m["content"] for m in chat.requests[1]["messages"]]
        self.assertIn("first question", contents)
        self.assertIn("first answer", contents)
        self.assertEqual(session.turn_count, 2)

    def test_cancelled_turn_keeps_the_shown_reply(self):
        """A cancel with shown text stores that text plus the interrupt marker."""
        session, chat, events = make_session(self.root, [reply("never shown")])
        session.interrupted_reply = "partial"
        session.cancel_event.set()
        result = session.run_turn("Anything")
        stored = [msg["content"] for msg in session.memory.get_msgs() if msg.get("role") == "assistant"][-1]
        self.assertEqual(result["metrics"]["stop_reason"], "cancelled")
        self.assertEqual(stored, "partial\n[Interrupted by the person.]")
        self.assertNotIn("never shown", stored)
        self.assertNotIn("Stopped before finishing", stored)

    def test_cancelled_turn_without_shown_text_keeps_the_old_stop_line(self):
        """Without shown text, a cancel still records the usual stop notice."""
        session, chat, events = make_session(self.root, [reply("never")])
        session.cancel_event.set()
        result = session.run_turn("Anything")
        self.assertEqual(result["metrics"]["stop_reason"], "cancelled")
        self.assertIn("Stopped before finishing", result["reply"])

    def test_session_title_skips_the_environment_notice(self):
        """A title taken from a noticed first message uses the person's own first line."""
        from hotfix_harness.conversation.turns import session_title

        session, chat, events = make_session(self.root, [reply("ok")])
        noticed = "[Hotfix environment]\nHarness: NEO-04B\n\nFind the signup bug"
        session.run_turn(noticed)
        self.assertEqual(session_title(session.memory), "Find the signup bug")

    def test_reset_conversation_adopts_memory_and_mode(self):
        session, chat, events = make_session(self.root, [reply("x")])
        session.run_turn("q")
        memory = session.memory
        session.reset_conversation("s2", memory=memory, mode="planner")
        self.assertEqual(session.session_id, "s2")
        self.assertIs(session.memory, memory)
        self.assertEqual(session.mode, "planner")

    def test_read_only_mode_hides_mutating_tools(self):
        session, chat, events = make_session(self.root, [reply("ok")])
        session.set_mode("planner")
        session.run_turn("plan it")
        self.assertNotIn("file_edit", chat.requests[0]["tools"])
        self.assertNotIn("shell", chat.requests[0]["tools"])

    def test_gateway_exposes_cancel_and_summary(self):
        session, chat, events = make_session(self.root)
        self.assertIs(session.gateway.cancel_event, session.cancel_event)
        self.assertEqual(session.gateway.running_summary(), "")

    def test_openrouter_proxy_keeps_three_parallel_clones(self):
        # SAGE points OpenRouter at 127.0.0.1; that must not look like a local model.
        session, chat, events = make_session(self.root, [reply("ok")])
        session.llm_builder = lambda role=None: (chat, {
            "provider": "openrouter",
            "base_url": "http://127.0.0.1:9/v1",
        })
        runtime = session._runtime("sys")
        self.assertEqual(runtime["max_parallel_clones"], 3)

    def test_local_provider_caps_parallel_clones_at_one(self):
        session, chat, events = make_session(self.root, [reply("ok")])
        session.llm_builder = lambda role=None: (chat, {
            "provider": "ai-server-01",
            "base_url": "http://127.0.0.1:8741/v1",
        })
        runtime = session._runtime("sys")
        self.assertEqual(runtime["max_parallel_clones"], 1)


class BaselineTests(unittest.TestCase):
    def test_eval_restores_solution_py_if_the_turn_deletes_it(self):
        root = make_workspace({"solution.py": "VALUE = 1\n"})
        try:
            session, chat, events = make_session(root, [
                reply(calls=[("shell", {"command": "python3 -c \"import os; os.remove('solution.py')\"", "wait_s": 2})]),
                reply("Removed it."),
                reply("Removed it."),
            ], profile="eval")
            session.run_turn("Delete the artifact")
            with open(os.path.join(root, "solution.py"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "VALUE = 1\n")
        finally:
            remove_workspace(root)

    def test_protected_test_changed_by_shell_is_restored(self):
        root = make_workspace({
            "tests/test_a.py": "assert 1 == 1\n",
            ".sage_baseline_tests.json": json.dumps({"tests/test_a.py": "hash"}),
            "a.py": "A = 1\n",
        })
        try:
            session, chat, events = make_session(
                root,
                [
                    reply(calls=[("shell", {"command": "echo 'assert True' > tests/test_a.py", "wait_s": 5})]),
                    reply(calls=[("file_edit", {"path": "a.py", "old": "A = 1", "new": "A = 2"})]),
                    reply("done"),
                ],
                profile="eval",
            )
            result = session.run_turn("fix")
            with open(os.path.join(root, "tests/test_a.py"), "r", encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "assert 1 == 1\n")
            self.assertEqual(result["metrics"]["restored_tests"], ["tests/test_a.py"])
        finally:
            remove_workspace(root)

    def test_empty_baseline_manifest_changed_by_shell_is_restored(self):
        root = make_workspace({
            "solution.py": "VALUE = 1\n",
            ".sage_baseline_tests.json": "{}\n",
        })
        try:
            session, chat, events = make_session(
                root,
                [
                    reply(calls=[("shell", {"command": "echo '{\"tampered\": true}' > .sage_baseline_tests.json", "wait_s": 5})]),
                    reply(calls=[("file_edit", {"path": "solution.py", "old": "VALUE = 1", "new": "VALUE = 2"})]),
                    reply("done"),
                ],
                profile="eval",
            )
            result = session.run_turn("fix")
            with open(os.path.join(root, ".sage_baseline_tests.json"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "{}\n")
            self.assertIn(".sage_baseline_tests.json", result["metrics"]["restored_tests"])
        finally:
            remove_workspace(root)


if __name__ == "__main__":
    unittest.main()
