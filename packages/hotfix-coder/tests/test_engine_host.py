"""The engine host and ``RemoteEngine``, joined by in-memory pipes.

No child process and no Textual: the host's ``serve`` loop runs on a thread with a fake engine, and a real ``RemoteEngine`` talks to it. What is pinned here is the boundary itself: calls, errors, missing members, events, the session view, identity, shutdown, and the threading rule that keeps an event from blocking a reply.
"""

import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from hotfix_coder import engine_client
from hotfix_coder.engine_client import RemoteEngine, open_engine
from hotfix_coder import engine_host
from hotfix_coder.engine_host import accept_current_mode_names, serve
from hotfix_harness import HARNESS_ID


WAIT_S = 2.0
IDENTITY = {"harness_id": "hfx-v8d", "harness_generation": "HFX-V8D", "version": "0.15.1"}


class FakeSession:
    """The session attributes the host reports."""

    def __init__(self):
        self.config = {"default_model": "m1"}
        self.cwd = "/work"
        self.home_dir = None
        self.session_id = "s1"
        self.mode = "agent"
        self.llm_builder = build_fake_client


def build_fake_client():
    """Stand in for the model client builder; only its module name matters."""


class FakeEngine:
    """An engine with part of the contract; ``fork`` is deliberately missing."""

    def __init__(self):
        self.session = FakeSession()
        self.listeners = []
        self.running = False
        self.aborted = False
        self.closed = False

    def add_listener(self, fn):
        self.listeners.append(fn)

    def emit(self, event):
        for fn in list(self.listeners):
            fn(event)

    def submit(self, text):
        if not text:
            raise ValueError("Empty message.")
        self.emit({"type": "hotfix_user_message", "text": text})
        self.emit({"type": "message_update", "delta": "a"})
        self.emit({"type": "queue_update"})
        return {"accepted": True}

    def set_mode(self, mode):
        self.session.mode = mode
        return mode

    def state(self):
        raise KeyError("broken")

    def is_running(self):
        return self.running

    def abort(self):
        self.aborted = True
        self.running = False

    def close(self):
        self.closed = True


