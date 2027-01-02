"""Queue, dispatch, result handling, and worker supervision.

The core never runs a harness. It starts a worker command from
``HOTFIX_SERVER_WORKER``, sends one turn at a time, and writes the reply back
to Telegram.
"""

import json
import os
import subprocess
import threading
import time

from hotfix_server import admit
from hotfix_server import bots
from hotfix_server import chats
from hotfix_server import governor
from hotfix_server import store
from hotfix_server import updates


QUEUE_FULL = "Still working on earlier messages. This one was not queued."
SPEND_NOTICE = "The daily spend limit has been reached. This message was not run."
RATE_NOTICE = "This conversation has reached its hourly turn limit. This message was not run."
PAUSED_NOTICE = "This conversation is paused after three failed turns in a row."
FAILED_PREFIX = "That did not work: "
OFF_NOTICE = "Hotfix server was turned off."
TIMEOUT_ERROR = "timed out"
INTERRUPTED_NOTICE = "That turn was interrupted. Send the message again if you still need it."


def worker_key(bot_id, chat_id):
    """Return the worker map key for one conversation."""
    return "%s-%s" % (bot_id, chat_id)


def total_queued(home_dir):
    """Return the number of waiting messages across every chat."""
    total = 0
    for bot in bots.list_bots(home_dir):
        for chat in chats.list_chats(bot["id"], home_dir):
            total += len(chats.queue(bot["id"], chat["chat_id"], home_dir))
    return total


def enqueue_text(state, bot_id, chat_id, item):
    """Queue a plain-text message, or refuse when a cap is hit."""
    home_dir = state["home_dir"]
    values = state.get("settings") or {}
    per_chat = values.get("queue_per_chat") or 5
    total_cap = values.get("queue_total") or 50
    if total_queued(home_dir) >= total_cap:
        updates.send_chat(state, bot_id, chat_id, QUEUE_FULL)
        return False
    if not chats.enqueue(bot_id, chat_id, item, per_chat, home_dir):
        updates.send_chat(state, bot_id, chat_id, QUEUE_FULL)
        return False
    return True


def _spent_today(home_dir, now_ts):
    """Return today's spend from ``spend.json``."""
    path = os.path.join(store.server_home(home_dir), "spend.json")
    data = store.read_json(path, default={})
    if not isinstance(data, dict):
        return 0
    day = time.strftime("%Y-%m-%d", time.localtime(now_ts))
    return float(data.get(day) or 0)


def _add_spend(home_dir, now_ts, dollars):
    """Add known dollars to today's spend."""
    if dollars is None:
        return
    path = os.path.join(store.server_home(home_dir), "spend.json")
    data = store.read_json(path, default={})
    if not isinstance(data, dict):
        data = {}
    day = time.strftime("%Y-%m-%d", time.localtime(now_ts))
    data[day] = float(data.get(day) or 0) + float(dollars)
    store.write_json(path, data)


def _worker_command(bot_id, chat_id):
    """Return the argv that starts one worker."""
    raw = os.environ.get("HOTFIX_SERVER_WORKER") or "[]"
    try:
        argv = json.loads(raw)
    except ValueError:
        argv = []
    if not isinstance(argv, list) or not argv:
        raise RuntimeError("HOTFIX_SERVER_WORKER is not set.")
    command = [str(part) for part in argv]
    command.append(str(bot_id))
    command.append(str(chat_id))
    return command


def start_worker(state, bot_id, chat_id):
    """Start a worker process, or call the fake ``start_worker`` on state."""
    starter = state.get("start_worker")
    if starter is not None:
        return starter(state, bot_id, chat_id)
    home_dir = state["home_dir"]
    log_path = os.path.join(
        store.server_home(home_dir),
        "logs",
        "worker-%s-%s.log" % (bot_id, chat_id),
    )
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    log_handle = open(log_path, "ab")
    proc = subprocess.Popen(
        _worker_command(bot_id, chat_id),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=log_handle,
        start_new_session=True,
    )
    worker = {
        "pid": proc.pid,
        "proc": proc,
        "busy": False,
        "last_used": time.time(),
        "bot_id": str(bot_id),
        "chat_id": str(chat_id),
        "turn_id": "",
        "started": 0,
        "log": log_handle,
        "first": True,
    }
    thread = threading.Thread(
        target=_read_worker,
        args=(state, worker_key(bot_id, chat_id), worker),
        name="hotfix-worker-%s-%s" % (bot_id, chat_id),
    )
    thread.daemon = True
    worker["thread"] = thread
    thread.start()
    return worker


