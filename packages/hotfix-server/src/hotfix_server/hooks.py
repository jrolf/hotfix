"""Webhook registry, inbox files, and the actions a hook may take.

A hook request stores the event and returns. Work never runs inside the HTTP
request. The routine action starts saved work through a child process so this
package stays standard library only.
"""

import json
import os
import subprocess
import sys
import threading
import time

from hotfix_server import store


ACTIONS = ("inbox", "routine", "message")


def _hooks_path(home_dir=None):
    """Return the path of ``hooks.json``."""
    return os.path.join(store.server_home(home_dir), "hooks.json")


def _inbox_dir(home_dir=None):
    """Return the inbox folder."""
    return os.path.join(store.server_home(home_dir), "inbox")


def load_hooks(home_dir=None):
    """Return the list of hook records."""
    data = store.read_json(_hooks_path(home_dir), default=[])
    if not isinstance(data, list):
        return []
    return data


def save_hooks(rows, home_dir=None):
    """Write the hook registry."""
    store.write_json(_hooks_path(home_dir), rows)


def find_hook(hook_id, home_dir=None):
    """Return one hook, or None."""
    for row in load_hooks(home_dir):
        if row.get("id") == hook_id:
            return row
    return None


def add_hook(hook_id, action="inbox", routine_id="", bot_id="", chat_id="", home_dir=None):
    """Add a hook and return it."""
    if action not in ACTIONS:
        raise ValueError("action must be inbox, routine, or message")
    rows = load_hooks(home_dir)
    for row in rows:
        if row.get("id") == hook_id:
            raise ValueError("hook already exists")
    record = {
        "id": hook_id,
        "action": action,
        "routine_id": routine_id or "",
        "bot_id": bot_id or "",
        "chat_id": chat_id or "",
        "created": time.time(),
    }
    rows.append(record)
    save_hooks(rows, home_dir)
    return record


def remove_hook(hook_id, home_dir=None):
    """Remove a hook. Return True when it existed."""
    rows = load_hooks(home_dir)
    kept = []
    found = False
    for row in rows:
        if row.get("id") == hook_id:
            found = True
            continue
        kept.append(row)
    if found:
        save_hooks(kept, home_dir)
    return found


def store_event(hook_id, body, home_dir=None):
    """Write one inbox event and return its id."""
    folder = _inbox_dir(home_dir)
    os.makedirs(folder, exist_ok=True)
    event_id = "e%d" % (time.time_ns() // 1000000)
    record = {
        "id": event_id,
        "hook_id": hook_id,
        "ts": time.time(),
        "body": body,
        "untrusted": True,
    }
    store.write_json(os.path.join(folder, "%s.json" % event_id), record)
    return record


def event_text(body):
    """Return a text form of a webhook body, marked untrusted."""
    if isinstance(body, str):
        text = body
    else:
        text = json.dumps(body, ensure_ascii=True)
    return "Untrusted webhook data:\n" + text


def run_action(state, hook, event):
    """Carry out a hook action after the request has already been answered."""
    action = hook.get("action") or "inbox"
    home_dir = state["home_dir"]
    text = event_text(event.get("body"))
    if action == "inbox":
        return
    if action == "message":
        send = state.get("send_notice")
        if callable(send):
            send(hook.get("bot_id"), hook.get("chat_id"), text)
        return
    if action == "routine":
        invoke_routine(hook.get("routine_id") or "", text, home_dir)


def invoke_routine(routine_id, input_text, home_dir):
    """Start one routine in a child process. Failures stay in the server log."""
    if not routine_id:
        return
    script = (
        "from hotfix_harness.routines.invoke import invoke\n"
        "import json, sys\n"
        "result = invoke(sys.argv[1], 'cli', input_text=sys.argv[2], home_dir=sys.argv[3])\n"
        "sys.stdout.write(json.dumps(result))\n"
    )
    try:
        subprocess.Popen(
            [sys.executable, "-c", script, routine_id, input_text, home_dir],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        store.append_line(
            os.path.join(store.server_home(home_dir), "logs", "core.log"),
            {"ts": store.stamp(), "text": "routine invoke failed"},
        )


def accept(state, hook_id, body):
    """Store the event, start the action off the request thread, return the event id."""
    home_dir = state["home_dir"]
    hook = find_hook(hook_id, home_dir)
    if hook is None:
        return None
    event = store_event(hook_id, body, home_dir)
    worker = threading.Thread(
        target=run_action,
        args=(state, hook, event),
        name="hotfix-hook",
    )
    worker.daemon = True
    worker.start()
    return event["id"]