class HostedEngineTests(unittest.TestCase):
    def connect(self, engine, expected_harness_id="hfx-v8d", opener=None):
        """Start ``serve`` on a thread and return ``(client, host_thread, hang_up_host)``."""
        request_read, request_write = os.pipe()
        reply_read, reply_write = os.pipe()
        host_reader = os.fdopen(request_read, "r", encoding="utf-8")
        host_writer = os.fdopen(reply_write, "w", encoding="utf-8")
        client_reader = os.fdopen(reply_read, "r", encoding="utf-8")
        client_writer = os.fdopen(request_write, "w", encoding="utf-8")
        if opener is None:
            def opener(_request):
                return engine, IDENTITY

        def run_host():
            try:
                serve(host_reader, host_writer, opener=opener)
            finally:
                host_writer.close()

        host = threading.Thread(target=run_host, daemon=True)
        host.start()

        def cleanup():
            if not client_writer.closed:
                client_writer.close()
            host.join(WAIT_S)
            host_reader.close()
            client_reader.close()

        self.addCleanup(cleanup)
        client = RemoteEngine(
            "hfx-v8d",
            client_reader,
            client_writer,
            {"cwd": "/work"},
            expected_harness_id=expected_harness_id,
            timeout=WAIT_S,
        )
        return client, host, host_writer.close

    def collect(self, client, count):
        """Return a list that fills with events and an event set at ``count``."""
        seen = []
        full = threading.Event()

        def listen(event):
            seen.append(event)
            if len(seen) >= count:
                full.set()

        client.add_listener(listen)
        return seen, full

    def test_hello_names_the_harness_and_mirrors_the_session(self):
        client, _host, _hang_up = self.connect(FakeEngine())

        self.assertEqual({"id": "hfx-v8d", "label": "HFX-V8D", "version": "0.15.1"}, client.harness)
        self.assertEqual("/work", client.session.cwd)
        self.assertEqual("s1", client.session.session_id)
        self.assertEqual(__name__, client.session.llm_builder.__module__)

    def test_a_call_returns_the_engine_value(self):
        client, _host, _hang_up = self.connect(FakeEngine())

        self.assertEqual({"accepted": True}, client.submit("hello"))
        self.assertFalse(client.is_running())

    def test_hyperlog_marks_name_the_call_that_reached_the_host(self):
        """A diagnostic launch records call_begin and call_end around each host call."""
        seen = []

        def capture(name, **facts):
            seen.append((name, facts.get("call"), facts.get("ok")))

        engine_host._answer.hyperlog_mark = capture
        self.addCleanup(lambda: setattr(engine_host._answer, "hyperlog_mark", None))
        client, _host, _hang_up = self.connect(FakeEngine())
        client.submit("hello")
        names = [row[0] for row in seen]
        self.assertIn("call_begin", names)
        self.assertIn("call_end", names)
        self.assertIn(("call_end", "submit", True), seen)

    def test_errors_keep_value_errors_and_wrap_the_rest(self):
        client, _host, _hang_up = self.connect(FakeEngine())

        with self.assertRaisesRegex(ValueError, "Empty message"):
            client.submit("")
        with self.assertRaisesRegex(RuntimeError, "broken"):
            client.state()

    def test_the_full_record_export_crosses_to_a_hosted_harness(self):
        """Save full record (JSON) must work when the harness runs in a child process."""

        class ExportingEngine(FakeEngine):
            def export_metadata_json(self, indent=2, client_versions=None):
                return json.dumps({"client": client_versions})

        client, _host, _hang_up = self.connect(ExportingEngine())

        text = client.export_metadata_json(client_versions={"coder_version": "1"})

        self.assertEqual(json.loads(text), {"client": {"coder_version": "1"}})

    def test_a_member_the_hosted_engine_lacks_is_absent_here_too(self):
        client, _host, _hang_up = self.connect(FakeEngine())

        self.assertTrue(hasattr(client, "set_mode"))
        self.assertFalse(hasattr(client, "fork"))
        self.assertFalse(hasattr(client, "switch_harness"))

    def test_events_arrive_in_order(self):
        client, _host, _hang_up = self.connect(FakeEngine())
        seen, full = self.collect(client, 3)

        client.submit("hello")

        self.assertTrue(full.wait(WAIT_S))
        self.assertEqual(
            ["hotfix_user_message", "message_update", "queue_update"],
            [event["type"] for event in seen],
        )

    def test_session_fields_are_fresh_when_the_call_returns(self):
        client, _host, _hang_up = self.connect(FakeEngine())

        client.set_mode("plan")

        self.assertEqual("plan", client.session.mode)

    def test_the_saved_conversation_is_known_once_a_turn_finishes(self):
        engine = FakeEngine()
        client, _host, _hang_up = self.connect(engine)
        _seen, full = self.collect(client, 1)
        self.assertEqual("", client.saved_session_id)

        engine.emit({"type": "hotfix_turn_result", "reply": "done"})

        self.assertTrue(full.wait(WAIT_S))
        self.assertEqual("s1", client.saved_session_id)

    def test_a_listener_waiting_on_a_call_does_not_block_its_reply(self):
        """The interface listener blocks on the UI thread, which may be mid-call."""
        client, _host, _hang_up = self.connect(FakeEngine())
        returned = threading.Event()
        released = []

        def slow_listener(_event):
            released.append(returned.wait(WAIT_S))

        client.add_listener(slow_listener)
        client.submit("hello")
        returned.set()

        client.set_mode("ask")
        self.assertEqual("ask", client.session.mode)

    def test_the_wrong_tree_is_refused(self):
        with self.assertRaisesRegex(ValueError, "Asked for hfx-v7a but hfx-v8d"):
            self.connect(FakeEngine(), expected_harness_id="hfx-v7a")

    def test_a_host_that_cannot_build_reports_why(self):
        def opener(_request):
            raise ValueError("No saved session to resume for /work.")

        with self.assertRaisesRegex(ValueError, "No saved session"):
            self.connect(None, opener=opener)

    def test_closing_aborts_the_turn_and_closes_the_engine(self):
        engine = FakeEngine()
        client, host, _hang_up = self.connect(engine)
        engine.running = True

        client.close()
        host.join(WAIT_S)

        self.assertFalse(host.is_alive())
        self.assertTrue(engine.aborted)
        self.assertTrue(engine.closed)

    def test_a_host_that_dies_mid_turn_ends_the_turn_with_an_error(self):
        client, _host, hang_up_host = self.connect(FakeEngine())
        results = []
        ended = threading.Event()

        def listen(event):
            if event["type"] == "hotfix_turn_result":
                results.append(event)
                ended.set()

        client.add_listener(listen)
        # The fake emits the start of a turn and never its end.
        client.submit("hello")

        hang_up_host()

        self.assertTrue(ended.wait(WAIT_S))
        self.assertEqual("The HFX-V8D harness stopped.", results[0]["error"])
        self.assertFalse(client.is_running())
        with self.assertRaisesRegex(RuntimeError, "HFX-V8D harness stopped"):
            client.set_mode("plan")


