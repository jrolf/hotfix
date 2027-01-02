"""Telegram update handling, pairing, and the cold and warm watchers.

The core calls these functions. Disk is written before the cursor is saved, so
a crash redelivers an update and the chat log drops the duplicate by update id.
An open long poll can take up to its read timeout to recover after sleep.
"""

import os
import random
import threading
import time

from hotfix_server import bots
from hotfix_server import chats
from hotfix_server import store
from hotfix_server import telegram


HELP_TEXT = "Commands: /start, /help, /status, /stop, /new."
FIXED_REPLY = "Message received. Turns arrive in the next step."
PAIRED_REPLY = "Paired. You can talk to Hotfix here."
PRIVATE_REPLY = "This bot is private."
OFFLINE_REPLY = "Hotfix was offline when this arrived. Send it again if you still need it."
TEXT_ONLY_REPLY = "Only text messages are supported for now."
GROUP_NOTE = "ignored"


def _bot_turn_running(state, bot_id):
    """Return True when any worker for this bot is in a turn."""
    for worker in (state.get("workers") or {}).values():
        if not isinstance(worker, dict):
            continue
        if str(worker.get("bot_id") or "") != str(bot_id):
            continue
        if worker.get("busy"):
            return True
    return False


def bot_token(bot, home_dir):
    """Return the bot token from secrets, or ``""``."""
    slot = bot.get("token_slot") or bots.token_slot(bot.get("id"))
    return store.read_secret(slot, home_dir)


def api_base(state):
    """Return the Telegram API base URL from settings."""
    values = state.get("settings") or {}
    return values.get("telegram_api") or "https://api.telegram.org"


def send_chat(state, bot_id, chat_id, text):
    """Send one text reply. Tests put a fake ``send`` on ``state``."""
    sender = state.get("send")
    if sender is not None:
        sender(bot_id, chat_id, text)
    else:
        bot = bots.load_bot(bot_id, state["home_dir"])
        if bot is None:
            return
        token = bot_token(bot, state["home_dir"])
        if not token:
            return
        telegram.send_message(
            api_base(state),
            token,
            chat_id,
            text,
            transport=state.get("transport"),
        )
    chat = chats.load_chat(bot_id, chat_id, state["home_dir"])
    if chat is None:
        return
    chat["messages_out"] = (chat.get("messages_out") or 0) + 1
    chats.save_chat(chat, state["home_dir"])
    chats.append_message(
        bot_id,
        chat_id,
        {
            "update_id": 0,
            "direction": "out",
            "sender": "hotfix",
            "user_id": 0,
            "text": text,
            "ts": time.time(),
            "hop": 0,
        },
        state["home_dir"],
    )


def _ensure_chat(state, bot_id, parsed):
    """Return the chat record, creating it on the first message."""
    home_dir = state["home_dir"]
    chat = chats.load_chat(bot_id, parsed["chat_id"], home_dir)
    if chat is not None:
        return chat
    chat = chats.normalize_chat({
        "bot_id": str(bot_id),
        "chat_id": str(parsed["chat_id"]),
        "kind": parsed.get("chat_type") or "private",
        "title": parsed.get("user_name") or "",
        "member": {"user_id": parsed.get("user_id"), "name": parsed.get("user_name") or ""},
        "created_at": parsed.get("date") or time.time(),
    })
    return chats.save_chat(chat, home_dir)


def _record_in(state, bot_id, chat, parsed, now_ts):
    """Write the inbound message and bump the counters."""
    home_dir = state["home_dir"]
    chats.append_message(
        bot_id,
        chat["chat_id"],
        {
            "update_id": parsed["update_id"],
            "direction": "in",
            "sender": "bot" if parsed.get("is_bot") else "person",
            "user_id": parsed.get("user_id"),
            "text": parsed.get("text") or "",
            "ts": parsed.get("date") or now_ts,
            "hop": 0,
        },
        home_dir,
    )
    chat["messages_in"] = (chat.get("messages_in") or 0) + 1
    chat["last_message_ts"] = parsed.get("date") or now_ts
    chat["last_update_id"] = parsed["update_id"]
    chats.save_chat(chat, home_dir)
    return chat


