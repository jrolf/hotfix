"""Hyperlog sidecar: sample the Hotfix process tree and pack the record.

This process is started by path, in its own session, before the interface
opens. It imports only the standard library and the sibling ``platforms``
and ``probe`` modules, loaded from this folder. It does not import Hotfix.

The sample loop does only cheap work. Snapshots run on a worker thread.
The safety stop waits on neither. A slow ``lsof`` must not stall sampling
or the kill.
"""

import json
import os
import signal
import sys
import threading
import time
import traceback


HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    from hotfix_coder.hyperlog import platforms
except ImportError:
    import platforms


SAMPLE_S = 0.25
SLOW_SAMPLE_S = 1.0
SLOW_AFTER_S = 30 * 60
SERIES_CAP_BYTES = 50 * 1024 * 1024
JUMP_BYTES = 256 * 1024 * 1024
SNAPSHOT_THRESHOLDS = (1 * 1024 ** 3, 2 * 1024 ** 3)
MAX_DURATION_S = 2 * 60 * 60
STACK_WAIT_S = 0.3

HOTFIX_MARKERS = (
    "hotfix_coder",
    "hotfix_harness",
    "engine_host.py",
    "hyperlog/recorder.py",
    "hyperlog/probe.py",
)
TERMINAL_MARKERS = (
    "terminal",
    "iterm",
    "wezterm",
    "kitty",
    "alacritty",
    "windowsterminal",
    "cursor",
)


def utc_now():
    """Return an ISO-8601 UTC timestamp with milliseconds."""
    now = time.time()
    whole = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now))
    millis = int((now % 1) * 1000)
    return "%s.%03dZ" % (whole, millis)


def append_jsonl(path, row, sizes):
    """Append one JSON line unless ``path`` has already hit the series cap."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    current = sizes.get(path)
    if current is None:
        try:
            current = os.path.getsize(path)
        except OSError:
            current = 0
    if current >= SERIES_CAP_BYTES:
        if not sizes.get(path + ":capped"):
            sizes[path + ":capped"] = True
            marker = json.dumps({"time": utc_now(), "capped": True, "path": os.path.basename(path)}) + "\n"
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(marker)
                handle.flush()
                os.fsync(handle.fileno())
        return
    line = json.dumps(row, sort_keys=True, default=str) + "\n"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
    sizes[path] = current + len(line.encode("utf-8"))


def write_json(path, payload):
    """Write ``payload`` as indented JSON and fsync it."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, default=str)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def ceiling_bytes(ram_bytes, override_gb=None):
    """Return the safety ceiling in bytes.

    Default is ``min(3 GB, 25% of RAM)`` with a 1 GB floor. ``override_gb``
    of ``0`` disarms the stop. A positive override replaces the formula.
    """
    if override_gb is not None:
        try:
            value = float(override_gb)
        except (TypeError, ValueError):
            value = None
        else:
            if value <= 0:
                return 0
            return int(value * (1024 ** 3))
    ram = int(ram_bytes or 0)
    three = 3 * 1024 ** 3
    floor = 1 * 1024 ** 3
    if ram <= 0:
        return three
    quarter = int(ram * 0.25)
    chosen = three if three < quarter else quarter
    if chosen < floor:
        return floor
    return chosen


def classify_role(command, pid, watch_pid, recorder_pid):
    """Return the Hyperlog role for one process command line."""
    text = command or ""
    lowered = text.lower()
    if pid == recorder_pid or "hyperlog/recorder.py" in text or text.endswith("recorder.py"):
        return "recorder"
    if "engine_host.py" in text:
        return "engine_host"
    if pid == watch_pid:
        return "tui"
    if text.endswith("/hotfix") or text.endswith(" hotfix") or "/bin/hotfix" in text:
        return "tui"
    if "hotfix_coder" in text or text.strip() in ("hotfix", "hfx"):
        return "tui"
    for marker in TERMINAL_MARKERS:
        if marker in lowered:
            return "terminal"
    if "python" in lowered:
        return "python_other"
    return "tool_child"


