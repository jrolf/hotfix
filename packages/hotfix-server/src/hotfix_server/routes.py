"""Control API routes as functions from a request dict to a response dict.

Reads come from the files on disk. Actions that change the running process go
through ``do(name, **args)``. Tests pass a fake ``do``.
"""

import os
import time

from hotfix_server import bots
from hotfix_server import chats
from hotfix_server import hooks
from hotfix_server import keys
from hotfix_server import settings
from hotfix_server import store
import hotfix_server


def _ok(body):
    """Return a 200 response."""
    return {"status": 200, "body": body}


def _error(status, message):
    """Return an error response with one sentence."""
    return {"status": status, "body": {"error": message}}


def _query_value(query, name, default=""):
    """Return the first value of a query key, or ``default``."""
    values = (query or {}).get(name)
    if not values:
        return default
    return values[0]


def _bot_status_rows(home_dir):
    """Return each bot with its mode and health, for the status page."""
    rows = []
    for bot in bots.list_bots(home_dir):
        cursor = bots.load_cursor(bot["id"], home_dir)
        rows.append({
            "id": bot["id"],
            "username": bot.get("username") or "",
            "enabled": bot.get("enabled"),
            "mode": cursor.get("mode") or "cold",
            "health": cursor.get("health") or "ok",
        })
    return rows


def _queue_depth(home_dir):
    """Return the number of waiting messages across every chat."""
    return chats.queue_depth(home_dir)


def _events_path(home_dir):
    """Return the path of ``events.jsonl``."""
    return os.path.join(store.server_home(home_dir), "events.jsonl")


def _read_events(home_dir, after):
    """Return events after index ``after``, and the new cursor."""
    rows = store.read_lines(_events_path(home_dir))
    if after < 0:
        after = 0
    fresh = rows[after:]
    return fresh, after + len(fresh)


def wait_for_events(home_dir, after, timeout):
    """Return new events, waiting up to ``timeout`` seconds for the log to grow.

    ``timeout`` 0 returns at once. The wait stays under the listener socket
    timeout so a long poll cannot stall the HTTP thread past that bound.
    """
    timeout = float(timeout)
    if timeout < 0:
        timeout = 0
    if timeout > 8:
        timeout = 8
    deadline = time.time() + timeout
    while True:
        events, cursor = _read_events(home_dir, after)
        if events or time.time() >= deadline:
            return {"events": events, "cursor": cursor}
        time.sleep(0.1)


