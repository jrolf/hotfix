"""Dispatch, results, pause, spend, queue caps, and interrupted workers."""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from hotfix_server import chats
from hotfix_server import settings
from hotfix_server import store
from hotfix_server import turns
import server_fixtures


class CoreTurnTests(unittest.TestCase):
    """A fake worker stands in for the harness process."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        server_fixtures.save_bot(self.home, paired=True)
        chats.save_chat({
            "bot_id": server_fixtures.BOT_ID,
            "chat_id": "99",
            "member": {"user_id": 42, "name": "Ada"},
        }, self.home)
        self.state = server_fixtures.make_state(self.home)
        self.state["workers"] = {}
        self.started = []

        def start_worker(state, bot_id, chat_id):
            sent = []
            worker = {
                "pid": 0,
                "busy": False,
                "last_used": time.time(),
                "bot_id": str(bot_id),
                "chat_id": str(chat_id),
                "first": True,
                "started": 0,
                "turn_id": "",
                "send": sent.append,
                "sent": sent,
                "proc": None,
            }
            self.started.append(worker)
            return worker

        self.state["start_worker"] = start_worker
        self.state["typing"] = lambda bot_id, chat_id: None

    def tearDown(self):
        self.tmp.cleanup()

    def _queue(self, text):
        chats.enqueue(
            server_fixtures.BOT_ID,
            "99",
            {"text": text, "ts": time.time(), "update_id": 1, "user_id": 42},
            5,
            self.home,
        )

    def test_queued_message_starts_a_worker(self):
        self._queue("hello")
        turns.dispatch_once(self.state, time.time())
        self.assertEqual(len(self.started), 1)
        self.assertTrue(self.started[0]["busy"])
        self.assertEqual(self.started[0]["sent"][0]["kind"], "turn")
        self.assertEqual(self.started[0]["sent"][0]["text"], "hello")

    def test_second_message_waits_while_the_first_runs(self):
        self._queue("one")
        self._queue("two")
        turns.dispatch_once(self.state, time.time())
        self.assertEqual(len(self.started[0]["sent"]), 1)
        self.assertEqual(len(chats.queue(server_fixtures.BOT_ID, "99", self.home)), 1)

    def test_result_is_split_and_sent(self):
        self._queue("hello")
        turns.dispatch_once(self.state, time.time())
        key = turns.worker_key(server_fixtures.BOT_ID, "99")
        turns.handle_result(
            self.state,
            key,
            chats.result_message("t1", "succeeded", "done", "", 0.1, [], "m", "h"),
            time.time(),
        )
        texts = [item["text"] for item in self.state["sent"]]
        self.assertIn("done", texts)
        chat = chats.load_chat(server_fixtures.BOT_ID, "99", self.home)
        self.assertEqual(chat["last_turn_state"], "succeeded")

    def test_three_failures_pause_the_chat(self):
        key = turns.worker_key(server_fixtures.BOT_ID, "99")
        self.state["workers"][key] = {
            "bot_id": server_fixtures.BOT_ID,
            "chat_id": "99",
            "busy": True,
            "started": time.time(),
            "first": False,
        }
        for index in range(3):
            self.state["workers"][key]["busy"] = True
            turns.handle_result(
                self.state,
                key,
                chats.result_message("t%s" % index, "failed", "", "boom", None, [], "", ""),
                time.time(),
            )
        chat = chats.load_chat(server_fixtures.BOT_ID, "99", self.home)
        self.assertTrue(chat["paused"])
        texts = [item["text"] for item in self.state["sent"]]
        self.assertTrue(any("paused" in item for item in texts))

    def test_spend_limit_refuses(self):
        day = time.strftime("%Y-%m-%d")
        store.write_json(os.path.join(store.server_home(self.home), "spend.json"), {day: 5.0})
        self._queue("hello")
        turns.dispatch_once(self.state, time.time())
        self.assertEqual(self.started, [])
        texts = [item["text"] for item in self.state["sent"]]
        self.assertTrue(any("spend limit" in item for item in texts))

    def test_full_queue_refuses(self):
        for index in range(5):
            ok = turns.enqueue_text(
                self.state,
                server_fixtures.BOT_ID,
                "99",
                {"text": "m%s" % index, "ts": time.time()},
            )
            self.assertTrue(ok)
        ok = turns.enqueue_text(
            self.state,
            server_fixtures.BOT_ID,
            "99",
            {"text": "overflow", "ts": time.time()},
        )
        self.assertFalse(ok)
        texts = [item["text"] for item in self.state["sent"]]
        self.assertIn(turns.QUEUE_FULL, texts)

    def test_worker_death_records_interrupted(self):
        key = turns.worker_key(server_fixtures.BOT_ID, "99")
        self.state["workers"][key] = {
            "bot_id": server_fixtures.BOT_ID,
            "chat_id": "99",
            "busy": True,
            "started": time.time(),
        }
        turns._worker_exited(self.state, key)
        chat = chats.load_chat(server_fixtures.BOT_ID, "99", self.home)
        self.assertEqual(chat["last_turn_state"], "interrupted")
        texts = [item["text"] for item in self.state["sent"]]
        self.assertIn(turns.INTERRUPTED_NOTICE, texts)

    def test_lease_holds_the_chat_and_release_returns_it(self):
        turns.chat_lease(self.state, server_fixtures.BOT_ID, "99", "coder:win")
        holder = chats.lease_holder(server_fixtures.BOT_ID, "99", time.time(), self.home)
        self.assertEqual(holder, "coder:win")
        turns.chat_release(self.state, server_fixtures.BOT_ID, "99")
        holder = chats.lease_holder(server_fixtures.BOT_ID, "99", time.time(), self.home)
        self.assertEqual(holder, "server")