def _read_worker(state, key, worker):
    """Read JSON results from a worker until it exits."""
    proc = worker.get("proc")
    if proc is None or proc.stdout is None:
        return
    while True:
        line = proc.stdout.readline()
        if not line:
            break
        text = line.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            result = json.loads(text)
        except ValueError:
            continue
        handle_result(state, key, result, time.time())
    _worker_exited(state, key)


def send_to_worker(worker, message):
    """Write one JSON line to the worker stdin. Tests put a fake proc on the worker."""
    proc = worker.get("proc")
    payload = json.dumps(message) + "\n"
    sender = worker.get("send")
    if sender is not None:
        sender(message)
        return
    if proc is None or proc.stdin is None:
        return
    proc.stdin.write(payload.encode("utf-8"))
    proc.stdin.flush()


def _send_turn(state, key, worker, item, now_ts):
    """Mark the worker busy and send one turn."""
    values = state.get("settings") or {}
    turn_id = "t-%s-%s" % (key, int(now_ts * 1000))
    first = bool(worker.get("first"))
    message = chats.turn_message(
        turn_id,
        item.get("text") or "",
        values.get("turn_time_limit_seconds") or 600,
        first,
    )
    worker["busy"] = True
    worker["turn_id"] = turn_id
    worker["started"] = now_ts
    worker["first"] = False
    worker["last_used"] = now_ts
    send_to_worker(worker, message)
    _start_typing(state, worker)


def _start_typing(state, worker):
    """Send the typing indicator every 4 seconds while the turn runs."""
    def loop():
        bot_id = worker.get("bot_id")
        chat_id = worker.get("chat_id")
        while worker.get("busy") and not state.get("stop"):
            typer = state.get("typing")
            if typer is not None:
                typer(bot_id, chat_id)
            else:
                bot = bots.load_bot(bot_id, state["home_dir"])
                if bot is not None:
                    token = updates.bot_token(bot, state["home_dir"])
                    if token:
                        try:
                            from hotfix_server import telegram

                            telegram.send_typing(
                                updates.api_base(state),
                                token,
                                chat_id,
                                transport=state.get("transport"),
                            )
                        except Exception:
                            pass
            waited = 0
            while waited < 4 and worker.get("busy") and not state.get("stop"):
                time.sleep(0.2)
                waited += 0.2

    thread = threading.Thread(target=loop, name="hotfix-typing")
    thread.daemon = True
    thread.start()


def _drop_stale(state, bot_id, chat_id, now_ts):
    """Drop queued messages older than the stale limit, with the offline notice."""
    home_dir = state["home_dir"]
    limit = (state.get("settings") or {}).get("stale_message_seconds") or 600
    kept = []
    dropped = False
    for item in chats.queue(bot_id, chat_id, home_dir):
        ts = item.get("ts") or now_ts
        if now_ts - ts > limit:
            dropped = True
            continue
        kept.append(item)
    if dropped:
        path = os.path.join(chats.chat_dir(bot_id, chat_id, home_dir), "queue.json")
        store.write_json(path, kept)
        updates.send_chat(state, bot_id, chat_id, updates.OFFLINE_REPLY)
    return kept


