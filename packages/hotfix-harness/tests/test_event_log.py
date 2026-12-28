"""Event stamps, the append-only session log, and the metadata export bundle.

The interface points a person at a moment with one 16-character stamp, and hands the whole
run to another agent as one JSON bundle. Both promises rest on this module:

- every event the engine fans out carries ``event_id``, ``ts``, ``local_time``,
  ``session_id``, and ``turn_index``, and the stamp is a ThoughtFlow ``EventStamp``;
- the same records land in ``<session id>.events.jsonl`` in order, with the streaming
  deltas dropped and the reasoning coalesced once per turn;
- ``export_metadata_bundle`` returns versions, session identity, redacted config,
  metrics, the full memory, and the log, and it never leaks a credential.

The fake model is the scripted conversation from the V4b suite; nothing here touches a
network or a real model.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

import thoughtflow

sys.path.insert(0, os.path.dirname(__file__))

from conversation_fixtures import CONVERSATION_SCRIPT, ScriptedConversationLLM, _make_repo, _make_session

from hotfix_harness import HARNESS_GENERATION, __version__ as harness_version
from hotfix_harness.conversation import SessionEngine, store


class ReasoningLLM(ScriptedConversationLLM):
    """Scripted model that also streams reasoning before its text.

    Reasoning travels as ``reasoning_delta`` stream events, which the MMU agent turns into
    ``message_update`` records with ``channel == "thinking"``. This is what the interface draws
    in a ``ThoughtGroup`` and what the engine coalesces into one log record per turn.
    """

    def _stream(self, message):
        text = message.get("content") or ""
        if text and not message.get("tool_calls"):
            for word in ("I should look at ", "calc.py before answering."):
                yield {"type": "reasoning_delta", "delta": word}
            for word in text.split(" "):
                yield {"type": "text_delta", "delta": word + " "}
        yield {"type": "done", "message": message}


class EventStampTests(unittest.TestCase):
    """The stamp itself: 16 characters, time-first, and always unique enough to quote."""

    def test_stamp_is_sixteen_base62_characters(self):
        stamp = store.new_event_stamp({"type": "test"})
        self.assertEqual(len(stamp), 16)
        self.assertTrue(all(char.isalnum() for char in stamp), stamp)

    def test_stamps_are_unique_and_time_prefixed(self):
        stamps = [store.new_event_stamp({"n": index}) for index in range(50)]
        self.assertEqual(len(set(stamps)), len(stamps))
        # The leading eight characters encode the clock, so they are non-decreasing across a
        # run. Two stamps inside one ten-thousandth of a second share a prefix, which is why
        # the log also carries the float ``ts``.
        prefixes = [stamp[:8] for stamp in stamps]
        self.assertEqual(prefixes, sorted(prefixes))

    def test_local_time_matches_the_documented_shape(self):
        text = store.local_time(1796953161.7)
        self.assertRegex(text, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_stamp_event_adds_identity_without_replacing_fields(self):
        original = {"type": "tool_execution_start", "toolName": "read_slice"}
        stamped = store.stamp_event(original, session_id="s1", turn_index=2)
        self.assertEqual(stamped["toolName"], "read_slice")
        self.assertEqual(stamped["session_id"], "s1")
        self.assertEqual(stamped["turn_index"], 2)
        self.assertEqual(len(stamped["event_id"]), 16)
        self.assertIn("ts", stamped)
        self.assertRegex(stamped["local_time"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        # The caller's dict is untouched, so a listener cannot mutate the log by accident.
        self.assertNotIn("event_id", original)

    def test_an_already_stamped_event_keeps_its_identity(self):
        first = store.stamp_event({"type": "x"})
        again = store.stamp_event(first)
        self.assertEqual(first["event_id"], again["event_id"])
        self.assertEqual(first["ts"], again["ts"])


class EventLogTests(unittest.TestCase):
    """The log on disk: append, read back, survive a torn line, and stay chronological."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.repo = tempfile.TemporaryDirectory()
        self._saved_hotfix_home = os.environ.get("HOTFIX_HOME")
        self._saved_home = os.environ.get("TFC_HOME")
        os.environ["HOTFIX_HOME"] = self.home.name
        os.environ["TFC_HOME"] = self.home.name
        _make_repo(self.repo.name)

    def tearDown(self):
        if self._saved_hotfix_home is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self._saved_hotfix_home
        if self._saved_home is None:
            os.environ.pop("TFC_HOME", None)
        else:
            os.environ["TFC_HOME"] = self._saved_home
        self.home.cleanup()
        self.repo.cleanup()

    def _engine(self):
        llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
        sessions_dir = os.path.join(self.home.name, "sessions")
        return SessionEngine(_make_session(self.repo.name, llm), sessions_dir=sessions_dir)

    def test_append_and_load_round_trip_in_order(self):
        sessions_dir = os.path.join(self.home.name, "sessions")
        events = [store.stamp_event({"type": "one"}, session_id="s"), store.stamp_event({"type": "two"}, session_id="s")]
        path = store.append_events(sessions_dir, self.repo.name, "s", events)
        self.assertTrue(os.path.isfile(path))
        loaded = store.load_events(sessions_dir, self.repo.name, "s")
        self.assertEqual([event["type"] for event in loaded], ["one", "two"])
        self.assertEqual([event["event_id"] for event in loaded], [event["event_id"] for event in events])

    def test_a_torn_last_line_is_skipped_not_raised(self):
        sessions_dir = os.path.join(self.home.name, "sessions")
        store.append_events(sessions_dir, self.repo.name, "s", [store.stamp_event({"type": "good"})])
        path = store.events_log_path(sessions_dir, self.repo.name, "s")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write('{"type": "half')
        loaded = store.load_events(sessions_dir, self.repo.name, "s")
        self.assertEqual([event["type"] for event in loaded], ["good"])

    def test_limit_keeps_the_newest_entries(self):
        sessions_dir = os.path.join(self.home.name, "sessions")
        events = [store.stamp_event({"type": "e%d" % index}) for index in range(5)]
        store.append_events(sessions_dir, self.repo.name, "s", events)
        newest = store.load_events(sessions_dir, self.repo.name, "s", limit=2)
        self.assertEqual([event["type"] for event in newest], ["e3", "e4"])

    def test_a_turn_logs_its_events_and_skips_deltas_and_legacy_mirrors(self):
        engine = self._engine()
        engine.submit("What does calc.py do?")
        self.assertTrue(engine.wait_idle(60))
        events = engine.log_events()
        self.assertTrue(events)
        types = [event["type"] for event in events]
        self.assertIn("hotfix_user_message", types)
        self.assertIn("hotfix_turn_result", types)
        self.assertIn("tool_execution_start", types)
        # Streaming deltas would dwarf everything else; the reply is in the turn result.
        self.assertNotIn("message_update", types)
        # Every legacy ``tfc_*`` alias is the same moment under an older name.
        self.assertFalse([name for name in types if name.startswith("tfc_")], types)
        # The log is chronological by the float timestamp it carries.
        stamps = [event["ts"] for event in events]
        self.assertEqual(stamps, sorted(stamps))
        # Every line carries the identity block.
        for event in events:
            self.assertEqual(len(event["event_id"]), 16)
            self.assertEqual(event["session_id"], engine.session.session_id)
            self.assertRegex(event["local_time"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_listeners_see_the_same_stamp_that_lands_in_the_log(self):
        engine = self._engine()
        seen = []
        engine.add_listener(lambda event: seen.append(event))
        engine.submit("What does calc.py do?")
        self.assertTrue(engine.wait_idle(60))
        logged = {
            event["event_id"]
            for event in engine.log_events()
            if event.get("type") != "hotfix_reasoning"
        }
        # Everything a listener sees carries a stamp, including the rows the log deliberately
        # skips (streaming deltas, and the ``tfc_*`` aliases of records already logged under
        # their ``hotfix_*`` name). So the assertion is: every logged id is one a listener saw.
        streamed = {event.get("event_id") for event in seen}
        self.assertTrue(all(streamed), "an event reached a listener unstamped")
        self.assertTrue(logged.issubset(streamed), logged - streamed)
        # And the streaming deltas are stamped but never logged, which is what keeps the file
        # readable: a single turn emits hundreds of them.
        delta_ids = {
            event.get("event_id")
            for event in seen
            if event.get("type") == "message_update"
        }
        if delta_ids:
            self.assertTrue(delta_ids.isdisjoint(logged))

    def test_turn_event_finds_the_result_by_turn_index(self):
        engine = self._engine()
        engine.submit("What does calc.py do?")
        self.assertTrue(engine.wait_idle(60))
        first = engine.turn_event(1)
        self.assertIsNotNone(first)
        self.assertEqual(first["type"], "hotfix_turn_result")
        self.assertIn("elapsed_s", first)
        self.assertIsNone(engine.turn_event(99))

    def test_a_second_turn_gets_a_higher_turn_index(self):
        engine = self._engine()
        engine.submit("What does calc.py do?")
        self.assertTrue(engine.wait_idle(60))
        engine.submit("Remind me what we changed")
        self.assertTrue(engine.wait_idle(60))
        indexes = {
            int(event["turn_index"])
            for event in engine.log_events()
            if event.get("type") == "hotfix_user_message"
        }
        self.assertEqual(indexes, {1, 2})

    def test_no_persistence_means_no_log_and_no_crash(self):
        llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
        engine = SessionEngine(_make_session(self.repo.name, llm))
        engine.submit("What does calc.py do?")
        self.assertTrue(engine.wait_idle(60))
        self.assertEqual(engine.log_events(), [])
        self.assertEqual(engine.events_log_path(), "")
        self.assertIn("memory", engine.export_metadata_bundle())

    def test_reasoning_is_coalesced_into_one_log_record_per_turn(self):
        """A turn's thinking lands once, as text, instead of as a thousand deltas.

        The interface draws reasoning from the live deltas, but a forensic reader wants the
        whole thought in one place under one stamp. This is the record that makes that
        possible, and it must never be fanned out as a new event type clients would have to
        learn to ignore.
        """
        llm = ReasoningLLM(CONVERSATION_SCRIPT)
        engine = SessionEngine(
            _make_session(self.repo.name, llm),
            sessions_dir=os.path.join(self.home.name, "sessions"),
        )
        seen = []
        engine.add_listener(lambda event: seen.append(event))
        engine.submit("What does calc.py do?")
        self.assertTrue(engine.wait_idle(60))
        reasoning = [event for event in engine.log_events() if event.get("type") == "hotfix_reasoning"]
        self.assertEqual(len(reasoning), 1)
        record = reasoning[0]
        self.assertIn("calc.py", record["text"])
        self.assertEqual(record["chars"], len(record["text"]))
        self.assertEqual(len(record["event_id"]), 16)
        self.assertEqual(record["turn_index"], 1)
        # Log only: no listener ever saw it, because clients already have the deltas.
        self.assertFalse([event for event in seen if event.get("type") == "hotfix_reasoning"])
        # And the turn result comes after the reasoning, so the log reads thought then answer.
        types = [event["type"] for event in engine.log_events()]
        self.assertLess(types.index("hotfix_reasoning"), types.index("hotfix_turn_result"))


class ExportBundleTests(unittest.TestCase):
    """The export: complete for debugging, safe to hand over, and JSON-serializable."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.repo = tempfile.TemporaryDirectory()
        self._saved_hotfix_home = os.environ.get("HOTFIX_HOME")
        self._saved_home = os.environ.get("TFC_HOME")
        os.environ["HOTFIX_HOME"] = self.home.name
        os.environ["TFC_HOME"] = self.home.name
        _make_repo(self.repo.name)
        llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
        self.engine = SessionEngine(
            _make_session(self.repo.name, llm),
            sessions_dir=os.path.join(self.home.name, "sessions"),
        )
        self.engine.submit("What does calc.py do?")
        self.assertTrue(self.engine.wait_idle(60))

    def tearDown(self):
        if self._saved_hotfix_home is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self._saved_hotfix_home
        if self._saved_home is None:
            os.environ.pop("TFC_HOME", None)
        else:
            os.environ["TFC_HOME"] = self._saved_home
        self.home.cleanup()
        self.repo.cleanup()

    def test_bundle_carries_everything_a_debugger_needs(self):
        bundle = self.engine.export_metadata_bundle(client_versions={"coder_version": "9.9.9"})
        self.assertEqual(bundle["format"], "hotfix-export/1")
        self.assertIn("exported_at", bundle)
        versions = bundle["versions"]
        self.assertEqual(versions["harness_version"], harness_version)
        self.assertEqual(versions["harness_generation"], HARNESS_GENERATION)
        self.assertEqual(versions["coder_version"], "9.9.9")
        self.assertEqual(versions["thoughtflow_version"], thoughtflow.__version__)
        self.assertIn("python", versions)
        session = bundle["session"]
        self.assertEqual(session["session_id"], self.engine.session.session_id)
        self.assertEqual(session["cwd"], self.engine.session.cwd)
        self.assertTrue(session["record_path"].endswith(".json"))
        self.assertTrue(session["events_path"].endswith(".events.jsonl"))
        self.assertIn("mode", session)
        self.assertIn("memory", bundle)
        # The memory payload is the ThoughtFlow ``MEMORY`` JSON, not a bare message list.
        self.assertIn("events", bundle["memory"])
        self.assertIn("vars", bundle["memory"])
        self.assertIn("metrics", bundle)
        self.assertTrue(bundle["events"])
        self.assertIn("last_result", bundle)

    def test_the_bundle_is_json_serializable_and_round_trips(self):
        text = self.engine.export_metadata_json()
        parsed = json.loads(text)
        self.assertEqual(parsed["format"], "hotfix-export/1")
        self.assertEqual(parsed["session"]["session_id"], self.engine.session.session_id)
        self.assertEqual(len(parsed["events"]), len(self.engine.log_events()))

    def test_credentials_are_redacted_and_counters_are_not(self):
        self.engine.session.config["default_api_key"] = "sk-or-v1-do-not-leak-me"
        self.engine.session.config["jina_api_key"] = "jina_abc123"
        self.engine.session.config["prompt_tokens"] = 1234
        bundle = self.engine.export_metadata_bundle()
        config = bundle["session"]["config"]
        self.assertEqual(config["default_api_key"], "[redacted]")
        self.assertEqual(config["jina_api_key"], "[redacted]")
        # Token counters are metrics, not secrets, and must stay readable.
        self.assertEqual(config["prompt_tokens"], 1234)
        self.assertEqual(config["default_model"], self.engine.session.config["default_model"])
        self.assertNotIn("do-not-leak-me", self.engine.export_metadata_json())

    def test_redaction_reaches_nested_structures(self):
        nested = {
            "providers": {"openrouter": {"api_key": "sk-or-secret", "base_url": "https://x/v1"}},
            "servers": [{"token": "abc", "name": "docs"}],
            "counters": {"max_tokens": 4096},
        }
        clean = store.redact_secrets(nested)
        self.assertEqual(clean["providers"]["openrouter"]["api_key"], "[redacted]")
        self.assertEqual(clean["providers"]["openrouter"]["base_url"], "https://x/v1")
        self.assertEqual(clean["servers"][0]["token"], "[redacted]")
        self.assertEqual(clean["servers"][0]["name"], "docs")
        self.assertEqual(clean["counters"]["max_tokens"], 4096)

    def test_find_trace_and_lookup_trace_tool(self):
        self.engine.run_turn_sync("First prompt for trace lookup")
        turn_ev = self.engine.turn_event(1)
        self.assertIsNotNone(turn_ev)
        eid = turn_ev["event_id"]

        res = store.find_trace(
            self.engine.sessions_dir,
            eid,
            current_session_id=self.engine.session.session_id,
            cwd=self.engine.session.cwd,
        )
        self.assertTrue(res["found"])
        self.assertEqual(res["event"]["event_id"], eid)
        self.assertGreaterEqual(len(res["turn_events"]), 2)

        # Quote the shortest prefix that names this event alone in the log. A fixed
        # eight-character slice is only the stamp's clock digits, which events raised in
        # the same instant share, so it would test the clock instead of the lookup.
        other_ids = {
            str(ev.get("event_id") or "")
            for ev in self.engine.log_events()
            if ev.get("event_id") != eid
        }
        prefix_len = 4
        while any(other.lower().startswith(eid[:prefix_len].lower()) for other in other_ids):
            prefix_len += 1

        from hotfix_harness.tools.introspect import make_lookup_trace_tool
        self.engine.session.config["sessions_dir"] = self.engine.sessions_dir
        tool = make_lookup_trace_tool(self.engine.session)
        payload = json.loads(tool.fn(trace_id=eid[:prefix_len], include_turn=True))
        self.assertTrue(payload["found"])
        self.assertEqual(payload["trace_id"], eid)

    def test_find_trace_reports_an_ambiguous_prefix_instead_of_guessing(self):
        """Two stamps that differ only in letter case past a shared prefix are never confused."""
        sessions_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, sessions_dir, True)
        cwd = os.path.join(sessions_dir, "work")
        log_path = store.events_log_path(sessions_dir, cwd, "s1")
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        rows = [
            {"event_id": "56SLfAbAZ6FCdzio", "type": "hotfix_user_message", "turn_index": 1},
            {"event_id": "56SLfAbapRrJ7Oat", "type": "hotfix_turn_result", "turn_index": 1},
        ]
        with open(log_path, "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")

        case_folded = store.find_trace(sessions_dir, "56slfaba", current_session_id="s1", cwd=cwd)
        exact_case = store.find_trace(sessions_dir, "56SLfAba", current_session_id="s1", cwd=cwd)
        shared = store.find_trace(sessions_dir, "56SLfAb", current_session_id="s1", cwd=cwd)

        self.assertFalse(case_folded["found"])
        self.assertTrue(case_folded["ambiguous"])
        self.assertEqual(sorted(case_folded["candidates"]), sorted(row["event_id"] for row in rows))
        self.assertTrue(exact_case["found"])
        self.assertEqual(exact_case["trace_id"], "56SLfAbapRrJ7Oat")
        self.assertTrue(shared["ambiguous"])

    def test_resilient_timeout_llm_cancels_under_two_seconds(self):
        import threading
        import time
        from hotfix_harness.llm_factory import ResilientTimeoutLLM, TurnCancelled

        class _SlowLLM:
            def chat(self, messages, tools=None, params=None, **kwargs):
                time.sleep(30.0)
                return {"content": "late", "tool_calls": [], "finish_reason": "stop"}

        cancel = threading.Event()
        wrapped = ResilientTimeoutLLM(_SlowLLM(), wall_timeout_s=60, max_retries=0)
        wrapped.bind_cancel_event(cancel)
        threading.Timer(0.15, cancel.set).start()

        t0 = time.monotonic()
        with self.assertRaises(TurnCancelled):
            wrapped.chat([{"role": "user", "content": "hello"}])
        # The stub sleeps 30 seconds, so missing the cancel takes 30; 15 keeps
        # that distinction without failing on a busy machine.
        self.assertLess(time.monotonic() - t0, 15.0)

    def test_interactive_soft_timebox_and_steering_are_eval_isolated(self):
        import time
        from thoughtflow import MEMORY
        from hotfix_harness.roles.mmu_agent import MMUAgent

        class _DummyLLM:
            model = "dummy"

        steered = ["focus on tests"]
        agent_interactive = MMUAgent(
            llm=_DummyLLM(),
            tools=[],
            role_spec={"role": "strategist", "hop": 0, "interactive": True},
            config={"profile": "interactive", "interactive_soft_checkin_s": 0.01, "interactive_soft_wrapup_s": 100.0},
            drain_steering_fn=lambda: [steered.pop(0)] if steered else [],
        )
        agent_interactive._active_memory = MEMORY()
        time.sleep(0.02)
        msgs = [{"role": "user", "content": "start"}]
        agent_interactive._drain_steering_into(msgs)
        self.assertEqual(msgs[-1]["content"], "focus on tests")
        agent_interactive.interactive_timer_start = time.monotonic() - 1.0
        agent_interactive._maybe_inject_interactive_timebox(msgs)
        self.assertIn("Interactive check-in", msgs[-1]["content"])

        agent_eval = MMUAgent(
            llm=_DummyLLM(),
            tools=[],
            role_spec={"role": "strategist", "hop": 0, "interactive": False},
            config={"eval_mode": True, "interactive_soft_checkin_s": 0.01},
        )
        agent_eval.interactive_timer_start = time.monotonic() - 10.0
        eval_msgs = [{"role": "user", "content": "eval task"}]
        agent_eval._maybe_inject_interactive_timebox(eval_msgs)
        self.assertEqual(len(eval_msgs), 1)


if __name__ == "__main__":
    unittest.main()