def is_hotfix_command(command):
    """Return True when ``command`` looks like a Hotfix process.

    A directory named HOTFIX in the path is not enough. The 31 December
    machine launched Hotfix from a home folder, and this repository itself
    lives under a folder whose name contains that word.
    """
    text = command or ""
    lowered = text.lower()
    for marker in HOTFIX_MARKERS:
        if marker in lowered:
            return True
    base = os.path.basename(text.split()[0]) if text.split() else ""
    if base in ("hotfix", "hfx"):
        return True
    if text.strip() in ("hotfix", "hfx"):
        return True
    return False


def descendant_pids(rows, root_pid):
    """Return ``root_pid`` and every descendant pid found in ``rows``."""
    by_parent = {}
    for row in rows:
        by_parent.setdefault(row["ppid"], []).append(row["pid"])
    found = set()
    stack = [int(root_pid)]
    while stack:
        pid = stack.pop()
        if pid in found:
            continue
        found.add(pid)
        for child in by_parent.get(pid, []):
            if child != pid:
                stack.append(child)
    return found


def related_rows(rows, watch_pid, recorder_pid):
    """Return process rows that belong to this Hotfix launch or its terminal."""
    tree = descendant_pids(rows, watch_pid)
    # The recorder is a child of the watched pid, and ``ps`` is a child of the
    # recorder. Those sampler children are not Hotfix tools, and counting each
    # new ``ps`` as a child would snapshot on every table refresh.
    recorder_tree = descendant_pids(rows, recorder_pid)
    tree = tree - recorder_tree
    tree.add(int(watch_pid))
    related = []
    watch_ppid = 0
    for row in rows:
        if row["pid"] == watch_pid:
            watch_ppid = row["ppid"]
            break
    for row in rows:
        role = classify_role(row.get("command"), row["pid"], watch_pid, recorder_pid)
        keep = (
            row["pid"] in tree
            or row["pid"] == recorder_pid
            or is_hotfix_command(row.get("command"))
            or (watch_ppid and row["pid"] == watch_ppid)
        )
        if not keep:
            continue
        item = dict(row)
        item["role"] = role
        # The parent of the watched pid is the terminal or the launcher, even
        # when that parent is itself a Python process. Signaling it would kill
        # a caller that never installed the Hyperlog probe.
        if watch_ppid and row["pid"] == watch_ppid and role not in ("tui", "engine_host", "recorder"):
            item["role"] = "terminal"
        related.append(item)
    return related


def python_roles():
    """Return the roles whose memory counts toward the safety ceiling."""
    return ("tui", "engine_host", "python_other")


def trigger_reasons(previous, current, seen):
    """Return snapshot reasons raised by the newest sample.

    ``previous`` and ``current`` are dicts with ``footprint_bytes`` keyed by
    pid, plus ``children`` as a set of pids. ``seen`` is the set of reasons
    already snapshotted for threshold crossings.
    """
    reasons = []
    prev_map = previous.get("by_pid") or {}
    now_map = current.get("by_pid") or {}
    for pid, footprint in now_map.items():
        before = int((prev_map.get(pid) or {}).get("footprint_bytes") or 0)
        now = int(footprint.get("footprint_bytes") or 0)
        if before and now >= before + JUMP_BYTES:
            reasons.append("jump-%s-%s" % (pid, now))
        for threshold in SNAPSHOT_THRESHOLDS:
            key = "threshold-%s-%s" % (pid, threshold)
            if now >= threshold and key not in seen:
                reasons.append(key)
    new_children = set(current.get("children") or []) - set(previous.get("children") or [])
    if previous.get("children") is not None and new_children:
        reasons.append("child-%s" % sorted(new_children)[0])
    return reasons


def over_ceiling(samples, ceiling):
    """Return the offending sample when a pid or the Python sum crosses ``ceiling``."""
    if not ceiling:
        return None
    total = 0
    worst = None
    for sample in samples:
        if sample.get("role") not in python_roles():
            continue
        footprint = int(sample.get("footprint_bytes") or 0)
        total += footprint
        if footprint >= ceiling and (worst is None or footprint > worst.get("footprint_bytes", 0)):
            worst = sample
    if worst is not None:
        return worst
    if total >= ceiling and samples:
        python = [row for row in samples if row.get("role") in python_roles()]
        if python:
            python.sort(key=lambda row: int(row.get("footprint_bytes") or 0), reverse=True)
            return python[0]
    return None