def _save_cursor_offset(state, bot_id, offset):
    """Persist the cursor after the message has been written."""
    home_dir = state["home_dir"]
    cursor = bots.load_cursor(bot_id, home_dir)
    if offset > (cursor.get("offset") or 0):
        cursor["offset"] = offset
    bots.save_cursor(bot_id, cursor, home_dir)
    return cursor


def _command_name(text):
    """Return the slash command without the bot username suffix."""
    body = (text or "").strip().split()[0] if text else ""
    if "@" in body:
        body = body.split("@", 1)[0]
    return body.lower()


def handle_command(state, bot, chat, parsed, now_ts):
    """Answer one slash command. Slice 5 replaces stop, new, and status."""
    name = _command_name(parsed.get("text"))
    bot_id = bot["id"]
    chat_id = chat["chat_id"]
    if name == "/help" or name == "/start":
        send_chat(state, bot_id, chat_id, HELP_TEXT)
        return
    if name == "/status":
        rows = chats.recent_turns(bot_id, chat_id, 0, state["home_dir"])
        if not rows:
            send_chat(state, bot_id, chat_id, "No turn has run yet.")
            return
        last = rows[-1]
        send_chat(
            state,
            bot_id,
            chat_id,
            "model %s, harness %s, state %s"
            % (last.get("model") or "", last.get("harness") or "", last.get("state") or ""),
        )
        return
    if name == "/stop":
        from hotfix_server import turns

        turns.chat_stop(state, bot_id, chat_id)
        send_chat(state, bot_id, chat_id, "Stopping the current turn.")
        return
    if name == "/new":
        from hotfix_server import turns

        turns.chat_new(state, bot_id, chat_id)
        send_chat(state, bot_id, chat_id, "Started a new session.")
        return
    send_chat(state, bot_id, chat_id, HELP_TEXT)


def handle_update(state, bot_id, update, now_ts):
    """Handle one Telegram update for ``bot_id``.

    Order: advance the offset, drop duplicates, ignore bots and groups, pair
    or refuse strangers, drop stale messages, record, warm, then answer.
    """
    home_dir = state["home_dir"]
    parsed = telegram.read_update(update)
    if parsed is None:
        return
    offset = (parsed.get("update_id") or 0) + 1
    bot = bots.load_bot(bot_id, home_dir)
    if bot is None:
        _save_cursor_offset(state, bot_id, offset)
        return
    chat = _ensure_chat(state, bot_id, parsed)
    if (parsed.get("update_id") or 0) <= (chat.get("last_update_id") or 0):
        _save_cursor_offset(state, bot_id, offset)
        return

    if parsed.get("is_bot") or parsed.get("chat_type") != "private":
        _record_in(state, bot_id, chat, parsed, now_ts)
        _save_cursor_offset(state, bot_id, offset)
        return

    role = bots.role_of(bot, parsed.get("user_id"))
    if not role:
        bot, paired = bots.try_pair(
            bot,
            parsed.get("user_id"),
            parsed.get("user_name") or "",
            parsed.get("text") or "",
            now_ts,
        )
        if paired:
            bots.save_bot(bot, home_dir)
            _record_in(state, bot_id, chat, parsed, now_ts)
            send_chat(state, bot_id, chat["chat_id"], PAIRED_REPLY)
            _save_cursor_offset(state, bot_id, offset)
            return
        told = state.setdefault("stranger_told", {})
        key = "%s:%s" % (bot_id, parsed.get("user_id"))
        last = told.get(key) or 0
        _record_in(state, bot_id, chat, parsed, now_ts)
        if now_ts - last >= 60:
            send_chat(state, bot_id, chat["chat_id"], PRIVATE_REPLY)
            told[key] = now_ts
        _save_cursor_offset(state, bot_id, offset)
        return

    stale_limit = (state.get("settings") or {}).get("stale_message_seconds") or 600
    age = now_ts - (parsed.get("date") or now_ts)
    if age > stale_limit:
        chat = _record_in(state, bot_id, chat, parsed, now_ts)
        chat["missed"] = (chat.get("missed") or 0) + 1
        chats.save_chat(chat, home_dir)
        told = state.setdefault("offline_told", set())
        chat_key = "%s:%s" % (bot_id, chat["chat_id"])
        if chat_key not in told:
            send_chat(state, bot_id, chat["chat_id"], OFFLINE_REPLY)
            told.add(chat_key)
        _save_cursor_offset(state, bot_id, offset)
        return

    chat = _record_in(state, bot_id, chat, parsed, now_ts)
    cursor = bots.load_cursor(bot_id, home_dir)
    warm_window = (state.get("settings") or {}).get("warm_window_seconds") or 3600
    cursor, _reason = bots.step_mode(
        cursor,
        now_ts,
        warm_window,
        got_user_message=True,
        enabled=bot.get("enabled", True),
    )
    cursor["offset"] = max(cursor.get("offset") or 0, offset)
    bots.save_cursor(bot_id, cursor, home_dir)

    if parsed.get("kind") == "other":
        send_chat(state, bot_id, chat["chat_id"], TEXT_ONLY_REPLY)
        return
    if parsed.get("kind") == "command":
        handle_command(state, bot, chat, parsed, now_ts)
        return
    from hotfix_server import turns

    turns.enqueue_text(
        state,
        bot_id,
        chat["chat_id"],
        {
            "text": parsed.get("text") or "",
            "ts": now_ts,
            "update_id": parsed.get("update_id") or 0,
            "user_id": parsed.get("user_id"),
        },
    )


