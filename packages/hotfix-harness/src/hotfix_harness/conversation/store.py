"""Durable session records under ``<HOTFIX_HOME>/sessions/<workspace key>/<session id>.json``.

One record is one conversation. It carries the full ThoughtFlow ``MEMORY`` JSON payload,
so tool calls, control records, and a pending ``ask_user`` suspension all survive a
restart, plus a little metadata for listings:

```text
record = format + session_id + cwd + title + mode + created_at + updated_at + turns + memory
```

Beside the record, a session keeps an append-only event log
(``<session id>.events.jsonl``). One line is one event the session emitted, stamped with
a 16-character ThoughtFlow ``EventStamp``: the stamp sorts by wall-clock time, so the log
is chronological without parsing timestamps, and naming one stamp is enough for a person
or another agent to jump to that exact moment in that exact conversation::

    {"event_id": "m4Xk2bQ9fAe1zR7k", "type": "hotfix_turn_result", "local_time": "...", ...}

The workspace key is the folder name plus a short hash of the absolute workspace path,
so sessions from different repositories never mix and the folder stays readable.
Session writes are atomic (temp file then rename) so a crash never leaves half a session;
event appends are line-buffered, so a crash loses at most the line being written.
"""

import hashlib
import json
import os
import time

from thoughtflow import MEMORY

try:  # ThoughtFlow has carried ``EventStamp`` since 0.3; an older copy must not break a turn.
    from thoughtflow import EventStamp
except ImportError:  # pragma: no cover - only on a ThoughtFlow older than the pin
    EventStamp = None

from hotfix_harness.config import hotfix_home

tfc_home = hotfix_home

RECORD_FORMAT = "tfc-session/1"
METADATA_EXPORT_FORMAT = "hotfix-export/1"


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
    """Return a 16-character session id from the same stamp used for trace events.

    The stamp sorts by wall-clock time as a plain string. Older dated ids such as
    ``20261203-142501-ab12cd`` keep loading because records are found by file name.
    """
    return new_event_stamp({"kind": "session"})


def _workspace_dir(sessions_dir, cwd):
    return os.path.join(sessions_dir, workspace_key(cwd))


def _record_path(sessions_dir, cwd, session_id):
    safe_id = os.path.basename(str(session_id))
    return os.path.join(_workspace_dir(sessions_dir, cwd), "%s.json" % safe_id)


def session_record_path(sessions_dir, cwd, session_id):
    """Return the public name for a session record's path (``_record_path``).

    Kept as a thin alias so callers outside this module (the engine's export bundle, the
    interface's Settings readout) refer to a documented name instead of a private helper.
    """
    return _record_path(sessions_dir, cwd, session_id)


