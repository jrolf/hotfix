"""Conversations, message logs, queues, leases, reply splitting, and pipe messages.

A conversation is named by bot id and chat id together. Disk is the truth: the
core can be killed and restart from these files. The lease says who may write
to the session. Coder outranks the server.
"""

import os

from hotfix_server import store


CHAT_DEFAULTS = {
    "bot_id": "",
    "chat_id": "",
    "kind": "private",
    "title": "",
    "member": {"user_id": "", "name": ""},
    "session_serial": 0,
    "last_update_id": 0,
    "messages_in": 0,
    "messages_out": 0,
    "turns": 0,
    "last_message_ts": 0,
    "last_turn_state": "",
    "dollars": None,
    "fail_streak": 0,
    "paused": False,
    "missed": 0,
    "created_at": 0,
}

CODER_LEASE_SECONDS = 60
CUT_LINE = "The reply was cut."


def normalize_chat(raw):
    """Return a chat dict with exactly the stored keys, filling defaults."""
    source = raw if isinstance(raw, dict) else {}
    member = source.get("member")
    if not isinstance(member, dict):
        member = {}
    chat = dict(CHAT_DEFAULTS)
    chat["bot_id"] = str(source.get("bot_id") or "")
    chat["chat_id"] = str(source.get("chat_id") or "")
    chat["kind"] = source.get("kind") or "private"
    chat["title"] = source.get("title") or ""
    chat["member"] = {
        "user_id": member.get("user_id") if member.get("user_id") is not None else "",
        "name": member.get("name") or "",
    }
    for key in (
        "session_serial",
        "last_update_id",
        "messages_in",
        "messages_out",
        "turns",
        "last_message_ts",
        "fail_streak",
        "missed",
        "created_at",
    ):
        if key in source and source[key] is not None:
            chat[key] = source[key]
    chat["last_turn_state"] = source.get("last_turn_state") or ""
    if "dollars" in source:
        chat["dollars"] = source.get("dollars")
    chat["paused"] = bool(source.get("paused"))
    return chat


def chat_dir(bot_id, chat_id, home_dir=None):
    """Return the folder for one conversation."""
    return os.path.join(
        store.server_home(home_dir),
        "bots",
        str(bot_id),
        "chats",
        str(chat_id),
    )


def _chat_path(bot_id, chat_id, home_dir=None):
    """Return the path of ``chat.json``."""
    return os.path.join(chat_dir(bot_id, chat_id, home_dir), "chat.json")


def load_chat(bot_id, chat_id, home_dir=None):
    """Return the normalized chat, or ``None`` when it is missing."""
    data = store.read_json(_chat_path(bot_id, chat_id, home_dir), default=None)
    if not isinstance(data, dict):
        return None
    return normalize_chat(data)


def save_chat(chat, home_dir=None):
    """Write a normalized chat record and return it."""
    clean = normalize_chat(chat)
    if not clean["bot_id"] or not clean["chat_id"]:
        raise ValueError("A chat needs a bot id and a chat id.")
    store.write_json(_chat_path(clean["bot_id"], clean["chat_id"], home_dir), clean)
    return clean


def list_chats(bot_id, home_dir=None):
    """Return every saved chat for one bot, sorted by chat id."""
    root = os.path.join(store.server_home(home_dir), "bots", str(bot_id), "chats")
    found = []
    try:
        names = os.listdir(root)
    except OSError:
        return []
    for name in names:
        chat = load_chat(bot_id, name, home_dir)
        if chat is not None:
            found.append(chat)
    found.sort(key=lambda item: str(item.get("chat_id") or ""))
    return found


def session_id(chat):
    """Return the Hotfix session id for this conversation."""
    clean = normalize_chat(chat)
    return "tg-%s-%s-%s" % (clean["bot_id"], clean["chat_id"], clean["session_serial"])


def append_message(bot_id, chat_id, record, home_dir=None):
    """Append one message record to ``messages.jsonl``."""
    path = os.path.join(chat_dir(bot_id, chat_id, home_dir), "messages.jsonl")
    store.append_line(path, record)
    return record


def append_turn(bot_id, chat_id, record, home_dir=None):
    """Append one turn record to ``turns.jsonl``."""
    path = os.path.join(chat_dir(bot_id, chat_id, home_dir), "turns.jsonl")
    store.append_line(path, record)
    return record


def recent_turns(bot_id, chat_id, since_ts, home_dir=None):
    """Return turn records whose ``ts`` is at least ``since_ts``."""
    path = os.path.join(chat_dir(bot_id, chat_id, home_dir), "turns.jsonl")
    found = []
    for record in store.read_lines(path):
        if not isinstance(record, dict):
            continue
        ts = record.get("ts") or 0
        if ts >= since_ts:
            found.append(record)
    return found


def _queue_path(bot_id, chat_id, home_dir=None):
    """Return the path of ``queue.json``."""
    return os.path.join(chat_dir(bot_id, chat_id, home_dir), "queue.json")