def dispatch_once(state, now_ts):
    """Try to start or send one waiting message for each chat."""
    if state.get("hold"):
        return
    home_dir = state["home_dir"]
    values = state.get("settings") or {}
    workers = state.setdefault("workers", {})
    sample = state.get("sample") or {}
    total_mb = sample.get("total_mb") or 0
    running = 0
    for worker in workers.values():
        if isinstance(worker, dict) and worker.get("busy"):
            running += 1

    for bot in bots.list_bots(home_dir):
        for chat in chats.list_chats(bot["id"], home_dir):
            bot_id = bot["id"]
            chat_id = chat["chat_id"]
            waiting = _drop_stale(state, bot_id, chat_id, now_ts)
            if not waiting:
                continue
            key = worker_key(bot_id, chat_id)
            worker = workers.get(key)
            world = {
                "lease": chats.lease_holder(bot_id, chat_id, now_ts, home_dir),
                "busy": bool(worker and worker.get("busy")),
                "spent_today": _spent_today(home_dir, now_ts),
                "turns_last_hour": len(chats.recent_turns(bot_id, chat_id, now_ts - 3600, home_dir)),
                "has_worker": bool(worker),
                "running_turns": running,
                "total_mb": total_mb,
            }
            reason = admit.admit(chat, world, values)
            if reason == "start-worker":
                item = chats.dequeue(bot_id, chat_id, home_dir)
                if item is None:
                    continue
                worker = start_worker(state, bot_id, chat_id)
                workers[key] = worker
                _send_turn(state, key, worker, item, now_ts)
                running += 1
            elif reason == "send-to-worker":
                item = chats.dequeue(bot_id, chat_id, home_dir)
                if item is None:
                    continue
                _send_turn(state, key, worker, item, now_ts)
                running += 1
            elif reason == "memory-wait":
                idle_key = admit.pick_idle(_idle_view(workers))
                if idle_key:
                    _end_worker(state, idle_key)
            elif reason == "spend-limit":
                chats.dequeue(bot_id, chat_id, home_dir)
                told = state.setdefault("spend_told", set())
                if key not in told:
                    updates.send_chat(state, bot_id, chat_id, SPEND_NOTICE)
                    told.add(key)
            elif reason == "rate-limit":
                chats.dequeue(bot_id, chat_id, home_dir)
                told = state.setdefault("rate_told", set())
                if key not in told:
                    updates.send_chat(state, bot_id, chat_id, RATE_NOTICE)
                    told.add(key)


def _idle_view(workers):
    """Return the worker dict admit.pick_idle expects."""
    view = {}
    for key, worker in (workers or {}).items():
        if not isinstance(worker, dict):
            continue
        view[key] = {
            "rss_mb": worker.get("rss_mb") or 0,
            "busy": bool(worker.get("busy")),
            "last_used": worker.get("last_used") or 0,
        }
    return view


def _end_worker(state, key):
    """Ask a worker to exit, then drop it from the map."""
    workers = state.get("workers") or {}
    worker = workers.get(key)
    if not isinstance(worker, dict):
        return
    try:
        send_to_worker(worker, chats.exit_message())
    except Exception:
        pass
    proc = worker.get("proc")
    if proc is not None:
        try:
            proc.wait(timeout=2)
        except Exception:
            table = governor.process_table()
            if worker.get("pid"):
                governor.kill_tree(table, worker.get("pid"))
    workers.pop(key, None)


def handle_result(state, key, result, now_ts):
    """Record a finished turn, send the reply, and pause after three failures."""
    home_dir = state["home_dir"]
    workers = state.get("workers") or {}
    worker = workers.get(key) or {}
    bot_id = worker.get("bot_id") or ""
    chat_id = worker.get("chat_id") or ""
    if not bot_id or not chat_id:
        parts = str(key).split("-", 1)
        if len(parts) == 2:
            bot_id, chat_id = parts
    chat = chats.load_chat(bot_id, chat_id, home_dir)
    if chat is None:
        return
    state_name = result.get("state") or "failed"
    seconds = 0
    if worker.get("started"):
        seconds = max(0, now_ts - worker.get("started"))
    chats.append_turn(
        bot_id,
        chat_id,
        {
            "ts": now_ts,
            "state": state_name,
            "seconds": seconds,
            "dollars": result.get("dollars"),
            "model": result.get("model") or "",
            "harness": result.get("harness") or "",
        },
        home_dir,
    )
    chat["turns"] = (chat.get("turns") or 0) + 1
    chat["last_turn_state"] = state_name
    if result.get("dollars") is not None:
        chat["dollars"] = result.get("dollars")
        _add_spend(home_dir, now_ts, result.get("dollars"))
    if state_name == "failed":
        chat["fail_streak"] = (chat.get("fail_streak") or 0) + 1
    else:
        chat["fail_streak"] = 0
    if result.get("reset_session"):
        chat["session_serial"] = (chat.get("session_serial") or 0) + 1
    chats.save_chat(chat, home_dir)

    reply = result.get("reply") or ""
    if state_name == "failed":
        reply = FAILED_PREFIX + (result.get("error") or reply or "unknown error")
    values = state.get("settings") or {}
    parts = chats.split_reply(
        reply,
        limit=4096,
        max_parts=values.get("replies_per_turn") or 10,
    )
    for index, part in enumerate(parts):
        updates.send_chat(state, bot_id, chat_id, part)
        if index < len(parts) - 1:
            time.sleep(1.1)

    pause_at = values.get("fail_streak_pause") or 3
    if chat.get("fail_streak") >= pause_at:
        chat["paused"] = True
        chats.save_chat(chat, home_dir)
        updates.send_chat(state, bot_id, chat_id, PAUSED_NOTICE)

    if isinstance(worker, dict):
        worker["busy"] = False
        worker["last_used"] = now_ts
        worker["turn_id"] = ""
        worker["started"] = 0