def save_session(sessions_dir, cwd, session_id, memory, title="", mode="auto", turns=0, created_at=None, name=None):
    """Write one session record atomically and return its metadata (without memory).

    ``memory`` is the live ThoughtFlow ``MEMORY``; it is stored as the parsed object of
    ``memory.to_json()`` so the file is plain, diffable JSON. ``name`` is the person's
    label, up to 60 characters. ``None`` keeps the name already on disk, so a turn save
    cannot wipe a rename.
    """
    folder = _workspace_dir(sessions_dir, cwd)
    os.makedirs(folder, exist_ok=True)
    now = time.time()
    if name is None:
        name = _existing_name(sessions_dir, cwd, session_id)
    record = {
        "format": RECORD_FORMAT,
        "session_id": str(session_id),
        "cwd": os.path.abspath(cwd),
        "title": str(title or ""),
        "name": _clean_name(name),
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


def _clean_name(name):
    """Return ``name`` stripped and cut to 60 characters."""
    return str(name or "").strip()[:60]


def _existing_name(sessions_dir, cwd, session_id):
    """Return the name already saved for ``session_id``, or ``""``."""
    path = _record_path(sessions_dir, cwd, session_id)
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        return ""
    return record.get("name") or ""


def resolve_session_ref(sessions, ref):
    """Resolve ``ref`` to one session id, or describe why it cannot.

    ``ref`` may be a name, an id, or a unique prefix of either. Returns
    ``{"session_id": id}``, ``{"ambiguous": [rows]}``, or ``{"missing": True}``.
    """
    needle = str(ref or "").strip()
    rows = list(sessions or [])
    if not needle:
        return {"missing": True}
    exact = []
    prefix = []
    lowered = needle.lower()
    for row in rows:
        sid = str(row.get("session_id") or "")
        name = str(row.get("name") or "")
        if sid == needle or (name and name.lower() == lowered):
            exact.append(row)
        elif sid.startswith(needle) or (name and name.lower().startswith(lowered)):
            prefix.append(row)
    hits = exact or prefix
    if len(hits) == 1:
        return {"session_id": hits[0]["session_id"]}
    if len(hits) > 1:
        return {"ambiguous": hits}
    return {"missing": True}


def _summary(record):
    """Return the listing view of a record: everything except the memory payload."""
    return {
        "session_id": record.get("session_id") or "",
        "cwd": record.get("cwd") or "",
        "title": record.get("title") or "",
        "name": record.get("name") or "",
        "mode": record.get("mode") or "auto",
        "created_at": float(record.get("created_at") or 0.0),
        "updated_at": float(record.get("updated_at") or 0.0),
        "turns": int(record.get("turns") or 0),
    }


# --------------------------------------------------------------------- event log
#
# The session record answers "what did we say". The event log answers "what happened":
# every tool call, delegation, thinking burst, plan, and turn result, in order, each
# carrying the 16-character stamp a person can quote to another agent. It is separate
# from the record on purpose, because the record is rewritten as a whole after every
# turn while the log only ever grows. Appending can never corrupt a saved conversation.

def events_log_path(sessions_dir, cwd, session_id):
    """Return the append-only event log path for one session beside its record.

    Example::

        events_log_path("~/.hotfix/sessions", "/code/calc", "20261210-173925-ab12cd")
        "~/.hotfix/sessions/calc-3f9a1c2b7d10/20261210-173925-ab12cd.events.jsonl"
    """
    safe_id = os.path.basename(str(session_id))
    return os.path.join(_workspace_dir(sessions_dir, cwd), "%s.events.jsonl" % safe_id)


def local_time(when=None):
    """Return ``when`` (a Unix timestamp, default now) as ``YYYY-MM-DD HH:MM:SS`` local time."""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() if when is None else float(when)))


def new_event_stamp(doc=None):
    """Return a fresh 16-character ThoughtFlow ``EventStamp``.

    The stamp is ``time_code + doc_code + rando_code``: the leading eight characters encode
    the wall clock scaled by ten thousand, so stamps more than a tenth of a millisecond
    apart compare chronologically as plain strings. Two stamps raised inside the same tenth
    of a millisecond share that prefix and then order by their hash, which is why the log
    also carries ``ts``: the float is the authority on sub-tick order, the stamp is the
    identity a person quotes.

    Falls back to a timestamp-shaped string only when ThoughtFlow is too old to have
    ``EventStamp``, so a stamp is always a non-empty 16-character string.
    """
    if EventStamp is None:  # pragma: no cover - only on an old ThoughtFlow
        return ("%014x" % int(time.time() * 10000))[:16].ljust(16, "0")
    return str(EventStamp.stamp(doc if doc is not None else {}))


def stamp_event(event, session_id="", turn_index=None):
    """Return a copy of ``event`` carrying the identity fields the log and UI both show.

    Added keys, never replacements: ``event_id`` (the 16-character stamp, which doubles
    as the quote-able handle), ``ts`` (float Unix time, the authority on exact order),
    ``local_time`` (the human string every timestamp in the interface prints), and when
    known ``session_id`` and ``turn_index``. A caller that already stamped an event keeps
    its stamp, so a re-dispatched event (the legacy ``tfc_*`` mirror) cannot fork identity.
    """
    stamped = dict(event)
    if not stamped.get("event_id"):
        stamped["event_id"] = new_event_stamp({
            "type": event.get("type"),
            "session_id": str(session_id or ""),
            "turn": turn_index,
        })
    if "ts" not in stamped:
        stamped["ts"] = time.time()
    if not stamped.get("local_time"):
        stamped["local_time"] = local_time(stamped["ts"])
    if session_id and not stamped.get("session_id"):
        stamped["session_id"] = str(session_id)
    if turn_index is not None and "turn_index" not in stamped:
        stamped["turn_index"] = int(turn_index)
    return stamped


