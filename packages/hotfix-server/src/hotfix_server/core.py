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
from hotfix_server import governor
from hotfix_server import listener
from hotfix_server import routes
from hotfix_server import settings
from hotfix_server import store
from hotfix_server import chats
from hotfix_server import disk
from hotfix_server import hooks
from hotfix_server import ingress
from hotfix_server import turns
from hotfix_server import updates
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
    """Return a budget sample for status, doctor, and the governor."""
    table = governor.process_table()
    core_pid = os.getpid()
    root = state.get("keeper_pid") or core_pid
    if not root:
        root = core_pid
    core_mb = governor.tree_rss_mb(table, core_pid)
    total_mb = governor.tree_rss_mb(table, root)
    workers = {}
    running = 0
    for key, info in (state.get("workers") or {}).items():
        pid = 0
        busy = False
        last_used = 0
        if isinstance(info, dict):
            pid = info.get("pid") or 0
            busy = bool(info.get("busy"))
            last_used = info.get("last_used") or 0
        rss_mb = governor.tree_rss_mb(table, pid) if pid else 0
        workers[key] = {"rss_mb": rss_mb, "busy": busy, "last_used": last_used, "pid": pid}
        if busy:
            running += 1
    sample = {
        "core_mb": core_mb,
        "total_mb": total_mb,
        "running_turns": running,
        "queue_depth": chats.queue_depth(state["home_dir"]),
        "hold": bool(state.get("hold")),
        "workers": workers,
        "table": table,
    }
    state["sample"] = sample
    return sample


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
        updates_body = args.get("updates") or {}
        saved = settings.save(updates_body, state["home_dir"])
        if "ingress_enabled" in updates_body or "ingress_port" in updates_body:
            _bind_ingress(state)
        return saved
    if name == "bot_add":
        return updates.bot_add(state, args.get("token_slot"), args.get("folder") or "")
    if name == "bot_remove":
        return updates.bot_remove(state, args.get("bot_id"))
    if name == "bot_pause":
        return updates.bot_pause(state, args.get("bot_id"))
    if name == "bot_resume":
        return updates.bot_resume(state, args.get("bot_id"))
    if name == "bot_pair":
        return updates.bot_pair(state, args.get("bot_id"))
    if name == "chat_stop":
        return turns.chat_stop(state, args.get("bot_id"), args.get("chat_id"))
    if name == "chat_pause":
        return turns.chat_pause(state, args.get("bot_id"), args.get("chat_id"))
    if name == "chat_resume":
        return turns.chat_resume(state, args.get("bot_id"), args.get("chat_id"))
    if name == "chat_new":
        return turns.chat_new(state, args.get("bot_id"), args.get("chat_id"))
    if name == "chat_send":
        updates.send_chat(state, args.get("bot_id"), args.get("chat_id"), args.get("text") or "")
        return {"ok": True}
    if name == "chat_lease":
        return turns.chat_lease(state, args.get("bot_id"), args.get("chat_id"), args.get("holder") or "coder:window")
    if name == "chat_release":
        return turns.chat_release(state, args.get("bot_id"), args.get("chat_id"))
    if name == "chat_reply":
        updates.send_chat(state, args.get("bot_id"), args.get("chat_id"), args.get("text") or "")
        return {"ok": True}
    if name == "ingress_reload":
        _bind_ingress(state)
        return {"ok": True}
    raise ValueError("Unknown action: %s" % name)


def handle_update(state, bot_id, update, now_ts):
    """Handle one Telegram update. Tests call this with fake send functions."""
    return updates.handle_update(state, bot_id, update, now_ts)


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


def _bind_ingress(state):
    """Start or stop the ingress listener to match settings."""
    old = state.get("ingress_httpd")
    if old is not None:
        try:
            old.shutdown()
        except Exception:
            pass
        try:
            old.server_close()
        except Exception:
            pass
        state["ingress_httpd"] = None
    values = settings.load(state["home_dir"])
    state["settings"] = values
    if not values.get("ingress_enabled"):
        return None

    def handle(request):
        """Close over state so hook actions can send a notice."""
        state["send_notice"] = lambda bot_id, chat_id, text: updates.send_chat(state, bot_id, chat_id, text)
        return ingress.handle(request, state)

    port = int(values.get("ingress_port") or 8792)
    server = listener.serve_ingress("127.0.0.1", port, handle)
    state["ingress_httpd"] = server
    state["ingress_port"] = port
    return server