def _worker_exited(state, key):
    """If a worker dies during a turn, record interrupted and tell the chat."""
    workers = state.get("workers") or {}
    worker = workers.get(key)
    if not isinstance(worker, dict):
        return
    if worker.get("busy"):
        bot_id = worker.get("bot_id")
        chat_id = worker.get("chat_id")
        chats.append_turn(
            bot_id,
            chat_id,
            {"ts": time.time(), "state": "interrupted", "seconds": 0, "dollars": None, "model": "", "harness": ""},
            state["home_dir"],
        )
        chat = chats.load_chat(bot_id, chat_id, state["home_dir"])
        if chat is not None:
            chat["last_turn_state"] = "interrupted"
            chats.save_chat(chat, state["home_dir"])
        updates.send_chat(state, bot_id, chat_id, INTERRUPTED_NOTICE)
    workers.pop(key, None)


def supervise(state, now_ts):
    """End timed-out turns, idle workers, and extra idle workers."""
    values = state.get("settings") or {}
    limit = (values.get("turn_time_limit_seconds") or 600) + 30
    idle_limit = values.get("worker_idle_seconds") or 600
    max_idle = values.get("max_idle_workers") or 2
    workers = state.get("workers") or {}
    for key, worker in list(workers.items()):
        if not isinstance(worker, dict):
            continue
        proc = worker.get("proc")
        if proc is not None and proc.poll() is not None:
            _worker_exited(state, key)
            continue
        if worker.get("busy") and worker.get("started") and (now_ts - worker["started"] > limit):
            table = governor.process_table()
            if worker.get("pid"):
                governor.kill_tree(table, worker.get("pid"))
            handle_result(
                state,
                key,
                chats.result_message(worker.get("turn_id") or "", "failed", "", TIMEOUT_ERROR, None, [], "", ""),
                now_ts,
            )
            workers.pop(key, None)
    idle = []
    for key, worker in list((state.get("workers") or {}).items()):
        if isinstance(worker, dict) and not worker.get("busy"):
            idle.append((worker.get("last_used") or 0, key))
            if now_ts - (worker.get("last_used") or 0) > idle_limit:
                _end_worker(state, key)
    idle.sort()
    extra = len(idle) - max_idle
    index = 0
    while extra > 0 and index < len(idle):
        key = idle[index][1]
        if key in (state.get("workers") or {}):
            _end_worker(state, key)
            extra -= 1
        index += 1


def dispatcher_loop(state):
    """Dispatch waiting messages and supervise workers until the core stops."""
    while not state.get("stop"):
        try:
            now_ts = time.time()
            dispatch_once(state, now_ts)
            supervise(state, now_ts)
        except Exception as exc:
            store.log_event("dispatch-error", {"error": str(exc)}, state["home_dir"])
        time.sleep(0.5)


LEASE_GRACE_SECONDS = 5