def append_events(sessions_dir, cwd, session_id, events):
    """Append ``events`` to the session's event log and return the path written.

    One line per event, written in a single ``write`` call so two threads appending
    cannot interleave halves of a line. An unwritable folder or a non-serializable value
    is the caller's problem, deliberately: silently dropping a log line would make the
    log look complete when it is not. Returns ``None`` when no persistence is configured.
    """
    if not sessions_dir or not events:
        return None
    path = events_log_path(sessions_dir, cwd, session_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = "".join(json.dumps(dict(event), sort_keys=True) + "\n" for event in events)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(payload)
    return path


def load_events(sessions_dir, cwd, session_id, limit=None):
    """Return the session's logged events oldest first, skipping unreadable lines.

    A partially written last line (a crash mid-append) is dropped rather than raised, so
    the log stays a usable debugging surface even after an unclean exit. ``limit`` keeps
    only the newest entries, which is what the log viewer wants for a long session.
    """
    path = events_log_path(sessions_dir, cwd, session_id)
    if not os.path.isfile(path):
        return []
    found = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                found.append(json.loads(line))
            except ValueError:
                continue
    if limit is not None and limit >= 0:
        return found[-int(limit):]
    return found


# Keys whose values are credentials. Matched on the whole key or as a suffix, because the
# export bundle is meant to be pasted into another agent or a bug report and a secret must
# never ride along just because a provider chose an unexpected spelling. The suffix form
# catches ``OPENROUTER_API_KEY`` and ``openrouterApiKey``; the explicit exclusions below
# keep counters such as ``prompt_tokens`` out of it.
_SECRET_KEY_SUFFIXES = ("api_key", "apikey", "secret", "password", "passwd", "credential", "_key", "token")
_SECRET_KEY_EXACT = frozenset((
    "key", "token", "api_key", "apikey", "secret", "password", "authorization", "auth",
))
_SECRET_KEY_EXEMPT = frozenset((
    "prompt_tokens", "prompt_tokens_est", "cap_tokens", "max_tokens", "completion_tokens",
    "total_tokens", "token_count", "tokens_used", "key_count", "keys",
))
_SECRET_VALUE_PREFIXES = ("sk-or-", "sk-ant-", "sk-proj-", "ghp_", "gho_", "jina_", "bsa", "hfx_key_")


def _looks_secret(key, value):
    """Return True when ``key`` names a credential or ``value`` looks like one.

    Case- and separator-insensitive, so ``OPENROUTER_API_KEY``, ``openrouter_api_key``,
    and ``apiKey`` all count. Anything in ``_SECRET_KEY_EXEMPT`` is a metric counter, not
    a credential, and stays readable in the export.
    """
    lowered = str(key or "").strip().lower().replace("-", "_")
    if lowered in _SECRET_KEY_EXEMPT:
        return False
    if lowered in _SECRET_KEY_EXACT:
        return True
    for suffix in _SECRET_KEY_SUFFIXES:
        if lowered.endswith(suffix):
            return True
    if isinstance(value, str):
        head = value.strip().lower()
        for prefix in _SECRET_VALUE_PREFIXES:
            if head.startswith(prefix):
                return True
    return False


def redact_secrets(value, depth=0):
    """Return ``value`` with credential-shaped entries replaced by ``"[redacted]"``.

    Walks dicts and lists. Used only by exports, never for the live session, so a person
    can hand the bundle to someone else without reading every config line first. The
    depth cap keeps a pathological self-referencing structure from recursing forever.
    """
    if depth > 12:
        return "[depth limit]"
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if _looks_secret(key, item):
                out[key] = "[redacted]"
                continue
            out[key] = redact_secrets(item, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item, depth + 1) for item in value]
    return value


def _read_events_file(path):
    """Read all valid JSON lines from ``path`` without raising on a partial trailing line."""
    if not path or not os.path.isfile(path):
        return []
    found = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    found.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return found


