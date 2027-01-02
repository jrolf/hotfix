"""Pass a Hotfix Coder window action from the agent's shell to the open window.

The agent runs ``hotfix app <action> [value]``. That writes one small JSON file
under ``<HOTFIX_HOME>/app-actions/<client_id>/``. The window's routines poll
reads and deletes those files, then runs the same dispatcher the Menu uses.
"""

import json
import os
import time
import uuid


def actions_dir(client_id, home_dir=None):
    """Return the folder that holds pending actions for one window."""
    from hotfix_harness.config import hotfix_home

    root = home_dir or hotfix_home()
    return os.path.join(root, "app-actions", str(client_id or "").strip() or "headless")


def request_action(client_id, action_id, arg="", home_dir=None):
    """Write one action request and return the file path.

    ``action_id`` is an ``APP_ACTIONS`` id such as ``save-chat``. ``arg`` is
    the optional value, for example a theme name or a chat title.
    """
    folder = actions_dir(client_id, home_dir=home_dir)
    os.makedirs(folder, exist_ok=True)
    # Nanoseconds keep two writes in the same millisecond in request order.
    name = "%d-%s.json" % (time.time_ns(), uuid.uuid4().hex[:8])
    path = os.path.join(folder, name)
    payload = {"id": str(action_id or ""), "arg": str(arg or "")}
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
        handle.write("\n")
    os.replace(tmp_path, path)
    return path


# ``theme`` is a dispatcher case on the window, not a Menu row. The agent
# still names it: ``hotfix app theme arcade``.
APP_ACTION_IDS = (
    "new-chat",
    "history",
    "rename",
    "save-chat",
    "review",
    "workspace",
    "routines",
    "server",
    "model",
    "mode",
    "thinking",
    "harness",
    "settings",
    "shortcuts",
    "help",
    "info",
    "logs",
    "hyperlog",
    "theme",
    "dictation",
)


def valid_action_ids():
    """Return the action ids ``hotfix app`` accepts, Menu rows plus ``theme``."""
    return list(APP_ACTION_IDS)


def run_app_cli(args, home_dir=None, client_id=None, out=None, err=None):
    """Run ``hotfix app <action> [value]`` and return the exit code.

    A known id writes one request for this window and prints one line.
    An unknown id prints the valid ids and returns 2. ``-h`` prints usage.
    """
    import sys

    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    words = list(args or [])
    if not words or words[0] in ("-h", "--help"):
        out.write("Usage: hotfix app <action> [value]\n")
        out.write("Ask the open Hotfix Coder window to run one action.\n")
        out.write("Actions: %s\n" % ", ".join(valid_action_ids()))
        return 0 if words else 2
    action_id = str(words[0] or "").strip()
    arg = " ".join(words[1:]).strip()
    if action_id not in APP_ACTION_IDS:
        err.write("hotfix app: unknown action %s\n" % action_id)
        err.write("Valid actions: %s\n" % ", ".join(valid_action_ids()))
        return 2
    window = client_id if client_id is not None else (os.environ.get("HOTFIX_CLIENT_ID") or "")
    request_action(window, action_id, arg, home_dir=home_dir)
    if arg:
        out.write("Requested %s %s.\n" % (action_id, arg))
    else:
        out.write("Requested %s.\n" % action_id)
    return 0


def take_actions(client_id, home_dir=None):
    """Read and delete every pending action for ``client_id``.

    Returns a list of ``{"id", "arg"}`` dicts, oldest first. A damaged file
    is deleted and skipped so one bad write cannot stall the poll.
    """
    folder = actions_dir(client_id, home_dir=home_dir)
    if not os.path.isdir(folder):
        return []
    rows = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(folder, name)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            data = None
        try:
            os.remove(path)
        except OSError:
            pass
        if isinstance(data, dict) and data.get("id"):
            rows.append({"id": str(data.get("id") or ""), "arg": str(data.get("arg") or "")})
    return rows
