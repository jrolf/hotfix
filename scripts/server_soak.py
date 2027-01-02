"""Soak the Hotfix server: idle, then scripted load. Record peak memory and CPU.

The release gate is 24 hours idle and one hour of load. Pass ``--idle-seconds``
and ``--load-seconds`` to run a shorter check. The record is written next to
the memory-gate records under the Hotfix home.
"""

import argparse
import json
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SERVER_SRC = os.path.join(ROOT, "packages", "hotfix-server", "src")
if SERVER_SRC not in sys.path:
    sys.path.insert(0, SERVER_SRC)

from hotfix_server import client
from hotfix_server import core
from hotfix_server import governor
from hotfix_server import settings
from hotfix_server import store


IDLE_LIMIT_MB = 500
CPU_LIMIT = 10.0


def _rss_mb(pid):
    """Return RSS of one pid in megabytes."""
    table = governor.process_table()
    return governor.tree_rss_mb(table, pid)


def _sample(state, samples):
    """Append one memory and CPU sample."""
    pid = os.getpid()
    samples.append({
        "ts": time.time(),
        "rss_mb": _rss_mb(pid),
        "cpu": time.process_time(),
    })


def run_soak(idle_seconds, load_seconds, home_dir):
    """Start a core, idle, then poll health, and return a record dict."""
    settings.record_consent("soak", time.time(), home_dir)
    state = core.build_state(home_dir)
    core._bind_listener(state, state["token"])
    core.write_runtime(state, "on", "")
    samples = []
    started = time.time()
    cpu0 = time.process_time()

    def beat():
        while not state.get("stop"):
            _sample(state, samples)
            time.sleep(1)

    thread = threading.Thread(target=beat, name="soak-sample")
    thread.daemon = True
    thread.start()

    idle_end = time.time() + idle_seconds
    while time.time() < idle_end:
        time.sleep(0.5)

    load_end = time.time() + load_seconds
    while time.time() < load_end:
        try:
            client.call("GET", "/v1/health", home_dir=home_dir, timeout=2)
        except (client.ServerDown, client.ServerError):
            pass
        time.sleep(0.2)

    state["stop"] = True
    core.stop_core(state, "soak")
    elapsed = max(0.001, time.time() - started)
    cpu = time.process_time() - cpu0
    peak = 0
    for row in samples:
        if row["rss_mb"] > peak:
            peak = row["rss_mb"]
    cpu_percent = (cpu / elapsed) * 100.0
    record = {
        "idle_seconds": idle_seconds,
        "load_seconds": load_seconds,
        "peak_mb": peak,
        "cpu_percent": cpu_percent,
        "samples": len(samples),
        "ok": peak < IDLE_LIMIT_MB and cpu_percent < CPU_LIMIT,
    }
    return record


def main(argv=None):
    """Run the soak and write the record. Exit 1 when a limit is crossed."""
    parser = argparse.ArgumentParser(prog="server_soak")
    parser.add_argument("--idle-seconds", type=int, default=86400)
    parser.add_argument("--load-seconds", type=int, default=3600)
    parser.add_argument("--home", default="")
    parser.add_argument("--record", default="")
    args = parser.parse_args(argv)
    home = args.home or tempfile.mkdtemp(prefix="hotfix-soak-")
    os.environ["HOTFIX_HOME"] = home
    record = run_soak(args.idle_seconds, args.load_seconds, home)
    path = args.record or os.path.join(home, "server-soak.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    sys.stdout.write(json.dumps(record) + "\n")
    if not record["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