def _match_trace_id(events, needle):
    """Return ``(event, ambiguous_ids)`` for ``needle`` within one log's ``events``.

    Event ids are case-sensitive stamps whose first eight characters encode the clock,
    so events raised close together share a long prefix and can differ only in letter
    case (``56SLfAbA...`` and ``56SLfAba...``). Matching therefore climbs a ladder and
    stops at the first rung that names exactly one id:

    1. the exact id;
    2. the exact id ignoring case;
    3. ids that start with ``needle`` (at least four characters);
    4. the same, ignoring case.

    A rung that names two or more distinct ids returns them as ``ambiguous_ids`` so the
    caller can ask for more characters; it never returns whichever came first. A log can
    repeat one id (the legacy ``tfc_*`` mirror reuses the stamp), so ids are compared
    distinct and the first event carrying the winning id is returned.
    """
    first_event_by_id = {}
    for ev in events:
        eid = str(ev.get("event_id") or "")
        if eid and eid not in first_event_by_id:
            first_event_by_id[eid] = ev

    needle_lower = needle.lower()
    rungs = [
        lambda eid: eid == needle,
        lambda eid: eid.lower() == needle_lower,
    ]
    if len(needle) >= 4:
        rungs.append(lambda eid: eid.startswith(needle))
        rungs.append(lambda eid: eid.lower().startswith(needle_lower))

    for rung in rungs:
        hits = [eid for eid in first_event_by_id if rung(eid)]
        if len(hits) == 1:
            return first_event_by_id[hits[0]], []
        if len(hits) > 1:
            return None, hits
    return None, []


def find_trace(sessions_dir, trace_id, current_session_id=None, cwd=None, max_files=50):
    """Locate ``trace_id`` across bounded session ``.events.jsonl`` logs and return turn context.

    Searches the active session's event log first (when ``current_session_id`` and ``cwd``
    are supplied), then scans up to ``max_files`` most-recent ``.events.jsonl`` files under
    ``sessions_dir``. Matching is described in ``_match_trace_id``: a quoted prefix
    resolves only when it names exactly one event, and an ambiguous one comes back as
    ``{"found": False, "ambiguous": True, "candidates": [...]}`` rather than a guess.
    All returned payloads are passed through ``redact_secrets``.
    """
    needle = str(trace_id or "").strip()
    if not needle:
        return {"found": False, "error": "trace_id is required."}
    if not sessions_dir or not os.path.isdir(sessions_dir):
        return {"found": False, "error": "No sessions directory is available."}

    candidates = []
    seen = set()
    if current_session_id and cwd:
        active_path = events_log_path(sessions_dir, cwd, current_session_id)
        if os.path.isfile(active_path):
            candidates.append(active_path)
            seen.add(os.path.abspath(active_path))

    discovered = []
    for root, _dirs, files in os.walk(sessions_dir):
        for fname in files:
            if not fname.endswith(".events.jsonl"):
                continue
            full = os.path.abspath(os.path.join(root, fname))
            if full in seen:
                continue
            try:
                mtime = os.path.getmtime(full)
            except OSError:
                mtime = 0.0
            discovered.append((mtime, full))
    discovered.sort(key=lambda item: item[0], reverse=True)
    for _mtime, full in discovered[: max(1, int(max_files))]:
        candidates.append(full)

    for path in candidates:
        events = _read_events_file(path)
        matched, ambiguous_ids = _match_trace_id(events, needle)
        if ambiguous_ids:
            return {
                "found": False,
                "ambiguous": True,
                "trace_id": needle,
                "candidates": ambiguous_ids,
                "log_path": path,
                "error": "Trace ID %r matches %d events; quote more characters." % (needle, len(ambiguous_ids)),
            }
        if matched is not None:
            turn_idx = matched.get("turn_index")
            turn_events = [
                ev for ev in events
                if turn_idx is not None and ev.get("turn_index") == turn_idx
            ]
            return {
                "found": True,
                "trace_id": str(matched.get("event_id") or needle),
                "session_id": str(matched.get("session_id") or ""),
                "turn_index": turn_idx,
                "log_path": path,
                "event": redact_secrets(matched),
                "turn_events": redact_secrets(turn_events),
            }

    return {
        "found": False,
        "trace_id": needle,
        "searched_files": len(candidates),
        "error": "Trace ID %r not found in the %d most recent session event logs." % (needle, len(candidates)),
    }