def _beat_loop(state):
    """Print ``beat`` and touch the heartbeat file every 5 seconds."""
    while not state.get("stop"):
        sys.stdout.write("beat\n")
        sys.stdout.flush()
        try:
            touch_heartbeat(state["home_dir"])
        except OSError:
            pass
        try:
            disk.enforce_disk_cap(state["home_dir"])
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
    peers_path = os.path.join(store.server_home(home_dir), "peers.json")
    if not os.path.exists(peers_path):
        store.write_json(peers_path, [])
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
        "ingress_httpd": None,
        "workers": {},
        "sample": {},
        "cpu_high_since": None,
        "last_cpu": time.process_time(),
        "last_cpu_wall": time.monotonic(),
    }
    return state


def apply_actions(state, actions, sample):
    """Apply governor actions. Worker kills are logged; later slices own the workers."""
    home_dir = state["home_dir"]
    table = sample.get("table") or []
    hold = False
    for item in actions or []:
        action = item.get("action")
        key = item.get("key") or ""
        reason = item.get("reason") or ""
        if action == "hold":
            hold = True
            continue
        if action == "recycle-core":
            store.log_event("recycle-core", {"reason": reason}, home_dir)
            state["exit_code"] = 75
            state["stop"] = True
            continue
        worker = (state.get("workers") or {}).get(key) or {}
        pid = worker.get("pid") if isinstance(worker, dict) else 0
        if action in ("kill-worker", "end-idle") and pid:
            governor.kill_tree(table, pid)
            store.log_event(action, {"key": key, "reason": reason, "pid": pid}, home_dir)
            state["workers"].pop(key, None)
    # Hold lasts until a later sample finds the ladder back at normal.
    state["hold"] = hold


def _cpu_percent(state):
    """Return this process's CPU use since the last governor sample, as a percent."""
    now_cpu = time.process_time()
    now_wall = time.monotonic()
    delta_cpu = now_cpu - (state.get("last_cpu") or now_cpu)
    delta_wall = now_wall - (state.get("last_cpu_wall") or now_wall)
    state["last_cpu"] = now_cpu
    state["last_cpu_wall"] = now_wall
    if delta_wall <= 0:
        return 0
    return 100.0 * delta_cpu / delta_wall


def _rotate_logs(state):
    """Rotate keeper and core logs when they pass the size limit."""
    values = state.get("settings") or {}
    max_bytes = values.get("log_max_bytes") or 5242880
    keep = values.get("log_keep") or 3
    log_dir = os.path.join(store.server_home(state["home_dir"]), "logs")
    for name in ("core.log", "keeper.log"):
        store.rotate(os.path.join(log_dir, name), max_bytes, keep)


def governor_loop(state):
    """Sample memory, apply the ladder, rotate logs, and recycle a busy core."""
    while not state.get("stop"):
        try:
            sample = sample_memory(state)
            actions = governor.decide(sample, state.get("settings") or {})
            apply_actions(state, actions, sample)
            _rotate_logs(state)
            running = sample.get("running_turns") or 0
            percent = _cpu_percent(state)
            if percent > 50 and running == 0:
                if state.get("cpu_high_since") is None:
                    state["cpu_high_since"] = time.monotonic()
                elif time.monotonic() - state["cpu_high_since"] >= 60:
                    store.log_event("recycle-core", {"reason": "cpu"}, state["home_dir"])
                    state["exit_code"] = 75
                    state["stop"] = True
            else:
                state["cpu_high_since"] = None
        except Exception as exc:
            store.log_event("governor-error", {"error": str(exc)}, state["home_dir"])
        workers = state.get("workers") or {}
        wait = 2 if workers else 15
        slept = 0
        while slept < wait and not state.get("stop"):
            time.sleep(0.2)
            slept += 0.2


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
    ingress_httpd = state.get("ingress_httpd")
    if ingress_httpd is not None:
        try:
            ingress_httpd.shutdown()
        except Exception:
            pass
        try:
            ingress_httpd.server_close()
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

    # Signal handlers can only be installed on the main thread. A smoke or a
    # test that starts the core in a side thread still needs a working loop.
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _on_term)
        signal.signal(signal.SIGINT, _on_term)

    try:
        _bind_listener(state, state["token"])
        _bind_ingress(state)
        write_runtime(state, "on", "")
        touch_heartbeat(home_dir)
        beat = threading.Thread(target=_beat_loop, args=(state,), name="hotfix-core-beat")
        beat.daemon = True
        beat.start()
        gov = threading.Thread(target=governor_loop, args=(state,), name="hotfix-core-governor")
        gov.daemon = True
        gov.start()
        updates.start_watchers(state)
        dispatch = threading.Thread(target=turns.dispatcher_loop, args=(state,), name="hotfix-dispatch")
        dispatch.daemon = True
        dispatch.start()
        store.log_event("started", {"port": state["port"]}, home_dir)
        while not state.get("stop"):
            time.sleep(0.2)
    finally:
        turns.shutdown_workers(state)
        stop_core(state, "stopped")
    return int(state.get("exit_code") or 0)


if __name__ == "__main__":
    sys.exit(main() or 0)
