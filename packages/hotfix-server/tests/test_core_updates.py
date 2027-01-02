"""``handle_update`` with fake send functions, and a warm-cool mode sequence."""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from hotfix_server import bots
from hotfix_server import chats
from hotfix_server import core
from hotfix_server import updates
import server_fixtures


class CoreUpdateTests(unittest.TestCase):
    """Pairing, strangers, duplicates, stale messages, groups, and commands."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.bot = server_fixtures.save_bot(self.home, paired=True)
        self.state = server_fixtures.make_state(self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def _texts(self):
        return [item["text"] for item in self.state["sent"]]

    def test_stranger_is_refused_once(self):
        now = time.time()
        update = server_fixtures.message_update(1, "hello", user_id=7, date=now)
        core.handle_update(self.state, server_fixtures.BOT_ID, update, now)
        core.handle_update(self.state, server_fixtures.BOT_ID, server_fixtures.message_update(2, "again", user_id=7, date=now), now + 1)
        texts = self._texts()
        self.assertEqual(texts.count("This bot is private."), 1)

    def test_pairing_makes_an_owner(self):
        bot = server_fixtures.save_bot(self.home, paired=False)
        bots.start_pairing(bot, time.time(), ttl=600)
        bots.save_bot(bot, self.home)
        code = bot["pairing"]["code"]
        now = time.time()
        core.handle_update(
            self.state,
            server_fixtures.BOT_ID,
            server_fixtures.message_update(1, code, user_id=42, date=now),
            now,
        )
        loaded = bots.load_bot(server_fixtures.BOT_ID, self.home)
        self.assertEqual(bots.role_of(loaded, 42), "owner")
        self.assertIn("Paired. You can talk to Hotfix here.", self._texts())

    def test_duplicate_update_is_ignored(self):
        now = time.time()
        update = server_fixtures.message_update(5, "hello", date=now)
        core.handle_update(self.state, server_fixtures.BOT_ID, update, now)
        core.handle_update(self.state, server_fixtures.BOT_ID, update, now)
        chat = chats.load_chat(server_fixtures.BOT_ID, "99", self.home)
        self.assertEqual(chat["messages_in"], 1)

    def test_stale_message_is_not_run(self):
        now = time.time()
        update = server_fixtures.message_update(1, "hello", date=now - 700)
        core.handle_update(self.state, server_fixtures.BOT_ID, update, now)
        self.assertIn("Hotfix was offline when this arrived. Send it again if you still need it.", self._texts())
        queued = chats.queue(server_fixtures.BOT_ID, "99", self.home)
        self.assertEqual(queued, [])
        chat = chats.load_chat(server_fixtures.BOT_ID, "99", self.home)
        self.assertEqual(chat["missed"], 1)

    def test_group_message_is_ignored(self):
        now = time.time()
        update = server_fixtures.message_update(1, "hello", chat_type="group", date=now)
        core.handle_update(self.state, server_fixtures.BOT_ID, update, now)
        self.assertEqual(self._texts(), [])

    def test_commands_and_plain_text(self):
        now = time.time()
        core.handle_update(self.state, server_fixtures.BOT_ID, server_fixtures.message_update(1, "/help", date=now), now)
        core.handle_update(self.state, server_fixtures.BOT_ID, server_fixtures.message_update(2, "/status", date=now), now)
        core.handle_update(self.state, server_fixtures.BOT_ID, server_fixtures.message_update(3, "/stop", date=now), now)
        core.handle_update(self.state, server_fixtures.BOT_ID, server_fixtures.message_update(4, "/new", date=now), now)
        core.handle_update(self.state, server_fixtures.BOT_ID, server_fixtures.message_update(5, "hello", date=now), now)
        texts = self._texts()
        self.assertTrue(any(item.startswith("Commands:") for item in texts))
        self.assertIn("No turn has run yet.", texts)
        self.assertIn("Stopping the current turn.", texts)
        self.assertIn("Started a new session.", texts)
        queued = chats.queue(server_fixtures.BOT_ID, "99", self.home)
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["text"], "hello")

    def test_bot_stays_warm_while_a_turn_is_running(self):
        self.state["workers"] = {
            "123456789-99": {"bot_id": server_fixtures.BOT_ID, "busy": True},
        }
        self.assertTrue(updates._bot_turn_running(self.state, server_fixtures.BOT_ID))
        cursor = dict(bots.CURSOR_DEFAULTS)
        cursor["mode"] = "warm"
        cursor["last_user_ts"] = 100
        cursor, reason = bots.step_mode(cursor, 100 + 3601, 3600, turn_running=True)
        self.assertEqual(reason, "turn-running")
        self.assertEqual(cursor["mode"], "warm")

    def test_step_mode_warms_holds_during_a_turn_and_cools(self):
        cursor = dict(bots.CURSOR_DEFAULTS)
        cursor, reason = bots.step_mode(cursor, 100, 3600, got_user_message=True)
        self.assertEqual(reason, "warmed-by-message")
        cursor, reason = bots.step_mode(cursor, 200, 3600, turn_running=True)
        self.assertEqual(reason, "turn-running")
        self.assertEqual(cursor["mode"], "warm")
        cursor, reason = bots.step_mode(cursor, 100 + 3601, 3600)
        self.assertEqual(reason, "cooled-by-idle")
        self.assertEqual(cursor["mode"], "cold")
