"""Durable session records under ``<HOTFIX_HOME>/sessions/<workspace key>/<session id>.json``.

One record is one conversation. It carries the full ThoughtFlow ``MEMORY`` JSON payload,
so tool calls, control records, and a pending ``ask_user`` suspension all survive a
restart, plus a little metadata for listings:

```text
record = format + session_id + cwd + title + mode + created_at + updated_at + turns + memory
```

The workspace key is the folder name plus a short hash of the absolute workspace path,
so sessions from different repositories never mix and the folder stays readable.
Writes are atomic (temp file then rename) so a crash never leaves half a session.
"""

import hashlib
import json
import os
import time
import uuid

from thoughtflow import MEMORY

from hotfix_harness.config import hotfix_home

tfc_home = hotfix_home

RECORD_FORMAT = "tfc-session/1"


def default_sessions_dir():
    """Return ``<HOTFIX_HOME>/sessions`` (``~/.hotfix/sessions`` unless ``$HOTFIX_HOME`` is set)."""
    return os.path.join(hotfix_home(), "sessions")


def workspace_key(cwd):
    """Return a readable, collision-safe folder name for a workspace path.

    Example::

        >>> workspace_key("/Users/alice/code/calc")   # doctest: +SKIP
        'calc-3f9a1c2b7d10'
    """
    real = os.path.realpath(os.path.abspath(cwd))
    digest = hashlib.sha1(real.encode("utf-8")).hexdigest()[:12]
    base = os.path.basename(real.rstrip(os.sep)) or "root"
    safe = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in base)
    return "%s-%s" % (safe, digest)


def new_session_id():
    """Return a sortable, unique session id such as ``20261203-142501-ab12cd``."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    return "%s-%s" % (stamp, uuid.uuid4().hex[:6])


def _workspace_dir(sessions_dir, cwd):
    return os.path.join(sessions_dir, workspace_key(cwd))


def _record_path(sessions_dir, cwd, session_id):
    safe_id = os.path.basename(str(session_id))
    return os.path.join(_workspace_dir(sessions_dir, cwd), "%s.json" % safe_id)


def save_session(sessions_dir, cwd, session_id, memory, title="", mode="auto", turns=0, created_at=None):
    """Write one session record atomically and return its metadata (without memory).

    ``memory`` is the live ThoughtFlow ``MEMORY``; it is stored as the parsed object of
    ``memory.to_json()`` so the file is plain, diffable JSON.
    """
    folder = _workspace_dir(sessions_dir, cwd)
    os.makedirs(folder, exist_ok=True)
    now = time.time()
    record = {
        "format": RECORD_FORMAT,
        "session_id": str(session_id),
        "cwd": os.path.abspath(cwd),
        "title": str(title or ""),
        "mode": str(mode or "auto"),
        "created_at": float(created_at or now),
        "updated_at": now,
        "turns": int(turns),
        "memory": json.loads(memory.to_json()),
    }
    path = _record_path(sessions_dir, cwd, session_id)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=1, sort_keys=True)
    os.replace(tmp_path, path)
    return _summary(record)


def load_session(sessions_dir, cwd, session_id):
    """Return ``(metadata, memory)`` for a saved session, or raise ``FileNotFoundError``."""
    path = _record_path(sessions_dir, cwd, session_id)
    with open(path, "r", encoding="utf-8") as handle:
        record = json.load(handle)
    memory = MEMORY.from_json(json.dumps(record.get("memory") or {}))
    return _summary(record), memory


def list_sessions(sessions_dir, cwd, limit=50):
    """Return saved session metadata for ``cwd``, newest first (unreadable files skipped)."""
    folder = _workspace_dir(sessions_dir, cwd)
    if not os.path.isdir(folder):
        return []
    found = []
    for name in os.listdir(folder):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, name), "r", encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            continue
        found.append(_summary(record))
    found.sort(key=lambda item: item["updated_at"], reverse=True)
    return found[: int(limit)]


def _summary(record):
    """Return the listing view of a record: everything except the memory payload."""
    return {
        "session_id": record.get("session_id") or "",
        "cwd": record.get("cwd") or "",
        "title": record.get("title") or "",
        "mode": record.get("mode") or "auto",
        "created_at": float(record.get("created_at") or 0.0),
        "updated_at": float(record.get("updated_at") or 0.0),
        "turns": int(record.get("turns") or 0),
    }