def queue(bot_id, chat_id, home_dir=None):
    """Return the waiting items for one conversation."""
    data = store.read_json(_queue_path(bot_id, chat_id, home_dir), default=[])
    if not isinstance(data, list):
        return []
    return data


def queue_depth(home_dir=None):
    """Return the number of waiting messages across every chat."""
    from hotfix_server import bots

    total = 0
    for bot in bots.list_bots(home_dir):
        for chat in list_chats(bot["id"], home_dir):
            total += len(queue(bot["id"], chat["chat_id"], home_dir))
    return total


def enqueue(bot_id, chat_id, item, cap, home_dir=None):
    """Append ``item`` to the queue. Return False when the queue is already at ``cap``."""
    items = queue(bot_id, chat_id, home_dir)
    if len(items) >= cap:
        return False
    items.append(item)
    store.write_json(_queue_path(bot_id, chat_id, home_dir), items)
    return True


def dequeue(bot_id, chat_id, home_dir=None):
    """Remove and return the first waiting item, or ``None`` when the queue is empty."""
    items = queue(bot_id, chat_id, home_dir)
    if not items:
        return None
    first = items[0]
    rest = items[1:]
    store.write_json(_queue_path(bot_id, chat_id, home_dir), rest)
    return first


def _lease_path(bot_id, chat_id, home_dir=None):
    """Return the path of ``lease.json``."""
    return os.path.join(chat_dir(bot_id, chat_id, home_dir), "lease.json")


def lease_holder(bot_id, chat_id, now_ts, home_dir=None):
    """Return who holds the conversation: ``server``, or the recorded holder.

    A missing file means the server holds it. A ``coder:`` lease older than 60
    seconds is treated as abandoned, and the server holds it again.
    """
    data = store.read_json(_lease_path(bot_id, chat_id, home_dir), default=None)
    if not isinstance(data, dict):
        return "server"
    holder = str(data.get("holder") or "server")
    if holder.startswith("coder:"):
        taken = data.get("ts") or 0
        if (now_ts - taken) > CODER_LEASE_SECONDS:
            return "server"
        return holder
    if not holder:
        return "server"
    return holder


def take_lease(bot_id, chat_id, holder, now_ts, home_dir=None):
    """Record that ``holder`` now holds the conversation."""
    record = {"holder": holder, "ts": now_ts}
    store.write_json(_lease_path(bot_id, chat_id, home_dir), record)
    return record


def release_lease(bot_id, chat_id, home_dir=None):
    """Give the conversation back to the server by removing the lease file."""
    path = _lease_path(bot_id, chat_id, home_dir)
    try:
        os.remove(path)
    except OSError:
        pass


def split_reply(text, limit=4096, max_parts=10):
    """Split a reply into Telegram-sized parts.

    Splits at blank lines first, then at line breaks, then hard at ``limit``.
    When more than ``max_parts`` parts result, keep ``max_parts`` and end the
    last one with a line saying the reply was cut.
    """
    body = "" if text is None else str(text)
    if not body:
        return [""]
    paragraphs = body.split("\n\n")
    pieces = []
    for paragraph in paragraphs:
        if len(paragraph) <= limit:
            pieces.append(paragraph)
            continue
        lines = paragraph.split("\n")
        for line in lines:
            if len(line) <= limit:
                pieces.append(line)
                continue
            start = 0
            while start < len(line):
                pieces.append(line[start:start + limit])
                start += limit
    parts = []
    current = ""
    for piece in pieces:
        if not current:
            current = piece
            continue
        candidate = current + "\n\n" + piece
        if len(candidate) <= limit:
            current = candidate
        else:
            parts.append(current)
            current = piece
    if current or not parts:
        parts.append(current)
    if len(parts) <= max_parts:
        return parts
    kept = parts[:max_parts]
    last = kept[-1]
    suffix = "\n" + CUT_LINE
    room = limit - len(suffix)
    if room < 0:
        room = 0
    if len(last) > room:
        last = last[:room]
    kept[-1] = last + suffix
    return kept


def turn_message(turn_id, text, time_limit_s, first):
    """Return the pipe dict that asks a worker to run one turn."""
    return {
        "kind": "turn",
        "turn_id": turn_id,
        "text": text,
        "time_limit_s": time_limit_s,
        "first": bool(first),
    }


def stop_message():
    """Return the pipe dict that asks a worker to stop the running turn."""
    return {"kind": "stop"}


def exit_message():
    """Return the pipe dict that asks a worker to close its engine and exit."""
    return {"kind": "exit"}


def result_message(turn_id, state, reply, error, dollars, changed_files, model, harness, reset_session=False):
    """Return the pipe dict a worker writes when a turn ends.

    ``state`` is one of ``succeeded``, ``failed``, ``stopped``, ``needs_you``.
    """
    return {
        "kind": "result",
        "turn_id": turn_id,
        "state": state,
        "reply": reply,
        "error": error,
        "dollars": dollars,
        "changed_files": changed_files,
        "model": model,
        "harness": harness,
        "reset_session": bool(reset_session),
    }