def _set_health(state, bot_id, health, detail=""):
    """Write health, logging only when the value changes."""
    home_dir = state["home_dir"]
    cursor = bots.load_cursor(bot_id, home_dir)
    previous = cursor.get("health") or "ok"
    cursor["health"] = health
    cursor["health_detail"] = detail
    bots.save_cursor(bot_id, cursor, home_dir)
    if previous != health:
        store.log_event("bot-health", {"bot_id": bot_id, "health": health, "detail": detail}, home_dir)


def _apply_error(state, bot_id, error):
    """Map a Telegram error onto cursor health and retry time."""
    kind = telegram.classify(error)
    home_dir = state["home_dir"]
    cursor = bots.load_cursor(bot_id, home_dir)
    now = time.time()
    if kind == "unauthorized":
        _set_health(state, bot_id, "unauthorized", str(error))
        return
    if kind == "conflict":
        cursor["retry_ts"] = now + 60
        bots.save_cursor(bot_id, cursor, home_dir)
        _set_health(state, bot_id, "conflict", "another program is polling this token")
        return
    if kind == "rate":
        wait = 1
        if isinstance(error, telegram.TelegramError):
            wait = error.retry_after or 1
        cursor["retry_ts"] = now + wait
        bots.save_cursor(bot_id, cursor, home_dir)
        _set_health(state, bot_id, "network", "rate limited")
        return
    backoff = state.setdefault("network_backoff", {})
    current = backoff.get(bot_id) or 2
    jitter = random.random()
    cursor["retry_ts"] = now + current + jitter
    bots.save_cursor(bot_id, cursor, home_dir)
    nxt = current * 2
    if nxt > 60:
        nxt = 60
    backoff[bot_id] = nxt
    _set_health(state, bot_id, "network", str(error))


def poll_bot(state, bot_id, poll_seconds):
    """Call ``getUpdates`` once and handle each message. Return True on success."""
    home_dir = state["home_dir"]
    bot = bots.load_bot(bot_id, home_dir)
    if bot is None or not bot.get("enabled"):
        return False
    token = bot_token(bot, home_dir)
    if not token:
        _set_health(state, bot_id, "unauthorized", "token missing")
        return False
    cursor = bots.load_cursor(bot_id, home_dir)
    try:
        updates = telegram.get_updates(
            api_base(state),
            token,
            cursor.get("offset") or 0,
            poll_seconds,
            transport=state.get("transport"),
        )
    except telegram.TelegramError as exc:
        _apply_error(state, bot_id, exc)
        return False
    now_ts = time.time()
    for update in updates:
        handle_update(state, bot_id, update, now_ts)
    cursor = bots.load_cursor(bot_id, home_dir)
    cursor["health"] = "ok"
    cursor["health_detail"] = ""
    if poll_seconds:
        cursor["last_poll_ts"] = now_ts
    else:
        cursor["last_sweep_ts"] = now_ts
    bots.save_cursor(bot_id, cursor, home_dir)
    state.setdefault("network_backoff", {})[bot_id] = 2
    warm_window = (state.get("settings") or {}).get("warm_window_seconds") or 3600
    turn_running = _bot_turn_running(state, bot_id)
    cursor, _reason = bots.step_mode(
        cursor,
        now_ts,
        warm_window,
        turn_running=turn_running,
        enabled=bot.get("enabled", True),
    )
    bots.save_cursor(bot_id, cursor, home_dir)
    return True


