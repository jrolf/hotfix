"""The bot registry, pairing, roles, and the per-bot cold and warm step.

A bot id is the digits before the colon in a Telegram token. The token itself
is never stored here: ``bot.json`` names a slot in ``secrets.json``. The mode
step is a pure function over the cursor, the clock, and a few flags.
"""

import os
import re
import secrets

from hotfix_server import store


TOKEN_PATTERN = re.compile(r"^[0-9]+:[A-Za-z0-9_-]{30,}$")

CURSOR_DEFAULTS = {
    "offset": 0,
    "mode": "cold",
    "last_user_ts": 0,
    "health": "ok",
    "health_detail": "",
    "retry_ts": 0,
    "last_sweep_ts": 0,
    "last_poll_ts": 0,
}

HEALTH_VALUES = ("ok", "unauthorized", "conflict", "webhook", "network")


def bot_id_from_token(token):
    """Return the digits before the first colon in a Telegram bot token.

    Raises ``ValueError`` when the token does not look like
    ``<digits>:<30 or more of A-Z a-z 0-9 _ ->``.
    """
    text = "" if token is None else str(token).strip()
    if not TOKEN_PATTERN.match(text):
        raise ValueError("That does not look like a Telegram bot token.")
    bot_id, _sep, _rest = text.partition(":")
    return bot_id


def token_slot(bot_id):
    """Return the secrets slot name for this bot id."""
    return "TELEGRAM_BOT_TOKEN_" + str(bot_id)


def normalize_bot(raw):
    """Return a bot dict with exactly the stored keys, filling defaults."""
    source = raw if isinstance(raw, dict) else {}
    bot_id = str(source.get("id") or "")
    members = source.get("members")
    if not isinstance(members, list):
        members = []
    clean_members = []
    for item in members:
        if not isinstance(item, dict):
            continue
        clean_members.append({
            "user_id": item.get("user_id"),
            "name": item.get("name") or "",
            "role": item.get("role") or "",
            "added_at": item.get("added_at") or 0,
        })
    pairing = source.get("pairing")
    if not isinstance(pairing, dict):
        pairing = {}
    model = source.get("model")
    if not isinstance(model, dict):
        model = {}
    enabled = source.get("enabled")
    if enabled is None:
        enabled = True
    return {
        "id": bot_id,
        "username": source.get("username") or "",
        "name": source.get("name") or "",
        "token_slot": source.get("token_slot") or token_slot(bot_id),
        "enabled": bool(enabled),
        "folder": source.get("folder") or "",
        "harness": source.get("harness") or "",
        "model": {
            "provider": model.get("provider") or "",
            "model": model.get("model") or "",
        },
        "mode": source.get("mode") or "",
        "member_mode": source.get("member_mode") or "ask",
        "members": clean_members,
        "pairing": pairing if pairing else {},
    }


def _bot_dir(bot_id, home_dir=None):
    """Return the folder for one bot."""
    return os.path.join(store.server_home(home_dir), "bots", str(bot_id))


def _bot_path(bot_id, home_dir=None):
    """Return the path of ``bot.json``."""
    return os.path.join(_bot_dir(bot_id, home_dir), "bot.json")


def _cursor_path(bot_id, home_dir=None):
    """Return the path of ``cursor.json``."""
    return os.path.join(_bot_dir(bot_id, home_dir), "cursor.json")


def list_bots(home_dir=None):
    """Return every saved bot, sorted by id. A missing folder returns []."""
    root = os.path.join(store.server_home(home_dir), "bots")
    found = []
    try:
        names = os.listdir(root)
    except OSError:
        return []
    for name in names:
        bot = load_bot(name, home_dir)
        if bot is not None:
            found.append(bot)
    found.sort(key=lambda item: str(item.get("id") or ""))
    return found


def load_bot(bot_id, home_dir=None):
    """Return the normalized bot, or ``None`` when it is missing."""
    data = store.read_json(_bot_path(bot_id, home_dir), default=None)
    if not isinstance(data, dict):
        return None
    return normalize_bot(data)


def save_bot(bot, home_dir=None):
    """Write a normalized bot record and return it."""
    clean = normalize_bot(bot)
    if not clean["id"]:
        raise ValueError("A bot needs an id.")
    store.write_json(_bot_path(clean["id"], home_dir), clean)
    return clean


