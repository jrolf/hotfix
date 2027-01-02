"""What the Server area shows, as plain data. No Textual.

The header icon reads files only: consent, ``runtime.json``, and the age of
``heartbeat``. Trouble also reads bot cursors and paused chats from disk.
"""

import os
import time

PAGES = ("overview", "bots", "chats", "chat", "keys", "hooks", "settings", "logs")


def icon_state(home_dir=None):
    """Return ``not-set-up``, ``off``, ``on``, or ``trouble`` from disk."""
    from hotfix_server import bots
    from hotfix_server import chats
    from hotfix_server import client
    from hotfix_server import settings
    from hotfix_server import store

    if not settings.consent(home_dir):
        return "not-set-up"
    if not client.is_running(home_dir):
        return "off"
    trouble = False
    for bot in bots.list_bots(home_dir):
        cursor = bots.load_cursor(bot["id"], home_dir)
        if cursor.get("health") in ("conflict", "unauthorized", "webhook"):
            trouble = True
        for chat in chats.list_chats(bot["id"], home_dir):
            if chat.get("paused"):
                trouble = True
    sample_path = os.path.join(store.server_home(home_dir), "runtime.json")
    runtime = store.read_json(sample_path, default={})
    values = settings.load(home_dir)
    # Budget trouble is known only while the server is on and has written a sample
    # into status. The icon stays cheap: a stale heartbeat is already "off".
    if runtime.get("state") == "on" and client.heartbeat_age(home_dir) is not None:
        if client.heartbeat_age(home_dir) >= 20:
            trouble = True
    if trouble:
        return "trouble"
    return "on"


def read_data(home_dir=None):
    """Return everything the Server area shows."""
    from hotfix_server import bots
    from hotfix_server import chats
    from hotfix_server import client
    from hotfix_server import settings
    from hotfix_server import store

    running = client.is_running(home_dir)
    status = {}
    if running:
        try:
            status = client.call("GET", "/v1/status", home_dir=home_dir)
        except (client.ServerDown, client.ServerError):
            status = {}
    bot_rows = []
    chat_rows = []
    for bot in bots.list_bots(home_dir):
        cursor = bots.load_cursor(bot["id"], home_dir)
        chats_for_bot = chats.list_chats(bot["id"], home_dir)
        last_ts = 0
        for chat in chats_for_bot:
            last_ts = max(last_ts, chat.get("last_message_ts") or 0)
            chat_rows.append(chat)
        bot_rows.append({
            "bot": bot,
            "mode": cursor.get("mode") or "cold",
            "health": cursor.get("health") or "ok",
            "chats": len(chats_for_bot),
            "last_ts": last_ts,
        })
    key_rows = []
    hook_rows = []
    if running:
        try:
            key_rows = (client.call("GET", "/v1/keys", home_dir=home_dir).get("keys") or [])
            hook_rows = (client.call("GET", "/v1/hooks", home_dir=home_dir).get("hooks") or [])
        except (client.ServerDown, client.ServerError):
            key_rows = []
            hook_rows = []
    spend = store.read_json(os.path.join(store.server_home(home_dir), "spend.json"), default={})
    day = time.strftime("%Y-%m-%d")
    today = 0
    if isinstance(spend, dict):
        today = spend.get(day) or 0
    log_path = os.path.join(store.server_home(home_dir), "logs", "core.log")
    log_text = ""
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
            log_text = handle.read()
    except OSError:
        log_text = ""
    events = store.read_lines(os.path.join(store.server_home(home_dir), "events.jsonl"), limit=50)
    return {
        "icon": icon_state(home_dir),
        "consent": settings.consent(home_dir),
        "running": running,
        "runtime": client.runtime(home_dir),
        "status": status,
        "settings": settings.load(home_dir),
        "bots": bot_rows,
        "chats": chat_rows,
        "keys": key_rows,
        "hooks": hook_rows,
        "spend_today": today,
        "log": log_text,
        "events": events,
        "consent_lines": list(settings.CONSENT_LINES),
    }


def overview_lines(data):
    """Return overview text lines."""
    status = data.get("status") or {}
    budget = status.get("budget") or {}
    runtime = data.get("runtime") or {}
    lines = []
    if not data.get("consent"):
        lines.append("Hotfix server: not set up")
        for line in data.get("consent_lines") or []:
            lines.append(line)
        return lines
    if data.get("running"):
        lines.append("Hotfix server: on")
    else:
        lines.append("Hotfix server: off")
    lines.append("uptime: %.0fs" % (status.get("uptime") or 0))
    lines.append("version: %s" % (status.get("version") or runtime.get("version") or ""))
    lines.append("memory: %.1f MB total, %.1f MB core" % (
        budget.get("total_mb") or 0,
        budget.get("core_mb") or 0,
    ))
    lines.append("running turns: %s" % (status.get("running_turns") or 0))
    lines.append("queue depth: %s" % (status.get("queue_depth") or 0))
    lines.append("spend today: %s" % (data.get("spend_today") or 0))
    return lines


def bot_line(row):
    """Return one bot list line."""
    bot = row.get("bot") or {}
    return "%s @%s  %s  %s  chats %s" % (
        bot.get("id"),
        bot.get("username") or "",
        row.get("mode") or "",
        row.get("health") or "",
        row.get("chats") or 0,
    )


def chat_line(chat):
    """Return one conversation list line."""
    member = chat.get("member") or {}
    return "%s %s  in %s  out %s  %s" % (
        chat.get("bot_id"),
        member.get("name") or chat.get("chat_id"),
        chat.get("messages_in") or 0,
        chat.get("messages_out") or 0,
        chat.get("last_turn_state") or "",
    )