def handle(request, home_dir, do):
    """Return ``{"status", "body"}`` for one control request."""
    method = (request.get("method") or "GET").upper()
    path = request.get("path") or ""
    query = request.get("query") or {}
    body = request.get("body") or {}

    try:
        if method == "GET" and path == "/v1/health":
            return _ok({"ok": True})

        if method == "GET" and path == "/v1/status":
            runtime = store.read_json(
                os.path.join(store.server_home(home_dir), "runtime.json"),
                default={},
            )
            started = runtime.get("started_at") or 0
            uptime = 0
            if started:
                uptime = max(0, time.time() - float(started))
            sample = do("sample") or {}
            return _ok({
                "runtime": runtime,
                "version": hotfix_server.__version__,
                "uptime": uptime,
                "budget": sample,
                "bots": _bot_status_rows(home_dir),
                "running_turns": sample.get("running_turns") or 0,
                "queue_depth": sample.get("queue_depth")
                if sample.get("queue_depth") is not None
                else _queue_depth(home_dir),
            })

        if method == "POST" and path == "/v1/shutdown":
            return _ok(do("shutdown") or {"ok": True})

        if method == "POST" and path == "/v1/restart":
            return _ok(do("restart") or {"ok": True})

        if method == "GET" and path == "/v1/config":
            return _ok(settings.load(home_dir))

        if method == "PUT" and path == "/v1/config":
            found = settings.problems(_merged_config(home_dir, body))
            if found:
                return {"status": 400, "body": {"error": " ".join(found), "problems": found}}
            saved = do("config_put", updates=body)
            return _ok(saved if saved is not None else settings.load(home_dir))

        if method == "GET" and path == "/v1/keys":
            rows = []
            for row in keys.load_keys(home_dir):
                rows.append(keys.public_row(row))
            return _ok({"keys": rows})

        if method == "POST" and path == "/v1/keys":
            minted = keys.mint_record(
                label=body.get("label") or "",
                routes=body.get("routes"),
                home_dir=home_dir,
            )
            return _ok(minted)

        if method == "DELETE" and path.startswith("/v1/keys/"):
            key_id = path[len("/v1/keys/"):]
            row = keys.revoke(key_id, home_dir)
            if row is None:
                return _error(404, "not found")
            return _ok(row)

        if method == "GET" and path == "/v1/hooks":
            return _ok({"hooks": hooks.load_hooks(home_dir)})

        if method == "POST" and path == "/v1/hooks":
            record = hooks.add_hook(
                body.get("id") or "",
                action=body.get("action") or "inbox",
                routine_id=body.get("routine_id") or "",
                bot_id=body.get("bot_id") or "",
                chat_id=body.get("chat_id") or "",
                home_dir=home_dir,
            )
            return _ok(record)

        if method == "DELETE" and path.startswith("/v1/hooks/"):
            hook_id = path[len("/v1/hooks/"):]
            if not hooks.remove_hook(hook_id, home_dir):
                return _error(404, "not found")
            return _ok({"ok": True})

        if method == "GET" and path == "/v1/events":
            after_text = _query_value(query, "after", "0")
            timeout_text = _query_value(query, "timeout", "5")
            try:
                after = int(after_text)
            except ValueError:
                return _error(400, "after must be a number")
            try:
                timeout = float(timeout_text)
            except ValueError:
                return _error(400, "timeout must be a number")
            return _ok(wait_for_events(home_dir, after, timeout))

        if method == "GET" and path == "/v1/logs":
            name = _query_value(query, "name", "core")
            lines_text = _query_value(query, "lines", "200")
            try:
                limit = int(lines_text)
            except ValueError:
                return _error(400, "lines must be a number")
            if name not in ("core", "keeper"):
                return _error(400, "name must be core or keeper")
            path_log = os.path.join(store.server_home(home_dir), "logs", "%s.log" % name)
            text = ""
            try:
                with open(path_log, "r", encoding="utf-8", errors="replace") as handle_log:
                    text = handle_log.read()
            except OSError:
                text = ""
            rows = text.splitlines()
            if limit > 0:
                rows = rows[-limit:]
            return _ok({"name": name, "lines": rows})

        if method == "GET" and path == "/v1/bots":
            rows = []
            for bot in bots.list_bots(home_dir):
                cursor = bots.load_cursor(bot["id"], home_dir)
                row = dict(bot)
                row["mode"] = cursor.get("mode")
                row["health"] = cursor.get("health")
                rows.append(row)
            return _ok({"bots": rows})

        if method == "POST" and path == "/v1/bots":
            token_slot = body.get("token_slot") or ""
            folder = body.get("folder") or ""
            if not token_slot:
                return _error(400, "token_slot is required")
            bot = do("bot_add", token_slot=token_slot, folder=folder)
            return _ok(bot)

        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "v1" and parts[1] == "bots":
            bot_id = parts[2]
            if method == "DELETE":
                return _ok(do("bot_remove", bot_id=bot_id) or {"ok": True})
        if len(parts) == 4 and parts[0] == "v1" and parts[1] == "bots":
            bot_id = parts[2]
            action = parts[3]
            if method == "POST" and action == "pause":
                return _ok(do("bot_pause", bot_id=bot_id))
            if method == "POST" and action == "resume":
                return _ok(do("bot_resume", bot_id=bot_id))
            if method == "POST" and action == "pair":
                return _ok(do("bot_pair", bot_id=bot_id))
            if method == "GET" and action == "chats":
                rows = []
                for chat in chats.list_chats(bot_id, home_dir):
                    rows.append(chat)
                return _ok({"chats": rows})

        if len(parts) == 4 and parts[0] == "v1" and parts[1] == "chats" and method == "GET":
            bot_id = parts[2]
            chat_id = parts[3]
            chat = chats.load_chat(bot_id, chat_id, home_dir)
            if chat is None:
                return _error(404, "not found")
            return _ok(chat)

        if len(parts) == 5 and parts[0] == "v1" and parts[1] == "chats" and parts[4] == "turns" and method == "GET":
            bot_id = parts[2]
            chat_id = parts[3]
            path_log = os.path.join(chats.chat_dir(bot_id, chat_id, home_dir), "turns.jsonl")
            return _ok({"turns": store.read_lines(path_log)})

        if len(parts) == 5 and parts[0] == "v1" and parts[1] == "chats" and method == "POST":
            bot_id = parts[2]
            chat_id = parts[3]
            action = parts[4]
            if action == "stop":
                return _ok(do("chat_stop", bot_id=bot_id, chat_id=chat_id))
            if action == "pause":
                return _ok(do("chat_pause", bot_id=bot_id, chat_id=chat_id))
            if action == "resume":
                return _ok(do("chat_resume", bot_id=bot_id, chat_id=chat_id))
            if action == "new":
                return _ok(do("chat_new", bot_id=bot_id, chat_id=chat_id))
            if action == "send":
                return _ok(do("chat_send", bot_id=bot_id, chat_id=chat_id, text=body.get("text") or ""))
            if action == "lease":
                return _ok(do("chat_lease", bot_id=bot_id, chat_id=chat_id, holder=body.get("holder") or "coder:window"))
            if action == "release":
                return _ok(do("chat_release", bot_id=bot_id, chat_id=chat_id))
            if action == "reply":
                return _ok(do("chat_reply", bot_id=bot_id, chat_id=chat_id, text=body.get("text") or ""))

        if len(parts) == 5 and parts[0] == "v1" and parts[1] == "chats" and parts[4] == "messages" and method == "GET":
            bot_id = parts[2]
            chat_id = parts[3]
            limit_text = _query_value(query, "limit", "50")
            try:
                limit = int(limit_text)
            except ValueError:
                return _error(400, "limit must be a number")
            path_log = os.path.join(chats.chat_dir(bot_id, chat_id, home_dir), "messages.jsonl")
            rows = store.read_lines(path_log, limit=limit)
            return _ok({"messages": rows})

        return _error(404, "not found")
    except ValueError as exc:
        return _error(400, str(exc))


def _merged_config(home_dir, updates):
    """Return current settings overlaid with ``updates``, for a pre-check."""
    values = settings.load(home_dir)
    if isinstance(updates, dict):
        for key, value in updates.items():
            values[key] = value
    return values