class SessionTail:
    """Copy session event files from byte zero, including files created later."""

    def __init__(self, sessions_dir, dest_path, sizes):
        self.sessions_dir = sessions_dir
        self.dest_path = dest_path
        self.sizes = sizes
        self.offsets = {}
        self.touched = set()
        self.seen_user = False
        self.seen_reply = False
        self.prime()

    def prime(self):
        """Start existing session files at their current end.

        A file created after capture starts is absent here, so the first poll
        reads it from byte zero. Files that already existed are old chats.
        Copying those from byte zero would pull the whole history into the
        record.
        """
        if not self.sessions_dir or not os.path.isdir(self.sessions_dir):
            return
        for folder, _dirs, files in os.walk(self.sessions_dir):
            for name in files:
                if not name.endswith(".events.jsonl"):
                    continue
                path = os.path.join(folder, name)
                try:
                    self.offsets[path] = os.path.getsize(path)
                except OSError:
                    self.offsets[path] = 0

    def poll(self):
        """Copy any new session-event bytes and return newly seen event types."""
        found = []
        if not self.sessions_dir or not os.path.isdir(self.sessions_dir):
            return found
        for folder, _dirs, files in os.walk(self.sessions_dir):
            for name in files:
                if not name.endswith(".events.jsonl"):
                    continue
                path = os.path.join(folder, name)
                found.extend(self._read_new(path))
        return found

    def _read_new(self, path):
        """Read ``path`` from the last offset, starting at zero on first sight."""
        offset = self.offsets.get(path, 0)
        try:
            size = os.path.getsize(path)
        except OSError:
            return []
        if size < offset:
            offset = 0
        if size == offset:
            self.offsets[path] = offset
            return []
        events = []
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                handle.seek(offset)
                chunk = handle.read()
                self.offsets[path] = handle.tell()
                self.touched.add(path)
        except OSError:
            return []
        for line in chunk.splitlines():
            text = line.strip()
            if not text:
                continue
            try:
                event = json.loads(text)
            except ValueError:
                event = {"raw": text}
            row = {
                "time": utc_now(),
                "source": path,
                "event": event,
            }
            append_jsonl(self.dest_path, row, self.sizes)
            kind = event.get("type") if isinstance(event, dict) else ""
            if kind:
                events.append(kind)
            if kind == "hotfix_user_message":
                self.seen_user = True
            if kind == "hotfix_turn_result":
                self.seen_reply = True
        return events