def check_webhooks(state):
    """Mark a bot ``webhook`` when Telegram reports a non-empty webhook URL."""
    home_dir = state["home_dir"]
    for bot in bots.list_bots(home_dir):
        token = bot_token(bot, home_dir)
        if not token:
            continue
        try:
            info = telegram.get_webhook_info(
                api_base(state),
                token,
                transport=state.get("transport"),
            )
        except telegram.TelegramError:
            continue
        url = ""
        if isinstance(info, dict):
            url = info.get("url") or ""
        if url:
            _set_health(
                state,
                bot["id"],
                "webhook",
                "This bot has a webhook set. Remove it in Telegram before the server can poll.",
            )


def sweeper_loop(state):
    """Wake each second and poll every cold bot that is due."""
    while not state.get("stop"):
        home_dir = state["home_dir"]
        values = state.get("settings") or {}
        cold_check = values.get("cold_check_seconds") or 10
        now = time.time()
        for bot in bots.list_bots(home_dir):
            if not bot.get("enabled"):
                continue
            cursor = bots.load_cursor(bot["id"], home_dir)
            if cursor.get("health") in ("unauthorized", "webhook"):
                continue
            if cursor.get("mode") != "cold":
                continue
            if (cursor.get("retry_ts") or 0) > now:
                continue
            last = cursor.get("last_sweep_ts") or 0
            if now - last < cold_check:
                continue
            poll_bot(state, bot["id"], 0)
            cursor = bots.load_cursor(bot["id"], home_dir)
            if cursor.get("mode") == "warm":
                start_warm_thread(state, bot["id"])
        time.sleep(1)


def warm_loop(state, bot_id):
    """Long-poll one warm bot until it cools or the core stops."""
    while not state.get("stop"):
        home_dir = state["home_dir"]
        bot = bots.load_bot(bot_id, home_dir)
        if bot is None or not bot.get("enabled"):
            break
        cursor = bots.load_cursor(bot_id, home_dir)
        if cursor.get("health") in ("unauthorized", "webhook"):
            break
        if cursor.get("mode") != "warm":
            break
        now = time.time()
        if (cursor.get("retry_ts") or 0) > now:
            time.sleep(0.5)
            continue
        poll_seconds = (state.get("settings") or {}).get("long_poll_seconds") or 25
        poll_bot(state, bot_id, poll_seconds)
        cursor = bots.load_cursor(bot_id, home_dir)
        warm_window = (state.get("settings") or {}).get("warm_window_seconds") or 3600
        cursor, reason = bots.step_mode(
            cursor,
            time.time(),
            warm_window,
            turn_running=_bot_turn_running(state, bot_id),
            enabled=bot.get("enabled", True),
        )
        bots.save_cursor(bot_id, cursor, home_dir)
        if cursor.get("mode") != "warm":
            break
    running = state.setdefault("warm_threads", {})
    running.pop(bot_id, None)


def start_warm_thread(state, bot_id):
    """Start a warm poller for ``bot_id`` if one is not already running."""
    running = state.setdefault("warm_threads", {})
    thread = running.get(bot_id)
    if thread is not None and thread.is_alive():
        return
    thread = threading.Thread(
        target=warm_loop,
        args=(state, bot_id),
        name="hotfix-warm-%s" % bot_id,
    )
    thread.daemon = True
    running[bot_id] = thread
    thread.start()


