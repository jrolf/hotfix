"""Bot tokens, registry files, mode step, and pairing."""

import tempfile
import unittest

from hotfix_server import bots


TOKEN = "123456789:" + ("A" * 35)


class BotTests(unittest.TestCase):
    """The mode step and pairing are plain data, with files in a temp home."""

    def test_bot_id_from_token_reads_the_digits(self):
        self.assertEqual(bots.bot_id_from_token(TOKEN), "123456789")
        with self.assertRaises(ValueError):
            bots.bot_id_from_token("not-a-token")
        with self.assertRaises(ValueError):
            bots.bot_id_from_token("123:short")

    def test_save_load_list_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = bots.save_bot({"id": "123456789", "username": "hotfix_bot", "folder": "/tmp/work"}, tmp)
            self.assertEqual(saved["token_slot"], "TELEGRAM_BOT_TOKEN_123456789")
            self.assertEqual(saved["member_mode"], "ask")
            loaded = bots.load_bot("123456789", tmp)
            self.assertEqual(loaded["username"], "hotfix_bot")
            self.assertEqual(len(bots.list_bots(tmp)), 1)
            cursor = bots.load_cursor("123456789", tmp)
            self.assertEqual(cursor["mode"], "cold")
            bots.save_cursor("123456789", {"offset": 9, "mode": "warm"}, tmp)
            self.assertEqual(bots.load_cursor("123456789", tmp)["offset"], 9)
            self.assertTrue(bots.remove_bot("123456789", tmp))
            self.assertIsNone(bots.load_bot("123456789", tmp))

    def test_step_mode_warms_holds_and_cools(self):
        cursor = dict(bots.CURSOR_DEFAULTS)
        nxt, reason = bots.step_mode(cursor, 100, 3600, enabled=False)
        self.assertEqual(reason, "not-watchable")
        cursor["health"] = "unauthorized"
        nxt, reason = bots.step_mode(cursor, 100, 3600)
        self.assertEqual(reason, "not-watchable")
        cursor["health"] = "ok"
        nxt, reason = bots.step_mode(cursor, 100, 3600, got_user_message=True)
        self.assertEqual(reason, "warmed-by-message")
        self.assertEqual(nxt["mode"], "warm")
        self.assertEqual(nxt["last_user_ts"], 100)
        held, reason = bots.step_mode(nxt, 200, 3600, turn_running=True)
        self.assertEqual(reason, "turn-running")
        self.assertEqual(held["mode"], "warm")
        cooled, reason = bots.step_mode(held, 100 + 3601, 3600)
        self.assertEqual(reason, "cooled-by-idle")
        self.assertEqual(cooled["mode"], "cold")
        same, reason = bots.step_mode(cooled, 5000, 3600)
        self.assertEqual(reason, "no-change")

    def test_pairing_makes_the_first_user_the_owner(self):
        bot = bots.normalize_bot({"id": "1"})
        bots.start_pairing(bot, 1000, ttl=600)
        code = bot["pairing"]["code"]
        self.assertEqual(len(code), 6)
        bot, role = bots.try_pair(bot, 42, "Ada", "000000", 1001)
        self.assertEqual(role, "")
        bot, role = bots.try_pair(bot, 42, "Ada", code, 1001)
        self.assertEqual(role, "owner")
        self.assertEqual(bots.role_of(bot, 42), "owner")
        bots.start_pairing(bot, 1002, ttl=600)
        bot, role = bots.try_pair(bot, 99, "Bea", bot["pairing"]["code"], 1003)
        self.assertEqual(role, "member")
        self.assertEqual(bots.role_of(bot, 99), "member")
        bots.start_pairing(bot, 1000, ttl=10)
        bot, role = bots.try_pair(bot, 7, "Cy", bot["pairing"]["code"], 1020)
        self.assertEqual(role, "")