def chat_lease(state, bot_id, chat_id, holder):
    """Give the conversation to a Coder window. The server never refuses.

    If a server turn is running, it gets a short grace period, then stops.
    """
    chat = chats.load_chat(bot_id, chat_id, state["home_dir"])
    if chat is None:
        raise ValueError("Unknown chat.")
    now_ts = time.time()
    chats.take_lease(bot_id, chat_id, holder, now_ts, state["home_dir"])
    key = worker_key(bot_id, chat_id)
    worker = (state.get("workers") or {}).get(key)
    if isinstance(worker, dict) and worker.get("busy"):
        def stop_later():
            time.sleep(LEASE_GRACE_SECONDS)
            if chats.lease_holder(bot_id, chat_id, time.time(), state["home_dir"]) != "server":
                chat_stop(state, bot_id, chat_id)

        thread = threading.Thread(target=stop_later, name="hotfix-lease-grace")
        thread.daemon = True
        thread.start()
    store.log_event("lease", {"bot_id": bot_id, "chat_id": chat_id, "holder": holder}, state["home_dir"])
    return {"ok": True, "holder": holder}


def chat_release(state, bot_id, chat_id):
    """Return the conversation to the server."""
    chats.release_lease(bot_id, chat_id, state["home_dir"])
    store.log_event("release", {"bot_id": bot_id, "chat_id": chat_id}, state["home_dir"])
    return {"ok": True}


def chat_stop(state, bot_id, chat_id):
    """Write the stop file for one conversation."""
    work = os.path.join(chats.chat_dir(bot_id, chat_id, state["home_dir"]), "work")
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "stop"), "w", encoding="utf-8"):
        pass
    key = worker_key(bot_id, chat_id)
    worker = (state.get("workers") or {}).get(key)
    if isinstance(worker, dict):
        send_to_worker(worker, chats.stop_message())
    return {"ok": True}


def chat_pause(state, bot_id, chat_id):
    """Pause one conversation."""
    chat = chats.load_chat(bot_id, chat_id, state["home_dir"])
    if chat is None:
        raise ValueError("Unknown chat.")
    chat["paused"] = True
    chats.save_chat(chat, state["home_dir"])
    return chat


def chat_resume(state, bot_id, chat_id):
    """Resume one conversation."""
    chat = chats.load_chat(bot_id, chat_id, state["home_dir"])
    if chat is None:
        raise ValueError("Unknown chat.")
    chat["paused"] = False
    chat["fail_streak"] = 0
    chats.save_chat(chat, state["home_dir"])
    return chat


def chat_new(state, bot_id, chat_id):
    """Start a fresh session and end the resident worker."""
    chat = chats.load_chat(bot_id, chat_id, state["home_dir"])
    if chat is None:
        raise ValueError("Unknown chat.")
    chat["session_serial"] = (chat.get("session_serial") or 0) + 1
    chats.save_chat(chat, state["home_dir"])
    _end_worker(state, worker_key(bot_id, chat_id))
    return chat


def shutdown_workers(state):
    """Stop every running turn, wait, then end remaining worker trees."""
    home_dir = state["home_dir"]
    workers = state.get("workers") or {}
    for key, worker in list(workers.items()):
        if not isinstance(worker, dict):
            continue
        bot_id = worker.get("bot_id")
        chat_id = worker.get("chat_id")
        if worker.get("busy"):
            chat_stop(state, bot_id, chat_id)
    deadline = time.time() + 8
    while time.time() < deadline:
        busy = False
        for worker in (state.get("workers") or {}).values():
            if isinstance(worker, dict) and worker.get("busy"):
                busy = True
        if not busy:
            break
        time.sleep(0.2)
    table = governor.process_table()
    for key, worker in list((state.get("workers") or {}).items()):
        if not isinstance(worker, dict):
            continue
        bot_id = worker.get("bot_id")
        chat_id = worker.get("chat_id")
        if worker.get("pid"):
            governor.kill_tree(table, worker.get("pid"), grace=1.0)
        try:
            updates.send_chat(state, bot_id, chat_id, OFF_NOTICE)
        except Exception:
            pass
        (state.get("workers") or {}).pop(key, None)
