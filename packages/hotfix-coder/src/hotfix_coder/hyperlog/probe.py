"""In-process Hyperlog probes for the interface and the engine host.

The engine host loads this file by path, because that process must not
import ``hotfix_coder``. The module therefore uses only the standard
library and talks to the record directory named by ``HOTFIX_HYPERLOG_DIR``.

``faulthandler`` dumps every Python thread on ``SIGUSR1``. The handler runs
in C, so it still answers while a worker is stuck in a file read. The audit
hook records ``open``, process starts, and outbound connects. It stores
paths and argv, never file bytes.
"""

import faulthandler
import json
import os
import sys
import threading
import time


DISTINCT_PATH_LIMIT = 20000
AUDIT_EVENTS = ("open", "subprocess.Popen", "os.system", "socket.connect")

_LOCK = threading.Lock()
_LOCAL = threading.local()
_STATE = {
    "installed": False,
    "role": "",
    "record_dir": "",
    "stacks": None,
    "seen_paths": set(),
    "dir_counts": {},
    "audit_capped": False,
}


def utc_now():
    """Return an ISO-8601 UTC timestamp with milliseconds."""
    now = time.time()
    whole = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now))
    millis = int((now % 1) * 1000)
    return "%s.%03dZ" % (whole, millis)


def append_jsonl(path, row):
    """Append one JSON object and flush it to disk immediately."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    line = json.dumps(row, sort_keys=True, default=str) + "\n"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def record_dir():
    """Return the active record directory, or ``""`` when Hyperlog is off."""
    return os.environ.get("HOTFIX_HYPERLOG_DIR") or _STATE["record_dir"]


def mark(name, **facts):
    """Write one Hyperlog mark. A no-op when recording is off.

    Marks are the protocol timeline: ``submit`` left the interface, the host
    entered ``_answer``, a turn result came back. They are facts, not analysis.
    """
    folder = record_dir()
    if not folder:
        return
    row = {
        "time": utc_now(),
        "mono_ms": int(time.monotonic() * 1000),
        "pid": os.getpid(),
        "role": _STATE["role"] or os.environ.get("HOTFIX_HYPERLOG_ROLE") or "",
        "name": str(name),
    }
    for key, value in facts.items():
        row[str(key)] = value
    try:
        append_jsonl(os.path.join(folder, "marks.jsonl"), row)
    except OSError:
        # A mark must never break the turn that produced it.
        pass


def _audit(event, args):
    """Record one audit event. Never raise: a hook that throws breaks the caller.

    Writing the audit line opens a file, and that open fires this hook again.
    The thread-local guard drops the nested call so the first open cannot
    deadlock on ``_LOCK``.
    """
    if getattr(_LOCAL, "busy", False):
        return
    if event not in AUDIT_EVENTS:
        return
    folder = record_dir()
    if not folder:
        return
    _LOCAL.busy = True
    try:
        row = _audit_row(event, args)
        if row is None:
            return
        path = os.path.join(folder, "audit-%s.jsonl" % os.getpid())
        append_jsonl(path, row)
    except Exception:
        return
    finally:
        _LOCAL.busy = False


def _audit_row(event, args):
    """Return the audit record for ``event``, or ``None`` when it is skipped."""
    path = ""
    detail = ""
    if event == "open":
        path = str(args[0]) if args else ""
        mode = str(args[1]) if len(args) > 1 else ""
        detail = mode
    elif event == "subprocess.Popen":
        executable = args[0] if args else ""
        argv = args[1] if len(args) > 1 else ""
        path = str(executable)
        detail = _short_argv(argv)
    elif event == "os.system":
        detail = str(args[0]) if args else ""
        path = detail
    elif event == "socket.connect":
        detail = str(args[1]) if len(args) > 1 else str(args)
        path = detail
    if not path and not detail:
        return None
    with _LOCK:
        if path and path in _STATE["seen_paths"]:
            # Still record repeats of a path after the distinct-path cap, as
            # counts, so a walk that reopens files stays visible without
            # writing one line per reopen forever.
            if _STATE["audit_capped"]:
                folder = os.path.dirname(path) or path
                _STATE["dir_counts"][folder] = _STATE["dir_counts"].get(folder, 0) + 1
                return None
        elif path:
            if len(_STATE["seen_paths"]) >= DISTINCT_PATH_LIMIT:
                _STATE["audit_capped"] = True
                folder = os.path.dirname(path) or path
                _STATE["dir_counts"][folder] = _STATE["dir_counts"].get(folder, 0) + 1
                _flush_dir_counts_locked()
                return None
            _STATE["seen_paths"].add(path)
    return {
        "time": utc_now(),
        "pid": os.getpid(),
        "role": _STATE["role"],
        "thread": threading.current_thread().name,
        "event": event,
        "path": path,
        "detail": detail,
    }


def _short_argv(argv):
    """Return a short argv string. Secrets are redacted later, at pack time."""
    if isinstance(argv, (list, tuple)):
        parts = [str(item) for item in argv[:12]]
        text = " ".join(parts)
    else:
        text = str(argv or "")
    if len(text) > 500:
        return text[:500] + "..."
    return text


def _flush_dir_counts_locked():
    """Write the per-directory overflow counts. The caller holds ``_LOCK``."""
    folder = record_dir()
    if not folder or not _STATE["dir_counts"]:
        return
    path = os.path.join(folder, "audit-dir-counts-%s.json" % os.getpid())
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(_STATE["dir_counts"], handle, indent=2, sort_keys=True)
            handle.write("\n")
    except OSError:
        pass


def install(role=""):
    """Install crash dumps, the stack signal, and the audit hook.

    Safe to call twice. Returns True when the probe is active.
    """
    folder = record_dir()
    if not folder:
        return False
    with _LOCK:
        if _STATE["installed"]:
            return True
        _STATE["record_dir"] = folder
        _STATE["role"] = str(role or os.environ.get("HOTFIX_HYPERLOG_ROLE") or "")
        os.makedirs(folder, exist_ok=True)
        crash_path = os.path.join(folder, "crash-%s-%s.txt" % (_STATE["role"] or "python", os.getpid()))
        try:
            crash_file = open(crash_path, "a", encoding="utf-8")
            faulthandler.enable(file=crash_file, all_threads=True)
        except OSError:
            faulthandler.enable(all_threads=True)
        stack_path = os.path.join(
            folder,
            "python-stacks-%s-%s.txt" % (_STATE["role"] or "python", os.getpid()),
        )
        try:
            stack_file = open(stack_path, "a", encoding="utf-8")
            _STATE["stacks"] = stack_file
            if hasattr(faulthandler, "register") and hasattr(__import__("signal"), "SIGUSR1"):
                import signal

                faulthandler.register(signal.SIGUSR1, file=stack_file, all_threads=True, chain=False)
        except (OSError, ValueError, AttributeError):
            pass
        _STATE["installed"] = True
    # The hook is installed after the lock is released. The first audited open
    # would otherwise wait on ``_LOCK`` while ``install`` still held it.
    sys.addaudithook(_audit)
    ready = os.path.join(folder, "probe-ready-%s" % os.getpid())
    try:
        with open(ready, "w", encoding="utf-8") as handle:
            handle.write(_STATE["role"] + "\n")
    except OSError:
        pass
    alive = os.path.join(folder, "probe-alive-%s" % os.getpid())

    def beat():
        """Refresh the alive marker so the recorder knows this pid still has the probe.

        ``os.execv`` keeps the pid and drops this thread. The marker then goes
        stale, and the recorder stops sending ``SIGUSR1``.
        """
        while True:
            try:
                with open(alive, "w", encoding="utf-8") as handle:
                    handle.write(str(time.time()) + "\n")
            except OSError:
                return
            time.sleep(0.5)

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    mark("probe_installed", role=_STATE["role"])
    return True


