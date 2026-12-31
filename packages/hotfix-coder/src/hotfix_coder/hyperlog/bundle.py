"""Pack a Hyperlog record, redact it, and run the ``hotfix hyperlog`` commands.

Packing is fail-closed. Known secret values are replaced in every text file,
structured JSON is scrubbed, and the finished zip is scanned again. If a
known secret is still present, the zip is not written.

This module uses the standard library only, so the recorder can pack after
the interface has already exited.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile


_KEY_RE = re.compile(r"(sk-or-|sk-ant-|sk-proj-|ghp_|gho_|jina_)[A-Za-z0-9_\-]{8,}")


FORMAT = "hotfix-hyperlog/1"
KEEP_RECORDS = 10
SECRET_NAME_MARKERS = ("API_KEY", "SECRET", "TOKEN", "PASSWORD", "PASSWD", "PRIVATE_KEY", "AUTH_KEY", "BEARER")


def utc_stamp():
    """Return a compact UTC stamp for archive names."""
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime())


def hyperlog_root(home_dir):
    """Return ``<home>/hyperlog``."""
    return os.path.join(home_dir, "hyperlog")


def read_json(path, default=None):
    """Return JSON from ``path``, or ``default`` when it cannot be read."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def write_json(path, payload):
    """Write ``payload`` as indented JSON."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, default=str)
        handle.write("\n")


def read_jsonl(path):
    """Return the JSON objects in ``path``, skipping bad lines."""
    rows = []
    if not os.path.isfile(path):
        return rows
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    rows.append(json.loads(text))
                except ValueError:
                    continue
    except OSError:
        return rows
    return rows


def secret_values(home_dir, environ=None):
    """Return secret strings that must not appear in a packed bundle.

    Values come from ``secrets.json`` and from environment variables whose
    names look like credentials. Names are not secrets. Short values are
    ignored so a one-letter setting cannot redact ordinary text.
    """
    found = []
    path = os.path.join(home_dir, "secrets.json")
    data = read_json(path, default={})
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, str) and len(value) >= 8:
                found.append(value)
    source = environ if environ is not None else os.environ
    for key, value in source.items():
        upper = str(key).upper()
        if not any(upper.endswith(marker) or marker in upper for marker in SECRET_NAME_MARKERS):
            continue
        if isinstance(value, str) and len(value) >= 8:
            found.append(value)
    unique = []
    seen = set()
    for value in found:
        if value not in seen:
            seen.add(value)
            unique.append(value)
    unique.sort(key=len, reverse=True)
    return unique


def redact_text(text, secrets):
    """Replace every known secret in ``text`` with ``[redacted]``."""
    scrubbed = str(text)
    for secret in secrets:
        if secret and secret in scrubbed:
            scrubbed = scrubbed.replace(secret, "[redacted]")
    scrubbed = _KEY_RE.sub("[redacted]", scrubbed)
    return scrubbed


def redact_secrets(value, depth=0):
    """Return ``value`` with credential-shaped keys replaced by ``[redacted]``."""
    if depth > 12:
        return "[depth limit]"
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            lowered = str(key).lower().replace("-", "_")
            if lowered in ("prompt_tokens", "completion_tokens", "total_tokens", "max_tokens"):
                out[key] = redact_secrets(item, depth + 1)
                continue
            if lowered.endswith(("api_key", "apikey", "secret", "password", "token", "_key")) or lowered in (
                "key", "token", "authorization", "auth",
            ):
                out[key] = "[redacted]"
                continue
            out[key] = redact_secrets(item, depth + 1)
        return out
    if isinstance(value, list):
        return [redact_secrets(item, depth + 1) for item in value]
    return value


def analyze_record(record_dir):
    """Return computed facts from the process and session series.

    These are summaries, not a root-cause claim.
    """
    samples = read_jsonl(os.path.join(record_dir, "processes.jsonl"))
    events = read_jsonl(os.path.join(record_dir, "session-events.jsonl"))
    stop = read_json(os.path.join(record_dir, "stop.json"), default={}) or {}
    peaks = {}
    first_send = None
    reply = False
    for row in events:
        event = row.get("event") if isinstance(row, dict) else {}
        if not isinstance(event, dict):
            continue
        if event.get("type") == "hotfix_user_message" and first_send is None:
            first_send = row.get("time")
        if event.get("type") == "hotfix_turn_result":
            reply = True
    send_footprint = {}
    for row in samples:
        stamp = row.get("time")
        for proc in row.get("processes") or []:
            pid = proc.get("pid")
            role = proc.get("role") or ""
            footprint = int(proc.get("footprint_bytes") or 0)
            resident = int(proc.get("resident_bytes") or 0)
            peak = peaks.get(pid)
            if peak is None:
                peaks[pid] = {
                    "pid": pid,
                    "role": role,
                    "command": proc.get("command") or "",
                    "peak_footprint_bytes": footprint,
                    "peak_resident_bytes": resident,
                    "peak_time": stamp,
                    "min_resident_bytes": resident,
                }
            else:
                if footprint > peak["peak_footprint_bytes"]:
                    peak["peak_footprint_bytes"] = footprint
                    peak["peak_time"] = stamp
                if resident > peak["peak_resident_bytes"]:
                    peak["peak_resident_bytes"] = resident
                if resident < peak["min_resident_bytes"]:
                    peak["min_resident_bytes"] = resident
            if first_send and stamp and stamp <= first_send:
                send_footprint[pid] = footprint
    growth = []
    divergence = []
    for pid, peak in peaks.items():
        start = int(send_footprint.get(pid) or 0)
        growth.append({
            "pid": pid,
            "role": peak["role"],
            "send_footprint_bytes": start,
            "peak_footprint_bytes": peak["peak_footprint_bytes"],
            "growth_bytes": peak["peak_footprint_bytes"] - start,
        })
        if peak["peak_footprint_bytes"] >= peak["peak_resident_bytes"] + (256 * 1024 * 1024):
            divergence.append({
                "pid": pid,
                "role": peak["role"],
                "peak_footprint_bytes": peak["peak_footprint_bytes"],
                "peak_resident_bytes": peak["peak_resident_bytes"],
            })
    return {
        "format": FORMAT,
        "reply_arrived": bool(reply or stop.get("reply")),
        "user_message": bool(first_send or stop.get("user_message")),
        "stop_reason": stop.get("reason") or "",
        "safety": stop.get("safety"),
        "peaks": sorted(peaks.values(), key=lambda row: row["peak_footprint_bytes"], reverse=True),
        "growth_from_send": growth,
        "resident_footprint_divergence": divergence,
        "sample_count": len(samples),
        "session_event_count": len(events),
    }


def render_readme(record_dir, analysis, manifest):
    """Return the facts-only README for one record."""
    lines = [
        "# Hyperlog record",
        "",
        "This archive is a local diagnostic record. Hotfix did not upload it.",
        "Review it before sending. It can contain chat text and file paths from the reproduction.",
        "It does not contain file contents. Do not send `secrets.json` or `.env` files.",
        "",
        "## Launch",
        "",
        "- Hotfix version: %s" % (manifest.get("hotfix_version") or ""),
        "- Harness: %s" % (manifest.get("harness") or ""),
        "- cwd: %s" % (manifest.get("cwd") or ""),
        "- cwd is home: %s" % manifest.get("cwd_is_home"),
        "- argv: %s" % " ".join(manifest.get("argv") or []),
        "- provider / model: %s / %s" % (manifest.get("provider") or "", manifest.get("model") or ""),
        "- platform: %s" % (manifest.get("platform") or ""),
        "",
        "## What the series shows",
        "",
        "- Reply arrived: %s" % analysis.get("reply_arrived"),
        "- User message seen: %s" % analysis.get("user_message"),
        "- Stop reason: %s" % (analysis.get("stop_reason") or ""),
        "- Samples: %s" % analysis.get("sample_count"),
        "",
        "## Peak memory by pid",
        "",
    ]
    for peak in analysis.get("peaks") or []:
        lines.append(
            "- pid %s (%s): footprint %s bytes, resident %s bytes"
            % (peak.get("pid"), peak.get("role"), peak.get("peak_footprint_bytes"), peak.get("peak_resident_bytes"))
        )
    if analysis.get("safety"):
        safety = analysis["safety"]
        lines.extend([
            "",
            "## Safety stop",
            "",
            "- pid %s crossed the ceiling of %s bytes" % (safety.get("pid"), safety.get("ceiling_bytes")),
        ])
    lines.extend([
        "",
        "## Where to look",
        "",
        "- `processes.jsonl` is the primary series.",
        "- `session-events.jsonl` is the conversation timeline.",
        "- `marks.jsonl` shows whether `submit` reached the engine host.",
        "- `audit-*.jsonl` lists opens and process starts, without file contents.",
        "- `python-stacks-*.txt` holds Python frames dumped on request.",
        "- `analysis.json` holds the computed peaks.",
        "",
        "Automatic text here stays on observed facts. Cause is for the engineer reading the record.",
        "",
    ])
    return "\n".join(lines)


def capture_doctor(dest_path):
    """Run ``hotfix doctor`` into ``dest_path``. A failure is written as text."""
    argv = [sys.executable, "-m", "hotfix_coder", "doctor"]
    try:
        completed = subprocess.run(argv, capture_output=True, text=True, timeout=30)
        body = (completed.stdout or "") + (completed.stderr or "")
        if not body.strip():
            body = "doctor exited %s with no output\n" % completed.returncode
    except (OSError, subprocess.SubprocessError) as exc:
        body = "doctor failed: %s\n" % exc
    with open(dest_path, "w", encoding="utf-8") as handle:
        handle.write(body)


def iter_text_files(record_dir):
    """Yield text files inside ``record_dir``, skipping the zip itself."""
    for folder, _dirs, files in os.walk(record_dir):
        for name in files:
            if name.endswith(".zip"):
                continue
            yield os.path.join(folder, name)


def redact_record(record_dir, secrets):
    """Redact every text file in ``record_dir`` and return a report."""
    changed = []
    for path in iter_text_files(record_dir):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                original = handle.read()
        except (OSError, UnicodeError):
            continue
        scrubbed = redact_text(original, secrets)
        if path.endswith(".json"):
            try:
                payload = json.loads(scrubbed)
            except ValueError:
                payload = None
            if payload is not None:
                scrubbed = json.dumps(redact_secrets(payload), indent=2, sort_keys=True, default=str) + "\n"
                scrubbed = redact_text(scrubbed, secrets)
        if scrubbed != original:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(scrubbed)
            changed.append(os.path.relpath(path, record_dir))
    return {
        "secret_values_known": len(secrets),
        "files_changed": changed,
        "excluded": ["secrets.json", ".env"],
        "paths_included": True,
        "chat_text_included": True,
    }


def zip_contains_secret(zip_path, secrets):
    """Return True when any zip member still contains a known secret."""
    if not secrets:
        return False
    with zipfile.ZipFile(zip_path, "r") as archive:
        for name in archive.namelist():
            try:
                data = archive.read(name)
            except (KeyError, OSError):
                continue
            try:
                text = data.decode("utf-8")
            except UnicodeError:
                continue
            for secret in secrets:
                if secret and secret in text:
                    return True
            if _KEY_RE.search(text):
                return True
    return False


def pack_record(record_dir, home_dir):
    """Write analysis, README, redaction, and the zip. Return the zip path.

    Raises ``RuntimeError`` when a known secret remains after redaction.
    """
    record_dir = os.path.abspath(record_dir)
    home_dir = os.path.abspath(home_dir)
    manifest = read_json(os.path.join(record_dir, "manifest.json"), default={}) or {}
    doctor_path = os.path.join(record_dir, "doctor.txt")
    if not os.path.isfile(doctor_path):
        capture_doctor(doctor_path)
    analysis = analyze_record(record_dir)
    write_json(os.path.join(record_dir, "analysis.json"), analysis)
    readme = render_readme(record_dir, analysis, manifest)
    with open(os.path.join(record_dir, "README.md"), "w", encoding="utf-8") as handle:
        handle.write(readme)
    secrets = secret_values(home_dir)
    report = redact_record(record_dir, secrets)
    write_json(os.path.join(record_dir, "redaction-report.json"), report)
    version = str(manifest.get("hotfix_version") or "unknown").replace(" ", "")
    record_id = str(manifest.get("record_id") or os.path.basename(record_dir))
    zip_name = "hyperlog-%s-%s-%s.zip" % (utc_stamp(), record_id, version)
    zip_path = os.path.join(hyperlog_root(home_dir), zip_name)
    os.makedirs(os.path.dirname(zip_path), exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in iter_text_files(record_dir):
            archive.write(path, os.path.relpath(path, record_dir))
        # Binary-safe walk for any remaining files.
        for folder, _dirs, files in os.walk(record_dir):
            for name in files:
                path = os.path.join(folder, name)
                rel = os.path.relpath(path, record_dir)
                if rel in archive.namelist():
                    continue
                archive.write(path, rel)
    if zip_contains_secret(zip_path, secrets):
        try:
            os.remove(zip_path)
        except OSError:
            pass
        raise RuntimeError("Hyperlog refused to write a zip that still contained a secret.")
    prune_old_records(home_dir)
    return zip_path


def prune_old_records(home_dir, keep=KEEP_RECORDS):
    """Keep the newest ``keep`` record directories and zip files."""
    root = hyperlog_root(home_dir)
    if not os.path.isdir(root):
        return
    records = []
    zips = []
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if os.path.isdir(path):
            records.append(path)
        elif name.endswith(".zip"):
            zips.append(path)
    records.sort(key=lambda path: os.path.getmtime(path), reverse=True)
    zips.sort(key=lambda path: os.path.getmtime(path), reverse=True)
    for path in records[keep:]:
        shutil.rmtree(path, ignore_errors=True)
    for path in zips[keep:]:
        try:
            os.remove(path)
        except OSError:
            pass


def latest_zip(home_dir):
    """Return the newest Hyperlog zip path, or ``""``."""
    root = hyperlog_root(home_dir)
    if not os.path.isdir(root):
        return ""
    found = []
    for name in os.listdir(root):
        if name.endswith(".zip"):
            found.append(os.path.join(root, name))
    if not found:
        return ""
    found.sort(key=lambda path: os.path.getmtime(path), reverse=True)
    return found[0]


def latest_record(home_dir):
    """Return the newest record directory, or ``""``."""
    root = hyperlog_root(home_dir)
    if not os.path.isdir(root):
        return ""
    found = []
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if os.path.isdir(path):
            found.append(path)
    if not found:
        return ""
    found.sort(key=lambda path: os.path.getmtime(path), reverse=True)
    return found[0]


def settings_enabled(home_dir):
    """Return True when ``settings.json`` has Hyperlog turned on."""
    data = read_json(os.path.join(home_dir, "settings.json"), default={}) or {}
    return bool(data.get("hyperlog"))


def set_settings_enabled(home_dir, enabled):
    """Write the persistent Hyperlog switch into ``settings.json``."""
    path = os.path.join(home_dir, "settings.json")
    data = read_json(path, default={}) or {}
    if not isinstance(data, dict):
        data = {}
    data["hyperlog"] = bool(enabled)
    os.makedirs(home_dir, exist_ok=True)
    write_json(path, data)
    return path


def ceiling_from_env(ram_bytes, environ=None):
    """Return the safety ceiling for this launch."""
    source = environ if environ is not None else os.environ
    raw = source.get("HOTFIX_HYPERLOG_CEILING_GB")
    override = None
    if raw is not None and str(raw).strip() != "":
        override = raw
    # Import here so bundle stays usable when recorder loaded platforms by path.
    try:
        from hotfix_coder.hyperlog.recorder import ceiling_bytes
    except ImportError:
        from recorder import ceiling_bytes
    return ceiling_bytes(ram_bytes, override_gb=override)


def opted_in(argv, home_dir, environ=None):
    """Return True when this launch should record Hyperlog."""
    source = environ if environ is not None else os.environ
    if "--hyperlog" in list(argv or []):
        return True
    flag = str(source.get("HOTFIX_HYPERLOG") or "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return True
    return settings_enabled(home_dir)


def strip_hyperlog_flag(argv):
    """Return ``argv`` without ``--hyperlog`` or ``--hyperlog=...``."""
    kept = []
    for arg in argv or []:
        if arg == "--hyperlog" or str(arg).startswith("--hyperlog="):
            continue
        kept.append(arg)
    return kept


def start_session(home_dir, cwd, argv, versions):
    """Create a record directory, start the sidecar, and export probe env.

    Returns a session dict the CLI passes to ``finish_session``.
    """
    import uuid

    record_id = uuid.uuid4().hex[:8]
    stamp = utc_stamp()
    record_dir = os.path.join(hyperlog_root(home_dir), "%s-%s" % (stamp, record_id))
    os.makedirs(record_dir, exist_ok=True)
    ram = 0
    try:
        from hotfix_coder.hyperlog import platforms
        ram = platforms.physical_ram_bytes()
        platform = platforms.platform_name()
    except Exception:
        platform = sys.platform
    ceiling = ceiling_from_env(ram)
    home_real = os.path.realpath(os.path.expanduser("~"))
    cwd_real = os.path.realpath(cwd)
    manifest = {
        "format": FORMAT,
        "record_id": record_id,
        "started_at": stamp,
        "hotfix_version": versions.get("hotfix_version") or "",
        "harness_version": versions.get("harness_version") or "",
        "harness": versions.get("harness") or "",
        "install_path": versions.get("install_path") or "",
        "install_method": versions.get("install_method") or "",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "argv": list(argv or []),
        "cwd": cwd,
        "cwd_is_home": cwd_real == home_real,
        "hotfix_home": home_dir,
        "terminal": os.environ.get("TERM_PROGRAM") or os.environ.get("TERM") or "",
        "provider": versions.get("provider") or "",
        "model": versions.get("model") or "",
        "key_present": bool(versions.get("key_present")),
        "platform": platform,
        "ram_bytes": ram,
        "ceiling_bytes": ceiling,
        "sample_s": 0.25,
    }
    write_json(os.path.join(record_dir, "manifest.json"), manifest)
    probe_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe.py")
    recorder_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recorder.py")
    sessions = os.path.join(home_dir, "sessions")
    proc = subprocess.Popen(
        [
            sys.executable,
            recorder_path,
            "--record", record_dir,
            "--watch-pid", str(os.getpid()),
            "--sessions", sessions,
            "--home", home_dir,
            "--ceiling-bytes", str(ceiling),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    os.environ["HOTFIX_HYPERLOG_DIR"] = record_dir
    os.environ["HOTFIX_HYPERLOG_PROBE"] = probe_path
    os.environ["HOTFIX_HYPERLOG_ROLE"] = "tui"
    try:
        from hotfix_coder.hyperlog import probe
        probe.install(role="tui")
    except Exception:
        pass
    sys.stderr.write(
        "Hyperlog is recording. Chat text and file paths will be in the bundle. "
        "Review the zip before sending.\n"
    )
    return {
        "record_dir": record_dir,
        "home_dir": home_dir,
        "recorder_pid": proc.pid,
        "process": proc,
    }


def finish_session(session, timeout_s=8):
    """Ask the recorder to stop, wait for the zip, and return its path or ``""``."""
    if not session:
        return ""
    record_dir = session["record_dir"]
    stop_path = os.path.join(record_dir, "recorder.stop")
    try:
        with open(stop_path, "w", encoding="utf-8") as handle:
            handle.write("stop\n")
    except OSError:
        pass
    packed_path = os.path.join(record_dir, "packed.json")
    deadline = time.time() + float(timeout_s)
    while time.time() < deadline:
        packed = read_json(packed_path, default=None)
        if isinstance(packed, dict):
            if packed.get("ok") and packed.get("zip"):
                return packed["zip"]
            if packed.get("ok") is False:
                return ""
        time.sleep(0.1)
    return latest_zip(session["home_dir"])


def run_cli(rest, home_dir=None, out=None):
    """Run ``hotfix hyperlog`` and return an exit code."""
    stream = out or sys.stdout
    home = home_dir or os.environ.get("HOTFIX_HOME") or os.path.expanduser("~/.hotfix")
    args = list(rest or [])
    if args and args[0] in ("-h", "--help"):
        stream.write(
            "Usage: hotfix hyperlog [on|off|status|pack|list]\n"
            "Record a local diagnostic bundle for a Hotfix reproduction.\n"
        )
        return 0
    command = args[0] if args else "status"
    if command == "on":
        set_settings_enabled(home, True)
        stream.write(
            "Hyperlog is on for later launches.\n"
            "Reproduce the problem, then run hotfix hyperlog to print the zip path.\n"
            "The bundle can contain chat text and file paths. Review it before sending.\n"
        )
        return 0
    if command == "off":
        set_settings_enabled(home, False)
        stream.write("Hyperlog is off. Old records stay until you delete them.\n")
        return 0
    if command == "list":
        root = hyperlog_root(home)
        if not os.path.isdir(root):
            stream.write("No Hyperlog records.\n")
            return 0
        names = sorted(os.listdir(root))
        if not names:
            stream.write("No Hyperlog records.\n")
            return 0
        for name in names:
            stream.write(name + "\n")
        return 0
    if command == "pack":
        record = latest_record(home)
        if not record:
            stream.write("No Hyperlog record to pack.\n")
            return 1
        try:
            zip_path = pack_record(record, home)
        except Exception as exc:
            stream.write("Pack failed: %s\nThe raw record is still at %s\n" % (exc, record))
            return 1
        stream.write("Diagnostics record: %s\n" % zip_path)
        stream.write("Review the README and redaction report before sending.\n")
        return 0
    # status, and bare ``hotfix hyperlog``, print the zip a person should send.
    zip_path = latest_zip(home)
    record = latest_record(home)
    enabled = settings_enabled(home)
    stream.write("Hyperlog setting: %s\n" % ("on" if enabled else "off"))
    if zip_path:
        stream.write("Diagnostics record: %s\n" % zip_path)
        stream.write("Review the README and redaction report before sending.\n")
        stream.write("Do not send ~/.hotfix/secrets.json or environment files.\n")
        return 0
    if record:
        stream.write("A record exists but no zip was written: %s\n" % record)
        stream.write("Run hotfix hyperlog pack.\n")
        return 1
    stream.write("No Hyperlog record yet. Start Hotfix with Hyperlog on and reproduce the problem.\n")
    return 0
