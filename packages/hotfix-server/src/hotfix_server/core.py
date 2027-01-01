"""The resident Hotfix server process.

The core owns every state file. It answers the control API, and later slices
add bot watchers, the dispatcher, and the governor. It never imports
``hotfix_coder`` or ``hotfix_harness``. ``python -m hotfix_server.core`` also
works alone in a terminal, without a keeper, for development.
"""

import os
import secrets
import signal
import sys
import threading
import time

from hotfix_server import client
from hotfix_server import listener
from hotfix_server import routes
from hotfix_server import settings
from hotfix_server import store
import hotfix_server


BEAT_SECONDS = 5
PORT_TRIES = 21


def _lock_path(home_dir):
    """Return the path of ``server.lock``."""
    return os.path.join(store.server_home(home_dir), "server.lock")


def take_lock(home_dir):
    """Take ``server.lock`` for this process.

    A lock whose pid is dead is replaced. A live lock means another core is
    already running, and this function raises ``RuntimeError``.
    """
    path = _lock_path(home_dir)
    os.makedirs(store.server_home(home_dir), exist_ok=True)
    payload = '{"pid": %s}\n' % os.getpid()
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        try:
            os.write(fd, payload.encode("utf-8"))
        finally:
            os.close(fd)
        return path
    except FileExistsError:
        current = store.read_json(path, default={})
        pid = 0
        if isinstance(current, dict):
            pid = current.get("pid") or 0
        if client.process_alive(pid) and int(pid) != os.getpid():
            raise RuntimeError("The Hotfix server is already running.")
        store.write_json(path, {"pid": os.getpid()})
        return path


def ensure_token(home_dir):
    """Create ``control.token`` with mode 0600 when it is missing, and return it."""
    path = os.path.join(store.server_home(home_dir), "control.token")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as handle:
            token = handle.read().strip()
        if token:
            return token
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (token + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return token


def write_runtime(state, runtime_state, reason=""):
    """Write ``runtime.json`` from the core state."""
    record = {
        "state": runtime_state,
        "pid": os.getpid(),
        "keeper_pid": state.get("keeper_pid") or 0,
        "port": state.get("port") or 0,
        "version": hotfix_server.__version__,
        "started_at": state.get("started_at") or time.time(),
        "reason": reason,
    }
    store.write_json(os.path.join(store.server_home(state["home_dir"]), "runtime.json"), record)
    return record


def touch_heartbeat(home_dir):
    """Create or update the heartbeat file."""
    path = os.path.join(store.server_home(home_dir), "heartbeat")
    with open(path, "a", encoding="utf-8"):
        os.utime(path, None)


def sample_memory(state):
    """Return a small budget sample for status and doctor."""
    rss_mb = 0
    try:
        import subprocess

        completed = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(os.getpid())],
            capture_output=True,
            text=True,
            timeout=2,
        )
        text = (completed.stdout or "").strip()
        if text:
            rss_mb = int(text.split()[0]) / 1024.0
    except (OSError, ValueError, subprocess.TimeoutExpired):
        rss_mb = 0
    return {
        "core_mb": rss_mb,
        "total_mb": rss_mb,
        "running_turns": 0,
        "queue_depth": 0,
        "hold": bool(state.get("hold")),
    }


def do(state, name, **args):
    """Run one core action and return a dict. Tests call this with a fake state."""
    if name == "sample":
        return sample_memory(state)
    if name == "shutdown":
        state["exit_code"] = 0
        state["stop"] = True
        return {"ok": True}
    if name == "restart":
        state["exit_code"] = 75
        state["stop"] = True
        return {"ok": True}
    if name == "config_put":
        updates = args.get("updates") or {}
        return settings.save(updates, state["home_dir"])
    raise ValueError("Unknown action: %s" % name)


def _bind_listener(state, token):
    """Start the listener on the control port, trying the next 20 ports when taken."""
    values = state["settings"]
    start_port = int(values.get("control_port") or 8791)
    last_error = None
    home_dir = state["home_dir"]

    def handle(request):
        """Close over home and do, so the listener stays a thin adapter."""
        return routes.handle(request, home_dir, lambda name, **kwargs: do(state, name, **kwargs))

    offset = 0
    while offset < PORT_TRIES:
        port = start_port + offset
        try:
            server = listener.serve("127.0.0.1", port, handle, token)
            state["port"] = port
            state["httpd"] = server
            return server
        except OSError as exc:
            last_error = exc
            offset += 1
    raise RuntimeError("Could not bind a control port: %s" % last_error)


def _beat_loop(state):
    """Print ``beat`` and touch the heartbeat file every 5 seconds."""
    while not state.get("stop"):
        sys.stdout.write("beat\n")
        sys.stdout.flush()
        try:
            touch_heartbeat(state["home_dir"])
        except OSError:
            pass
        waited = 0
        while waited < BEAT_SECONDS and not state.get("stop"):
            time.sleep(0.2)
            waited += 0.2


def build_state(home_dir=None):
    """Return the core state dict after settings, lock, and token are ready."""
    if home_dir is None:
        home_dir = store.hotfix_home()
    os.makedirs(store.server_home(home_dir), exist_ok=True)
    os.makedirs(os.path.join(store.server_home(home_dir), "logs"), exist_ok=True)
    values = settings.load(home_dir)
    found = settings.problems(values)
    if found:
        raise RuntimeError(" ".join(found))
    take_lock(home_dir)
    token = ensure_token(home_dir)
    keeper_pid = 0
    if os.environ.get("HOTFIX_SERVER_KEEPER"):
        keeper_pid = os.getppid()
    state = {
        "home_dir": home_dir,
        "settings": values,
        "token": token,
        "stop": False,
        "exit_code": 0,
        "hold": False,
        "started_at": time.time(),
        "keeper_pid": keeper_pid,
        "port": 0,
        "httpd": None,
        "workers": {},
    }
    return state


def stop_core(state, reason="stopped"):
    """Stop the listener, mark runtime off, and remove the lock."""
    state["stop"] = True
    httpd = state.get("httpd")
    if httpd is not None:
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
    write_runtime(state, "off", reason)
    path = _lock_path(state["home_dir"])
    try:
        os.remove(path)
    except OSError:
        pass


def main():
    """Start the core and wait until shutdown, restart, or SIGTERM."""
    home_dir = store.hotfix_home()
    try:
        state = build_state(home_dir)
    except RuntimeError as exc:
        sys.stderr.write("%s\n" % exc)
        return 1

    def _on_term(signum, frame):
        """Treat SIGTERM as a requested shutdown."""
        state["exit_code"] = 0
        state["stop"] = True

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)

    try:
        _bind_listener(state, state["token"])
        write_runtime(state, "on", "")
        touch_heartbeat(home_dir)
        beat = threading.Thread(target=_beat_loop, args=(state,), name="hotfix-core-beat")
        beat.daemon = True
        beat.start()
        store.log_event("started", {"port": state["port"]}, home_dir)
        while not state.get("stop"):
            time.sleep(0.2)
    finally:
        stop_core(state, "stopped")
    return int(state.get("exit_code") or 0)


if __name__ == "__main__":
    sys.exit(main() or 0)
