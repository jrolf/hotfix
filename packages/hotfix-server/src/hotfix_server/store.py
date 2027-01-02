"""Files under the Hotfix server home.

Everything the server remembers is JSON under ``<HOTFIX_HOME>/server/``. Writes
are atomic: a temporary file, then a rename, so a reader sees the old file or
the new one. This module imports only the standard library. The home-path rule
is copied from ``hotfix_harness.config.hotfix_home`` because importing any
``hotfix_harness`` module loads the agent loop, ThoughtFlow, and NumPy, which
would break the idle memory budget. ``routines/tick.py`` duplicates the same
rule for the same reason.
"""

from datetime import datetime
import json
import os
import tempfile


def hotfix_home(env=None):
    """Return the Hotfix home as an absolute path.

    The rule is ``$HOTFIX_HOME``, else ``$TFC_HOME``, else ``~/.hotfix``. It is
    duplicated here so the server can find its files without importing Hotfix.

    Example: ``hotfix_home({"HOTFIX_HOME": "/tmp/h"})`` returns ``/tmp/h``.
    """
    source = env if env is not None else os.environ
    configured = source.get("HOTFIX_HOME") or source.get("TFC_HOME")
    if configured:
        return os.path.abspath(os.path.expanduser(configured))
    # The harness leaves the default un-absolutized. Matching that keeps the
    # two home functions equal, which the coder seam test checks.
    return os.path.expanduser("~/.hotfix")


def server_home(home_dir=None):
    """Return ``<HOTFIX_HOME>/server``, the folder that holds every server file."""
    if home_dir is None:
        home_dir = hotfix_home()
    return os.path.join(home_dir, "server")


def read_json(path, default=None):
    """Return the JSON in ``path``, or ``default`` when it is missing or unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    """Write ``value`` so a reader sees the old file or the new one, never half of either."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    handle_no, temp_path = tempfile.mkstemp(prefix=".tmp-", dir=folder or None)
    try:
        with os.fdopen(handle_no, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temp_path, path)
    except BaseException:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


def append_line(path, record):
    """Append one JSON object as a single line. Creates the parent folder if needed."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    line = json.dumps(record, sort_keys=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)
        handle.write("\n")


def read_lines(path, limit=None):
    """Return JSON records from ``path``, skipping unreadable lines.

    When ``limit`` is given, only the last ``limit`` readable records are kept.
    A missing file returns an empty list.
    """
    records = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for raw in handle:
                text = raw.strip()
                if not text:
                    continue
                try:
                    records.append(json.loads(text))
                except ValueError:
                    # A half-written line after a crash is skipped, not fatal.
                    continue
    except OSError:
        return []
    if limit is None:
        return records
    if limit <= 0:
        return []
    return records[-limit:]


def rotate(path, max_bytes, keep):
    """Rotate ``path`` when it is larger than ``max_bytes``, keeping ``keep`` old files.

    ``core.log`` becomes ``core.log.1``, then ``core.log.2``, up to ``keep``.
    A missing file is left alone.
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return
    if size <= max_bytes:
        return
    keep = int(keep)
    if keep < 1:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    oldest = "%s.%s" % (path, keep)
    if os.path.exists(oldest):
        os.remove(oldest)
    index = keep - 1
    while index >= 1:
        source = "%s.%s" % (path, index)
        target = "%s.%s" % (path, index + 1)
        if os.path.exists(source):
            os.replace(source, target)
        index -= 1
    os.replace(path, "%s.1" % path)


def stamp(now=None):
    """Return a local ISO time with its UTC offset, to the second.

    ``now`` may be a ``datetime``, a unix timestamp, or ``None`` for the clock.
    """
    if now is None:
        moment = datetime.now()
    elif isinstance(now, datetime):
        moment = now
    else:
        moment = datetime.fromtimestamp(float(now))
    moment = moment.astimezone()
    return moment.isoformat(timespec="seconds")


def read_secret(name, home_dir=None):
    """Return the value of ``name`` from ``<home>/secrets.json``, or ``""``.

    This is a read-only look at the file Hotfix Coder writes. The server never
    writes a secret. A missing or unreadable file returns ``""``.
    """
    if home_dir is None:
        home_dir = hotfix_home()
    path = os.path.join(home_dir, "secrets.json")
    data = read_json(path, default={})
    if not isinstance(data, dict):
        return ""
    value = data.get(name)
    if value is None:
        return ""
    return str(value)


def log_event(kind, detail, home_dir=None):
    """Append ``{"ts", "kind", ...detail}`` to ``events.jsonl`` under the server home."""
    record = {"ts": stamp(), "kind": kind}
    if isinstance(detail, dict):
        for key, value in detail.items():
            if key in ("ts", "kind"):
                continue
            record[key] = value
    path = os.path.join(server_home(home_dir), "events.jsonl")
    append_line(path, record)
    return record