def wake_loop(state):
    """Detect sleep by comparing wall time with monotonic time.

    A gap over 30 seconds runs ``step_mode`` on every bot. An open long poll
    can take up to its read timeout to recover after wake.
    """
    last_wall = time.time()
    last_mono = time.monotonic()
    while not state.get("stop"):
        time.sleep(1)
        wall = time.time()
        mono = time.monotonic()
        wall_delta = wall - last_wall
        mono_delta = mono - last_mono
        last_wall = wall
        last_mono = mono
        if wall_delta - mono_delta > 30:
            home_dir = state["home_dir"]
            warm_window = (state.get("settings") or {}).get("warm_window_seconds") or 3600
            for bot in bots.list_bots(home_dir):
                cursor = bots.load_cursor(bot["id"], home_dir)
                cursor, _reason = bots.step_mode(
                    cursor,
                    wall,
                    warm_window,
                    turn_running=_bot_turn_running(state, bot["id"]),
                    enabled=bot.get("enabled", True),
                )
                bots.save_cursor(bot["id"], cursor, home_dir)


def start_watchers(state):
    """Check webhooks, start the sweeper, and start warm threads for warm bots."""
    check_webhooks(state)
    sweep = threading.Thread(target=sweeper_loop, args=(state,), name="hotfix-sweeper")
    sweep.daemon = True
    sweep.start()
    wake = threading.Thread(target=wake_loop, args=(state,), name="hotfix-wake")
    wake.daemon = True
    wake.start()
    home_dir = state["home_dir"]
    for bot in bots.list_bots(home_dir):
        cursor = bots.load_cursor(bot["id"], home_dir)
        if bot.get("enabled") and cursor.get("mode") == "warm":
            start_warm_thread(state, bot["id"])


def bot_add(state, token_slot, folder):
    """Register a bot from a secrets slot. Raises ``ValueError`` on refusal."""
    home_dir = state["home_dir"]
    token = store.read_secret(token_slot, home_dir)
    if not token:
        raise ValueError("No token is saved in %s." % token_slot)
    try:
        me = telegram.get_me(api_base(state), token, transport=state.get("transport"))
    except telegram.TelegramError as exc:
        raise ValueError("Telegram refused the token: %s" % exc.description)
    if not isinstance(me, dict):
        raise ValueError("Telegram refused the token.")
    bot_id = str(me.get("id") or "")
    if not bot_id:
        raise ValueError("Telegram did not return a bot id.")
    bot = bots.normalize_bot({
        "id": bot_id,
        "username": me.get("username") or "",
        "name": me.get("first_name") or "",
        "token_slot": token_slot,
        "folder": folder or "",
        "enabled": True,
    })
    bots.save_bot(bot, home_dir)
    bots.save_cursor(bot_id, bots.load_cursor(bot_id, home_dir), home_dir)
    check_webhooks(state)
    return bot


def bot_remove(state, bot_id):
    """Remove one bot and its files."""
    bots.remove_bot(bot_id, state["home_dir"])
    return {"ok": True}


def bot_pause(state, bot_id):
    """Stop watching a bot."""
    bot = bots.load_bot(bot_id, state["home_dir"])
    if bot is None:
        raise ValueError("Unknown bot.")
    bot["enabled"] = False
    bots.save_bot(bot, state["home_dir"])
    return bot


def bot_resume(state, bot_id):
    """Watch a bot again."""
    bot = bots.load_bot(bot_id, state["home_dir"])
    if bot is None:
        raise ValueError("Unknown bot.")
    bot["enabled"] = True
    bots.save_bot(bot, state["home_dir"])
    return bot


def bot_pair(state, bot_id):
    """Start pairing and return the code and its lifetime."""
    bot = bots.load_bot(bot_id, state["home_dir"])
    if bot is None:
        raise ValueError("Unknown bot.")
    now_ts = time.time()
    bots.start_pairing(bot, now_ts, ttl=600)
    bots.save_bot(bot, state["home_dir"])
    pairing = bot.get("pairing") or {}
    return {"code": pairing.get("code"), "expires_ts": pairing.get("expires_ts"), "ttl": 600}