def remove_bot(bot_id, home_dir=None):
    """Delete one bot folder, including its chats. Missing is not an error."""
    folder = _bot_dir(bot_id, home_dir)
    if not os.path.isdir(folder):
        return False
    for dirpath, dirnames, filenames in os.walk(folder, topdown=False):
        for name in filenames:
            os.remove(os.path.join(dirpath, name))
        for name in dirnames:
            os.rmdir(os.path.join(dirpath, name))
    os.rmdir(folder)
    return True


def load_cursor(bot_id, home_dir=None):
    """Return the bot cursor, filled with defaults for any missing field."""
    data = store.read_json(_cursor_path(bot_id, home_dir), default={})
    cursor = dict(CURSOR_DEFAULTS)
    if isinstance(data, dict):
        for key in CURSOR_DEFAULTS:
            if key in data:
                cursor[key] = data[key]
    if cursor.get("health") not in HEALTH_VALUES:
        cursor["health"] = "ok"
    if cursor.get("mode") not in ("cold", "warm"):
        cursor["mode"] = "cold"
    return cursor


def save_cursor(bot_id, cursor, home_dir=None):
    """Write the cursor for one bot and return the stored dict."""
    clean = dict(CURSOR_DEFAULTS)
    if isinstance(cursor, dict):
        for key in CURSOR_DEFAULTS:
            if key in cursor:
                clean[key] = cursor[key]
    store.write_json(_cursor_path(bot_id, home_dir), clean)
    return clean


def step_mode(cursor, now_ts, warm_window, got_user_message=False, turn_running=False, enabled=True):
    """Return ``(new_cursor, reason)`` after one look at a bot's mode.

    The input cursor is not mutated. Rules run in this order: not watchable,
    warmed by a user message, kept warm by a running turn, cooled by idle,
    otherwise no change.
    """
    current = dict(CURSOR_DEFAULTS)
    if isinstance(cursor, dict):
        current.update(cursor)
    health = current.get("health") or "ok"
    if (not enabled) or health in ("unauthorized", "webhook"):
        return current, "not-watchable"
    if got_user_message:
        current["last_user_ts"] = now_ts
        current["mode"] = "warm"
        return current, "warmed-by-message"
    if current.get("mode") == "warm" and turn_running:
        return current, "turn-running"
    last_user = current.get("last_user_ts") or 0
    if current.get("mode") == "warm" and (now_ts - last_user) > warm_window:
        current["mode"] = "cold"
        return current, "cooled-by-idle"
    return current, "no-change"


def start_pairing(bot, now_ts, ttl=600):
    """Put a six digit pairing code on the bot, expiring after ``ttl`` seconds."""
    digits = []
    index = 0
    while index < 6:
        digits.append(str(secrets.randbelow(10)))
        index += 1
    bot["pairing"] = {
        "code": "".join(digits),
        "expires_ts": now_ts + ttl,
    }
    return bot


def _has_owner(bot):
    """Return True when any member already has the owner role."""
    for member in bot.get("members") or []:
        if member.get("role") == "owner":
            return True
    return False


def try_pair(bot, user_id, name, text, now_ts):
    """Try to pair ``user_id`` with the bot using ``text``.

    Returns ``(bot, role)``. On success the role is ``owner`` when the bot has
    no owner yet, otherwise ``member``, and the code is cleared. On failure the
    role is ``""``.
    """
    pairing = bot.get("pairing") or {}
    code = str(pairing.get("code") or "")
    expires = pairing.get("expires_ts") or 0
    offered = "" if text is None else str(text).strip()
    if not code or offered != code or now_ts > expires:
        return bot, ""
    role = "owner"
    if _has_owner(bot):
        role = "member"
    members = list(bot.get("members") or [])
    replaced = False
    updated = []
    for member in members:
        if str(member.get("user_id")) == str(user_id):
            updated.append({
                "user_id": user_id,
                "name": name or "",
                "role": role,
                "added_at": now_ts,
            })
            replaced = True
        else:
            updated.append(member)
    if not replaced:
        updated.append({
            "user_id": user_id,
            "name": name or "",
            "role": role,
            "added_at": now_ts,
        })
    bot["members"] = updated
    bot["pairing"] = {}
    return bot, role


def role_of(bot, user_id):
    """Return ``owner``, ``member``, or ``""`` for this Telegram user id."""
    for member in bot.get("members") or []:
        if str(member.get("user_id")) == str(user_id):
            role = member.get("role") or ""
            if role in ("owner", "member"):
                return role
            return ""
    return ""