class OlderModeNameTests(unittest.TestCase):
    """An older tree takes a current mode under its older name."""

    def older_session(self):
        class OlderSession:
            def set_mode(self, mode):
                if mode not in ("auto", "agent", "plan", "ask"):
                    raise ValueError("Unknown mode %r" % mode)
                self.mode = mode
                return mode

        session = OlderSession()
        accept_current_mode_names(session)
        return session

    def test_current_names_map_to_the_same_intent_or_read_only(self):
        session = self.older_session()

        self.assertEqual("agent", session.set_mode("coder"))
        self.assertEqual("plan", session.set_mode("planner"))
        self.assertEqual("ask", session.set_mode("executor"))

    def test_a_name_nobody_knows_is_still_an_error(self):
        with self.assertRaisesRegex(ValueError, "turbo"):
            self.older_session().set_mode("turbo")


class OpenEngineTests(unittest.TestCase):
    def test_the_unlisted_installed_host_is_not_opened_as_a_harness(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        with mock.patch.dict(os.environ, {"HOTFIX_HOME": home.name}), \
                mock.patch.object(engine_client, "build_engine") as build, \
                mock.patch.object(engine_client, "spawn_host") as spawn:
            with self.assertRaisesRegex(ValueError, "neo-03a"):
                open_engine(HARNESS_ID, "/work", overrides={"bare": True}, resume="abc")

        build.assert_not_called()
        spawn.assert_not_called()

    def test_a_target_that_cannot_run_raises_its_reason(self):
        choice = {"build": None, "id": "hfx-v8d", "error": "hfx-v8d is not installed."}
        with mock.patch("hotfix_harness.generations.resolve_launch_build", return_value=choice):
            with self.assertRaisesRegex(ValueError, "not installed"):
                open_engine("hfx-v8d", "/work")

    def test_a_route_the_target_cannot_use_is_refused_before_the_host_starts(self):
        choice = {
            "build": {"id": "hfx-v8d", "pythonpath": "/forge/hotfix-v8d/src"},
            "id": "hfx-v8d",
            "error": "",
        }
        reason = "HFX-V8D has no endpoint for provider cerebras. Choose another model, then switch harness."
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        with mock.patch.dict(os.environ, {"HOTFIX_HOME": home.name}), \
                mock.patch("hotfix_harness.generations.resolve_launch_build", return_value=choice), \
                mock.patch("hotfix_harness.generations.prepare_generation_route", return_value=reason), \
                mock.patch.object(engine_client, "spawn_host") as spawn:
            with self.assertRaisesRegex(ValueError, "no endpoint"):
                open_engine("hfx-v8d", "/work")
        spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