class Recorder:
    """One Hyperlog capture for one Hotfix launch."""

    def __init__(self, record_dir, watch_pid, sessions_dir, home_dir, ceiling):
        self.record_dir = record_dir
        self.watch_pid = int(watch_pid)
        self.sessions_dir = sessions_dir
        self.home_dir = home_dir
        self.ceiling = int(ceiling or 0)
        self.started = time.monotonic()
        self.sizes = {}
        self.seen_reasons = set()
        self.previous = {"by_pid": {}, "children": None}
        self.known = {}
        self.last_table_s = 0
        self.stop_reason = "watch_pid_exited"
        self.safety = None
        self.watch_command = ""
        self.probe_lost = False
        self.snapshot_lock = threading.Lock()
        self.snapshot_busy = False
        self.tail = SessionTail(
            sessions_dir,
            os.path.join(record_dir, "session-events.jsonl"),
            self.sizes,
        )
        self.log_offsets = self._log_sizes()

    def path(self, name):
        """Return a path inside the record directory."""
        return os.path.join(self.record_dir, name)

    def log(self, message):
        """Append one line to ``recorder.log``."""
        line = "%s %s\n" % (utc_now(), message)
        with open(self.path("recorder.log"), "a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()

    def phase(self, name, **facts):
        """Write one phase row."""
        row = {"time": utc_now(), "mono_ms": platforms.monotonic_ms(self.started), "phase": name}
        row.update(facts)
        append_jsonl(self.path("phases.jsonl"), row, self.sizes)

    def _log_sizes(self):
        """Return current engine-host log sizes so pack can copy only the new slice."""
        sizes = {}
        folder = os.path.join(self.home_dir, "logs")
        if not os.path.isdir(folder):
            return sizes
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            try:
                sizes[path] = os.path.getsize(path)
            except OSError:
                continue
        return sizes

    def watch_alive(self):
        """Return True while the watched Hotfix pid still exists."""
        try:
            os.kill(self.watch_pid, 0)
        except OSError:
            return False
        return True

    def refresh_table(self):
        """Refresh the process table about once a second."""
        now = time.monotonic()
        if self.known and now - self.last_table_s < 1.0:
            return list(self.known.values())
        table = platforms.list_processes()
        self.last_table_s = now
        if not table.get("ok"):
            self.log("process table: %s" % table.get("error"))
            return list(self.known.values())
        rows = related_rows(table.get("processes") or [], self.watch_pid, os.getpid())
        fresh = {}
        for row in rows:
            fresh[row["pid"]] = row
        self.known = fresh
        return rows

    def sample_once(self):
        """Write one process sample and one machine-memory sample."""
        rows = self.refresh_table()
        samples = []
        by_pid = {}
        children = set()
        for row in rows:
            memory = platforms.memory_for_pid(row["pid"])
            resident = int(row.get("rss_bytes") or 0)
            footprint = resident
            source = "ps"
            threads = int(row.get("threads") or 0)
            if memory.get("ok"):
                resident = int(memory.get("resident_bytes") or resident)
                footprint = int(memory.get("footprint_bytes") or resident)
                source = memory.get("source") or source
                threads = int(memory.get("threads") or threads)
            sample = {
                "pid": row["pid"],
                "ppid": row.get("ppid") or 0,
                "pgid": row.get("pgid") or 0,
                "role": row.get("role") or "",
                "command": (row.get("command") or "")[:300],
                "resident_bytes": resident,
                "footprint_bytes": footprint,
                "cpu_percent": row.get("cpu_percent") or 0.0,
                "state": row.get("state") or "",
                "threads": threads,
                "memory_source": source,
            }
            samples.append(sample)
            by_pid[row["pid"]] = sample
            if row.get("role") == "tool_child":
                children.add(row["pid"])
        append_jsonl(self.path("processes.jsonl"), {
            "time": utc_now(),
            "mono_ms": platforms.monotonic_ms(self.started),
            "processes": samples,
        }, self.sizes)
        machine = platforms.machine_memory()
        append_jsonl(self.path("memory.jsonl"), {
            "time": utc_now(),
            "mono_ms": platforms.monotonic_ms(self.started),
            "machine": machine,
        }, self.sizes)
        current = {"by_pid": by_pid, "children": children}
        reasons = trigger_reasons(self.previous, current, self.seen_reasons)
        if self.previous.get("children") is None and by_pid:
            reasons.append("first-hotfix-pid")
        self.previous = current
        return samples, reasons, machine

    def request_stacks(self, samples):
        """Ask each Hotfix Python pid to dump stacks, then also dump current frames if needed."""
        if not hasattr(signal, "SIGUSR1"):
            return
        for sample in samples:
            if sample.get("role") not in ("tui", "engine_host"):
                continue
            # An older generation launched by exec never installs the probe.
            # SIGUSR1 would kill that process, so only signal a pid that said it is ready.
            ready = os.path.join(self.record_dir, "probe-ready-%s" % sample["pid"])
            if not os.path.isfile(ready):
                continue
            alive = os.path.join(self.record_dir, "probe-alive-%s" % sample["pid"])
            try:
                age = time.time() - os.path.getmtime(alive)
            except OSError:
                continue
            # ``os.execv`` keeps the pid and drops the probe thread. A stale
            # marker means ``SIGUSR1`` would kill a process that no longer
            # handles it.
            if age > 2.0:
                continue
            if sample.get("pid") == self.watch_pid:
                command = sample.get("command") or ""
                if not self.watch_command:
                    self.watch_command = command
                elif command != self.watch_command:
                    self.probe_lost = True
                if self.probe_lost:
                    continue
            try:
                os.kill(int(sample["pid"]), signal.SIGUSR1)
            except OSError:
                continue

    def write_snapshot(self, reason, samples):
        """Write one snapshot directory. Runs on the snapshot worker."""
        stamp = utc_now().replace(":", "").replace(".", "")
        dest = os.path.join(self.record_dir, "snapshots", "%s-%s" % (stamp, reason.replace("/", "_")))
        os.makedirs(dest, exist_ok=True)
        write_json(os.path.join(dest, "processes.json"), samples)
        tree_lines = []
        for sample in samples:
            tree_lines.append(
                "%s pid=%s ppid=%s footprint=%s resident=%s %s"
                % (
                    sample.get("role"),
                    sample.get("pid"),
                    sample.get("ppid"),
                    sample.get("footprint_bytes"),
                    sample.get("resident_bytes"),
                    sample.get("command"),
                )
            )
        with open(os.path.join(dest, "tree.txt"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(tree_lines) + "\n")
        self.request_stacks(samples)
        time.sleep(STACK_WAIT_S)
        for sample in samples:
            if sample.get("role") not in ("tui", "engine_host"):
                continue
            opened = platforms.open_files(sample["pid"])
            write_json(os.path.join(dest, "open-files-%s.json" % sample["pid"]), opened)
            cwd = platforms.process_cwd(sample["pid"])
            write_json(os.path.join(dest, "cwd-%s.json" % sample["pid"]), {"pid": sample["pid"], "cwd": cwd})
        append_jsonl(self.path("snapshots.jsonl"), {
            "time": utc_now(),
            "reason": reason,
            "path": dest,
        }, self.sizes)

    def enqueue_snapshot(self, reason, samples):
        """Start a snapshot on a worker thread unless one is already running."""
        if reason in self.seen_reasons and reason.startswith("threshold-"):
            return
        if len(self.seen_reasons) >= 40 and reason != "exit":
            return
        self.seen_reasons.add(reason)
        copied = [dict(row) for row in samples]

        def run():
            with self.snapshot_lock:
                self.snapshot_busy = True
                try:
                    self.write_snapshot(reason, copied)
                except Exception as exc:
                    self.log("snapshot %s failed: %s" % (reason, exc))
                finally:
                    self.snapshot_busy = False

        worker = threading.Thread(target=run, daemon=True)
        worker.start()

    def maybe_stop(self, samples):
        """Kill the offending Hotfix Python pid when the ceiling is crossed."""
        offender = over_ceiling(samples, self.ceiling)
        if offender is None:
            return False
        self.safety = {
            "pid": offender.get("pid"),
            "role": offender.get("role"),
            "footprint_bytes": offender.get("footprint_bytes"),
            "ceiling_bytes": self.ceiling,
            "time": utc_now(),
        }
        self.phase("safety_stop", **self.safety)
        self.log("safety stop pid %s footprint %s" % (offender.get("pid"), offender.get("footprint_bytes")))
        self.request_stacks(samples)
        time.sleep(STACK_WAIT_S)
        try:
            os.kill(int(offender["pid"]), signal.SIGKILL)
        except OSError as exc:
            self.log("safety kill failed: %s" % exc)
        self.stop_reason = "safety_stop"
        return True

    def copy_session_records(self):
        """Copy session JSON records that the tailed event files belong to."""
        dest = self.path("sessions")
        os.makedirs(dest, exist_ok=True)
        for path in self.tail.touched:
            record = path[:-len(".events.jsonl")] + ".json"
            if not os.path.isfile(record):
                continue
            target = os.path.join(dest, os.path.basename(record))
            try:
                with open(record, "r", encoding="utf-8", errors="replace") as src:
                    text = src.read()
                with open(target, "w", encoding="utf-8") as out:
                    out.write(text)
            except OSError:
                continue

    def copy_log_slices(self):
        """Copy the engine-host log bytes written during this record."""
        dest = self.path("engine-logs")
        os.makedirs(dest, exist_ok=True)
        folder = os.path.join(self.home_dir, "logs")
        if not os.path.isdir(folder):
            return
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            start = int(self.log_offsets.get(path) or 0)
            try:
                with open(path, "rb") as handle:
                    handle.seek(start)
                    data = handle.read()
            except OSError:
                continue
            if not data:
                continue
            with open(os.path.join(dest, name), "wb") as out:
                out.write(data)

    def run(self):
        """Sample until the watched pid exits, the ceiling fires, or time runs out."""
        os.makedirs(self.record_dir, exist_ok=True)
        os.makedirs(self.path("snapshots"), exist_ok=True)
        write_json(self.path("recorder.pid"), {"pid": os.getpid(), "watch_pid": self.watch_pid})
        self.phase("recorder_start", watch_pid=self.watch_pid, ceiling_bytes=self.ceiling)
        self.log("watching pid %s" % self.watch_pid)
        seen_user = False
        seen_reply = False
        while True:
            if time.monotonic() - self.started >= MAX_DURATION_S:
                self.stop_reason = "duration_cap"
                break
            if os.path.isfile(self.path("recorder.stop")):
                self.stop_reason = "stop_requested"
                break
            samples, reasons, _machine = self.sample_once()
            kinds = self.tail.poll()
            if "hotfix_user_message" in kinds and not seen_user:
                seen_user = True
                self.phase("user_message")
                reasons.append("user-message")
            if "hotfix_turn_result" in kinds and not seen_reply:
                seen_reply = True
                self.phase("turn_result")
                reasons.append("turn-result")
            if os.path.isfile(self.path("user.mark")):
                reasons.append("user-mark")
                try:
                    os.remove(self.path("user.mark"))
                except OSError:
                    pass
            for reason in reasons:
                self.enqueue_snapshot(reason, samples)
            if self.maybe_stop(samples):
                break
            if not self.watch_alive():
                self.stop_reason = "watch_pid_exited"
                break
            interval = SAMPLE_S
            if time.monotonic() - self.started >= SLOW_AFTER_S:
                interval = SLOW_SAMPLE_S
            time.sleep(interval)
        # One last sample after the watched process is gone, so the exit is on the series.
        samples, _reasons, _machine = self.sample_once()
        self.tail.poll()
        self.enqueue_snapshot("exit", samples)
        deadline = time.time() + 4
        while self.snapshot_busy and time.time() < deadline:
            time.sleep(0.05)
        self.copy_session_records()
        self.copy_log_slices()
        self.phase("recorder_stop", reason=self.stop_reason)
        write_json(self.path("stop.json"), {
            "reason": self.stop_reason,
            "safety": self.safety,
            "reply": self.tail.seen_reply,
            "user_message": self.tail.seen_user,
        })
        self.pack()

    def pack(self):
        """Pack the record. A pack failure leaves the raw directory in place."""
        try:
            from hotfix_coder.hyperlog import bundle
        except ImportError:
            import bundle
        try:
            zip_path = bundle.pack_record(self.record_dir, home_dir=self.home_dir)
            write_json(self.path("packed.json"), {"ok": True, "zip": zip_path})
            self.log("packed %s" % zip_path)
        except Exception as exc:
            write_json(self.path("packed.json"), {"ok": False, "error": str(exc)})
            self.log("pack failed: %s" % exc)
            self.log(traceback.format_exc())


def parse_args(argv):
    """Parse recorder arguments from ``argv``."""
    values = {
        "record": "",
        "watch_pid": 0,
        "sessions": "",
        "home": "",
        "ceiling_bytes": 0,
    }
    args = list(argv)
    index = 0
    while index < len(args):
        key = args[index]
        if key in ("--record", "--watch-pid", "--sessions", "--home", "--ceiling-bytes") and index + 1 < len(args):
            name = key[2:].replace("-", "_")
            values[name] = args[index + 1]
            index += 2
            continue
        index += 1
    values["watch_pid"] = int(values["watch_pid"] or 0)
    values["ceiling_bytes"] = int(values["ceiling_bytes"] or 0)
    return values


def main(argv=None):
    """Recorder entry point."""
    values = parse_args(sys.argv[1:] if argv is None else argv)
    if not values["record"] or not values["watch_pid"]:
        sys.stderr.write("recorder needs --record and --watch-pid\n")
        return 2
    recorder = Recorder(
        values["record"],
        values["watch_pid"],
        values["sessions"],
        values["home"],
        values["ceiling_bytes"],
    )
    recorder.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
