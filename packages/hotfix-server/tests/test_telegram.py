"""Telegram client with a fake transport. The token never appears in errors."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from hotfix_server import telegram
import server_fixtures


class TelegramTests(unittest.TestCase):
    """Each Bot API failure is classified, and the token stays out of the text."""

    def test_get_updates_returns_a_message(self):
        fake = server_fixtures.FakeTransport()
        update = server_fixtures.message_update(7, "hello")
        fake.results["getUpdates"] = [update]
        got = telegram.get_updates("https://api.telegram.org", server_fixtures.TOKEN, 0, 0, transport=fake)
        self.assertEqual(got[0]["update_id"], 7)
        self.assertEqual(fake.calls[0]["params"]["allowed_updates"], ["message"])

    def test_errors_are_classified_and_hide_the_token(self):
        token = server_fixtures.TOKEN

        def fail_401(method, params, timeout):
            return 401, json.dumps({"ok": False, "error_code": 401, "description": "unauthorized " + token})

        with self.assertRaises(telegram.TelegramError) as caught:
            telegram.get_me("https://api.telegram.org", token, transport=fail_401)
        self.assertEqual(telegram.classify(caught.exception), "unauthorized")
        self.assertNotIn(token, str(caught.exception))
        self.assertNotIn(token, caught.exception.description)

        def fail_409(method, params, timeout):
            return 409, json.dumps({"ok": False, "error_code": 409, "description": "conflict"})

        with self.assertRaises(telegram.TelegramError) as caught:
            telegram.get_updates("https://api.telegram.org", token, 0, 0, transport=fail_409)
        self.assertEqual(telegram.classify(caught.exception), "conflict")

        def fail_429(method, params, timeout):
            return 429, json.dumps({
                "ok": False,
                "error_code": 429,
                "description": "slow down",
                "parameters": {"retry_after": 7},
            })

        with self.assertRaises(telegram.TelegramError) as caught:
            telegram.send_message("https://api.telegram.org", token, 1, "hi", transport=fail_429)
        self.assertEqual(telegram.classify(caught.exception), "rate")
        self.assertEqual(caught.exception.retry_after, 7)

        def fail_net(method, params, timeout):
            raise TimeoutError("timed out talking to " + token)

        with self.assertRaises(telegram.TelegramError) as caught:
            telegram.get_me("https://api.telegram.org", token, transport=fail_net)
        self.assertEqual(caught.exception.code, 0)
        self.assertEqual(telegram.classify(caught.exception), "network")
        self.assertNotIn(token, str(caught.exception))

    def test_read_update_cases(self):
        self.assertIsNone(telegram.read_update({"update_id": 1}))
        text = telegram.read_update(server_fixtures.message_update(1, "hello"))
        self.assertEqual(text["kind"], "text")
        command = telegram.read_update(server_fixtures.message_update(2, "/help"))
        self.assertEqual(command["kind"], "command")
        other = telegram.read_update(server_fixtures.message_update(3, None))
        self.assertEqual(other["kind"], "other")
