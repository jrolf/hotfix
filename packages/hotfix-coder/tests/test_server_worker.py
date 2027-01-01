"""The headless worker with a fake engine. No model and no Telegram."""

import io
import json
import os
import tempfile
import unittest
from unittest import mock

from hotfix_coder.routines import runner
from hotfix_coder.server import worker
from hotfix_server import chats


class FakeEngine:
    """Answers one message at once, and can ask a question or a key."""

    def __init__(self, result=None, forever=False, ui=None):
        self.session = mock.Mock(config={"default_provider": "p", "default_model": "m"})
        self.harness = "neo-test"
        self.result = result or {"reply": "ok"}
        self.running = forever
        self.closed = False
        self.sent = []
        self.listeners = []
        self.ui = ui

    def add_listener(self, listener):
        self.listeners.append(listener)

    def remove_listener(self, listener):
        if listener in self.listeners:
            self.listeners.remove(listener)

    def submit(self, text):
        self.sent.append(text)
        if self.ui:
            for listener in list(self.listeners):
                listener(dict(self.ui))
        if self.running:
            return
        for listener in list(self.listeners):
            listener({"type": "hotfix_turn_result", "reply": self.result.get("reply") or "ok", "suspended": self.result.get("suspended")})

    def is_running(self):
        return self.running

    def abort(self):
        self.running = False
        for listener in list(self.listeners):
            listener({"type": "hotfix_turn_result", "reply": "", "error": "stopped"})

    def close(self):
        self.closed = True


class WorkerTests(unittest.TestCase):
    """One turn in, one result out, plus the Telegram header and key prompt."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.work = os.path.join(self.home, "work")
        os.makedirs(self.work, exist_ok=True)
        self.bot = {"id": "1", "username": "hotfix_bot", "folder": self.home, "harness": "", "model": {}, "mode": "", "member_mode": "ask"}
        self.chat = {"bot_id": "1", "chat_id": "9", "member": {"user_id": 42, "name": "Ada"}, "session_serial": 0}
        patcher = mock.patch.object(runner, "POLL_S", 0.01)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_turn_in_and_one_result_out(self):
        engine = FakeEngine({"reply": "hello back"})
        message = chats.turn_message("t1", "hi", 600, True)
        result = worker.run_turn(engine, message, self.work, 600, True, self.bot, self.chat)
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(result["reply"], "hello back")
        self.assertIn("[Hotfix server: Telegram]", engine.sent[0])

    def test_first_header_only_on_the_first_turn(self):
        engine = FakeEngine({"reply": "ok"})
        worker.run_turn(engine, chats.turn_message("t1", "one", 600, True), self.work, 600, True, self.bot, self.chat)
        worker.run_turn(engine, chats.turn_message("t2", "two", 600, False), self.work, 600, False, self.bot, self.chat)
        self.assertIn("[Hotfix server: Telegram]", engine.sent[0])
        self.assertEqual(engine.sent[1], "two")

    def test_stop_file_stops_the_turn(self):
        engine = FakeEngine({"reply": "late"}, forever=True)
        with open(os.path.join(self.work, "stop"), "w", encoding="utf-8"):
            pass
        # run_turn deletes a leftover stop file first, so write it after submit starts.
        def stop_soon():
            import time
            time.sleep(0.05)
            with open(os.path.join(self.work, "stop"), "w", encoding="utf-8"):
                pass

        import threading
        thread = threading.Thread(target=stop_soon)
        thread.start()
        result = worker.run_turn(engine, chats.turn_message("t1", "hi", 600, False), self.work, 600, False, self.bot, self.chat)
        thread.join()
        self.assertEqual(result["state"], "stopped")

    def test_question_becomes_a_numbered_reply(self):
        engine = FakeEngine(
            {"reply": "pick", "suspended": True},
            ui={"type": "extension_ui_request", "title": "Which one?", "options": ["A", "B"], "kind": "select"},
        )
        result = worker.run_turn(engine, chats.turn_message("t1", "hi", 600, False), self.work, 600, False, self.bot, self.chat)
        self.assertEqual(result["state"], "needs_you")
        self.assertIn("Which one?", result["reply"])
        self.assertIn("1. A", result["reply"])
        self.assertIn("2. B", result["reply"])

    def test_key_prompt_continues_without_the_key(self):
        engine = FakeEngine(
            {"reply": "need key", "suspended": True},
            ui={"type": "extension_ui_request", "title": "API key", "options": [], "kind": "secret_input"},
        )
        result = worker.run_turn(engine, chats.turn_message("t1", "hi", 600, False), self.work, 600, False, self.bot, self.chat)
        self.assertEqual(engine.sent.count(worker.CONTINUE_WITHOUT_KEY), 1)
        self.assertIn(worker.KEY_REPLY, result["reply"])

    def test_open_chat_engine_resumes_only_when_the_record_exists(self):
        opened = []

        def opener(harness, folder, **kwargs):
            opened.append(kwargs)
            return FakeEngine()

        with mock.patch("hotfix_harness.generations.effective_pin", return_value="neo-04b"):
            with mock.patch("hotfix_coder.skills.capabilities.client_session_settings", return_value={}):
                with mock.patch("hotfix_harness.conversation.store.session_record_path", return_value=os.path.join(self.home, "missing.json")):
                    with mock.patch.dict(os.environ, {"HOTFIX_HOME": self.home}):
                        worker.open_chat_engine(self.bot, self.chat, "owner", open_engine=opener)
        self.assertIn("session_id", opened[0])
        self.assertNotIn("resume", opened[0])

        record = os.path.join(self.home, "exists.json")
        with open(record, "w", encoding="utf-8") as handle:
            handle.write("{}")
        opened[:] = []
        with mock.patch("hotfix_harness.generations.effective_pin", return_value="neo-04b"):
            with mock.patch("hotfix_coder.skills.capabilities.client_session_settings", return_value={}):
                with mock.patch("hotfix_harness.conversation.store.session_record_path", return_value=record):
                    with mock.patch.dict(os.environ, {"HOTFIX_HOME": self.home}):
                        worker.open_chat_engine(self.bot, self.chat, "owner", open_engine=opener)
        self.assertEqual(opened[0].get("resume"), "tg-1-9-0")
