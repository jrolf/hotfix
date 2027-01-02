"""Shared fakes for Hotfix server tests. This module is not collected as tests."""

import json
import os
import time

from hotfix_server import bots
from hotfix_server import settings
from hotfix_server import store


TOKEN = "123456789:" + ("A" * 35)
BOT_ID = "123456789"


def make_home():
    """Return a temporary home path. The caller owns cleanup."""
    raise RuntimeError("use tempfile.TemporaryDirectory in the test")


def save_bot(home, paired=True):
    """Write a bot, its token, and optionally an owner."""
    store.write_json(os.path.join(home, "secrets.json"), {bots.token_slot(BOT_ID): TOKEN})
    bot = bots.normalize_bot({
        "id": BOT_ID,
        "username": "hotfix_bot",
        "name": "Hotfix",
        "folder": home,
    })
    if paired:
        bot["members"] = [{
            "user_id": 42,
            "name": "Ada",
            "role": "owner",
            "added_at": 1,
        }]
    bots.save_bot(bot, home)
    bots.save_cursor(BOT_ID, bots.load_cursor(BOT_ID, home), home)
    return bot


def make_state(home, send=None):
    """Return a core-like state dict for ``handle_update`` tests."""
    sent = []

    def record(bot_id, chat_id, text):
        sent.append({"bot_id": bot_id, "chat_id": chat_id, "text": text})

    state = {
        "home_dir": home,
        "settings": settings.load(home),
        "send": send or record,
        "sent": sent,
        "transport": None,
        "stop": False,
        "workers": {},
        "offline_told": set(),
        "stranger_told": {},
    }
    return state


def message_update(update_id, text, user_id=42, chat_id=99, chat_type="private", is_bot=False, date=None, extra=None):
    """Return one Telegram update dict."""
    message = {
        "message_id": update_id,
        "date": int(date if date is not None else time.time()),
        "chat": {"id": chat_id, "type": chat_type},
        "from": {"id": user_id, "first_name": "Ada", "is_bot": is_bot},
    }
    if text is not None:
        message["text"] = text
    if extra:
        message.update(extra)
    return {"update_id": update_id, "message": message}


class FakeTransport:
    """A Bot API stand-in that records calls and returns queued results."""

    def __init__(self, token=TOKEN):
        self.token = token
        self.calls = []
        self.results = {}
        self.errors = {}

    def __call__(self, method, params, timeout):
        self.calls.append({"method": method, "params": params, "timeout": timeout})
        if method in self.errors:
            status, payload = self.errors[method]
            return status, json.dumps(payload)
        result = self.results.get(method, True)
        return 200, json.dumps({"ok": True, "result": result})
