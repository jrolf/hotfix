"""The supervisor that starts the core, watches its heartbeat, and restarts it.

The keeper never runs agent work. It measures heartbeat age with the monotonic
clock, which stops during sleep, so a laptop that slept for three hours is not
mistaken for a hung core. Exit code 0 means the core stopped on request. Exit
code 75 means start a fresh core at once. Anything else is a crash.
"""

import os
import signal
import subprocess
import sys
import threading
import time

from hotfix_server import client
from hotfix_server import settings
from hotfix_server import store


HEARTBEAT_STALE_S = 30
CRASH_WINDOW_S = 600
CRASH_LIMIT = 5


def backoff_seconds(crash_count):
    """Return the wait after ``crash_count`` crashes: 1, 2, 4, ... capped at 60."""
    if crash_count < 1:
        return 1
    wait = 1
    step = 1
    while step < crash_count:
        wait = wait * 2
        if wait >= 60:
            return 60
        step += 1
    if wait > 60:
        return 60
    return wait


def next_step(exit_code, crash_times, now):
    """Return the keeper's next action after the core exits.

    ``exit`` for code 0, ``restart-now`` for code 75, ``give-up`` when five
    crash times already sit inside the last 600 seconds, otherwise
    ``restart-after-backoff``.
    """
    if exit_code == 0:
        return "exit"
    if exit_code == 75:
        return "restart-now"
    recent = []
    for stamp in crash_times or []:
        if now - stamp <= CRASH_WINDOW_S:
            recent.append(stamp)
    if len(recent) >= CRASH_LIMIT:
        return "give-up"
    return "restart-after-backoff"


def _core_rss_mb(pid):
    """Return the resident memory of ``pid`` in megabytes, or 0."""
    try:
        completed = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(int(pid))],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return 0
    text = (completed.stdout or "").strip()
    if not text:
        return 0
    try:
        rss_kb = int(text.split()[0])
    except ValueError:
        return 0
    return rss_kb / 1024.0


def _end_tree(pid):
    """Send SIGTERM to ``pid``, wait, then SIGKILL if it stays."""
    try:
        os.kill(int(pid), signal.SIGTERM)
    except OSError:
        return
    deadline = time.time() + 5
    while time.time() < deadline:
        if not client.process_alive(pid):
            return
        time.sleep(0.1)
    try:
        os.kill(int(pid), signal.SIGKILL)
    except OSError:
        pass


def _write_runtime(home_dir, state, reason=""):
    """Write a short runtime record from the keeper."""
    path = os.path.join(store.server_home(home_dir), "runtime.json")
    current = store.read_json(path, default={})
    if not isinstance(current, dict):
        current = {}
    current["state"] = state
    current["reason"] = reason
    current["keeper_pid"] = os.getpid()
    store.write_json(path, current)


def main():
    """Run the keeper loop until the core stops on request or the crash limit is hit."""
    home_dir = store.hotfix_home()
    server_home = store.server_home(home_dir)
    os.makedirs(os.path.join(server_home, "logs"), exist_ok=True)
    values = settings.load(home_dir)
    core_kill_mb = values.get("core_kill_mb") or 500

    stop = {"flag": False}

    def _on_term(signum, frame):
        """Ask the loop to stop the core and exit."""
        stop["flag"] = True

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)

    crash_times = []
    crash_count = 0
    core_log = os.path.join(server_home, "logs", "core.log")

    while not stop["flag"]:
        env = dict(os.environ)
        env["HOTFIX_SERVER_KEEPER"] = "1"
        env["HOTFIX_HOME"] = home_dir
        log_handle = open(core_log, "ab")
        proc = subprocess.Popen(
            [sys.executable, "-m", "hotfix_server.core"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=log_handle,
            env=env,
        )
        last_beat = {"mono": time.monotonic()}

        def _read_beats():
            """Record the monotonic time of each ``beat`` line from the core."""
            stream = proc.stdout
            if stream is None:
                return
            while True:
                line = stream.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if text == "beat":
                    last_beat["mono"] = time.monotonic()

        reader = threading.Thread(target=_read_beats, name="hotfix-keeper-beats")
        reader.daemon = True
        reader.start()

        crashed = False
        while True:
            if stop["flag"]:
                _end_tree(proc.pid)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                log_handle.close()
                _write_runtime(home_dir, "off", "stopped")
                return 0
            code = proc.poll()
            if code is not None:
                break
            age = time.monotonic() - last_beat["mono"]
            rss = _core_rss_mb(proc.pid)
            if age > HEARTBEAT_STALE_S or rss > core_kill_mb:
                _end_tree(proc.pid)
                crashed = True
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                break
            time.sleep(1)

        log_handle.close()
        exit_code = proc.returncode
        if crashed and (exit_code is None or exit_code == 0):
            exit_code = 1
        now = time.time()
        if exit_code not in (0, 75):
            crash_times.append(now)
            crash_count += 1
        action = next_step(exit_code, crash_times, now)
        if action == "exit":
            _write_runtime(home_dir, "off", "stopped")
            return 0
        if action == "give-up":
            _write_runtime(home_dir, "off", "gave up after repeated crashes")
            return 0
        if action == "restart-now":
            continue
        wait = backoff_seconds(crash_count)
        slept = 0
        while slept < wait and not stop["flag"]:
            time.sleep(0.2)
            slept += 0.2
    _write_runtime(home_dir, "off", "stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
