"""Localhost REST + SSE HTTP daemon for Hotfix Studio."""

from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import secrets
import sys
import threading
from urllib.parse import parse_qs, urlparse

from hotfix_harness.onboarding import (
    activate_openrouter_key,
    list_local_provider_options,
    save_custom_local_provider,
    verify_provider_connection,
)
from hotfix_harness.conversation.modes import public_mode_catalog
from hotfix_harness.conversation.themes import theme_catalog
from hotfix_harness.sovereignty.credentials import save_credential

from hotfix_studio import arena, catalog, control_room, editor_ops, gateway, session_hub, terminal_mgr, vault_bridge, workspace_fs


WEB_DIR = Path(__file__).resolve().parent / "web"


def log_flight(category, message):
    stamp = datetime.now().strftime("%H:%M:%S")
    label = str(category or "EVENT").upper()[:8].ljust(8)
    sys.stdout.write("[%s] %s %s\n" % (stamp, label, message))
    sys.stdout.flush()


class IDEState:
    def __init__(self, initial_workspace):
        self.csrf_token = "hfx_" + secrets.token_hex(16)
        self.event_bus = gateway.EventBus(max_history=2000)
        self.terminal = terminal_mgr.TerminalManager(self.event_bus)
        self.sessions = session_hub.SessionHub(self.event_bus, workspace_fs)
        self._lock = threading.Lock()
        self.workspace_dir = str(Path(initial_workspace).expanduser().resolve())
        self.terminal.set_workspace(self.workspace_dir)
        self.oauth = {"running": False, "configured": False, "message": "", "auth_url": ""}
        vault_bridge.record_recent_workspace(self.workspace_dir)

    def start_openrouter_oauth(self):
        """Begin a localhost OpenRouter PKCE flow. The key is saved by the harness helper.

        The returned dict never contains the API key. A second call while a
        flow is already waiting returns the same status instead of binding
        another port.
        """
        from hotfix_harness.onboarding import run_openrouter_oauth_flow

        if self.oauth.get("running"):
            return {"ok": True, **self.oauth}

        self.oauth = {
            "running": True,
            "configured": False,
            "message": "Waiting for OpenRouter.",
            "auth_url": "",
        }

        def _on_status(url):
            self.oauth["auth_url"] = str(url or "")
            self.oauth["message"] = "Finish sign-in in the browser."

        def _worker():
            result = run_openrouter_oauth_flow(on_status=_on_status, timeout=180, open_browser=True)
            self.oauth["running"] = False
            self.oauth["configured"] = bool(result.get("configured"))
            self.oauth["message"] = str(result.get("message") or "")
            self.oauth["provider"] = result.get("provider") or ""
            self.oauth["model"] = result.get("model") or ""

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, **self.oauth}

    def set_workspace(self, new_workspace):
        resolved = Path(new_workspace).expanduser().resolve()
        if not resolved.is_dir():
            raise ValueError("Workspace folder does not exist: %s" % new_workspace)
        with self._lock:
            changed = self.workspace_dir != str(resolved)
            self.workspace_dir = str(resolved)
        if changed:
            self.sessions.close(reason="workspace_changed")
        self.terminal.set_workspace(self.workspace_dir)
        recent = vault_bridge.record_recent_workspace(self.workspace_dir)
        self.event_bus.publish("workspace_changed", {"workspace_dir": self.workspace_dir})
        log_flight("WORKSPAC", "Switched to " + self.workspace_dir)
        return {"workspace_dir": self.workspace_dir, "recent_workspaces": recent}


def make_handler_class(ide_state):
    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            return

        def _send_json(self, status_code, payload):
            body = (json.dumps(payload) + "\n").encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self, max_bytes=2_000_000):
            length = int(self.headers.get("Content-Length") or 0)
            if length > max_bytes:
                raise ValueError("Request body exceeds %d bytes." % max_bytes)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            if not raw.strip():
                return {}
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON request body must be an object.")
            return data

        def _check_csrf(self):
            token = self.headers.get("X-Hotfix-Token") or self.headers.get("X-Harness-Token") or ""
            if token != ide_state.csrf_token:
                self._send_json(403, {"ok": False, "error": "Invalid or missing session CSRF token."})
                return False
            return True

        def _serve_static(self, req_path):
            rel = req_path.lstrip("/") or "index.html"
            target = (WEB_DIR / rel).resolve()
            try:
                target.relative_to(WEB_DIR.resolve())
            except ValueError:
                self.send_error(403)
                return
            if not target.is_file():
                self.send_error(404)
                return
            data = target.read_bytes()
            ctype, _ = mimetypes.guess_type(str(target))
            self.send_response(200)
            self.send_header("Content-Type", (ctype or "application/octet-stream") + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _handle_sse(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            sub = ide_state.event_bus.subscribe()
            try:
                hello = json.dumps({"type": "connected", "data": {"ok": True}})
                self.wfile.write(("event: connected\ndata: %s\n\n" % hello).encode("utf-8"))
                self.wfile.flush()
                while True:
                    event = sub.pop(timeout_sec=15.0)
                    if event is None:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        continue
                    payload = json.dumps(event)
                    msg = "id: %d\nevent: %s\ndata: %s\n\n" % (event["seq"], event["type"], payload)
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                ide_state.event_bus.unsubscribe(sub)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if path == "/ping":
                    self._send_json(200, {"ok": True, "app": "hotfix-studio"})
                    return
                if path == "/api/events":
                    self._handle_sse()
                    return
                if path == "/api/bootstrap":
                    ws = ide_state.workspace_dir
                    cfg = vault_bridge.merge_user_config(ws)
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "csrf_token": ide_state.csrf_token,
                            "workspace_dir": ws,
                            "recent_workspaces": cfg.get("recent_workspaces") or [],
                            "catalog": catalog.build_public_catalog(user_cfg=cfg, probe_local=True),
                            "tree": workspace_fs.list_file_tree(ws),
                            "git": workspace_fs.get_git_status(ws),
                            "session": ide_state.sessions.snapshot(),
                            "modes": public_mode_catalog(),
                            "terminal": ide_state.terminal.get_state(),
                            "arena": vault_bridge.load_arena_runs(),
                            "recent_events": ide_state.event_bus.recent(40),
                        },
                    )
                    return
                if path == "/api/control-room":
                    self._send_json(200, {"ok": True, "control_room": control_room.snapshot()})
                    return
                if path == "/api/catalog":
                    probe = (qs.get("probe", ["1"])[0] != "0")
                    self._send_json(200, {"ok": True, "catalog": catalog.build_public_catalog(probe_local=probe)})
                    return
                if path == "/api/workspace/tree":
                    ws = ide_state.workspace_dir
                    self._send_json(
                        200,
                        {"ok": True, "tree": workspace_fs.list_file_tree(ws), "git": workspace_fs.get_git_status(ws)},
                    )
                    return
                if path in ("/api/workspace/file", "/api/files/read"):
                    rel = (qs.get("path") or [""])[0]
                    data = workspace_fs.read_file(ide_state.workspace_dir, rel)
                    self._send_json(200, {"ok": True, **data})
                    return
                if path in ("/api/workspace/diff", "/api/git/diff"):
                    rel = (qs.get("path") or [""])[0]
                    data = workspace_fs.get_file_diff(ide_state.workspace_dir, rel)
                    self._send_json(200, {"ok": True, **data})
                    return
                if path == "/api/git/status":
                    self._send_json(200, {"ok": True, "git": workspace_fs.get_git_status(ide_state.workspace_dir)})
                    return
                if path == "/api/session":
                    self._send_json(200, {"ok": True, "session": ide_state.sessions.snapshot()})
                    return
                if path == "/api/session/list":
                    self._send_json(200, {"ok": True, "sessions": ide_state.sessions.list_sessions()})
                    return
                if path == "/api/secrets":
                    self._send_json(200, {"ok": True, "secrets": vault_bridge.list_secret_status()})
                    return
                if path == "/api/models":
                    self._send_json(200, {"ok": True, "catalog": catalog.build_public_catalog(probe_local=False)})
                    return
                if path == "/api/themes":
                    self._send_json(200, {"ok": True, "themes": theme_catalog()})
                    return
                if path == "/api/diagnostics":
                    self._send_json(200, {"ok": True, "diagnostics": diagnostics_payload(ide_state.workspace_dir)})
                    return
                if path == "/api/sessions/events":
                    query = (qs.get("q") or [""])[0].lower()
                    kind = (qs.get("type") or [""])[0].lower()
                    try:
                        limit = int((qs.get("limit") or ["80"])[0])
                    except ValueError:
                        limit = 80
                    rows = list(reversed(ide_state.event_bus.recent(500)))
                    matched = []
                    for event in rows:
                        blob = json.dumps(event, default=str).lower()
                        event_type = str(event.get("type") or "")
                        if kind and kind not in event_type.lower() and kind not in blob:
                            continue
                        if query and query not in blob:
                            continue
                        matched.append(event)
                        if len(matched) >= max(1, min(200, limit)):
                            break
                    self._send_json(200, {"ok": True, "events": matched})
                    return
                if path == "/api/workspace/search":
                    hits = workspace_fs.search_workspace(
                        ide_state.workspace_dir,
                        (qs.get("q") or [""])[0],
                        max_hits=(qs.get("limit") or ["80"])[0],
                    )
                    self._send_json(200, {"ok": True, "hits": hits})
                    return
                if path == "/api/workspace/symbols":
                    symbols = workspace_fs.workspace_symbols(
                        ide_state.workspace_dir,
                        query=(qs.get("q") or [""])[0],
                    )
                    self._send_json(200, {"ok": True, "symbols": symbols})
                    return
                if path == "/api/git/causal_diff":
                    graph, gates = _latest_graph(ide_state.event_bus)
                    data = workspace_fs.causal_diff(ide_state.workspace_dir, work_graph=graph, verifier_gates=gates)
                    self._send_json(200, {"ok": True, **data})
                    return
                if path == "/api/checkpoints/list":
                    self._send_json(200, {"ok": True, "checkpoints": workspace_fs.list_checkpoints(ide_state.workspace_dir)})
                    return
                if path == "/api/onboarding/oauth/status":
                    self._send_json(200, {"ok": True, **ide_state.oauth})
                    return
                self._serve_static(path)
            except FileNotFoundError as exc:
                self._send_json(404, {"ok": False, "error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

        def do_POST(self):
            if not self._check_csrf():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
                ws = ide_state.workspace_dir

                if path in ("/api/workspace/open", "/api/workspace/set"):
                    if body.get("create_scratch"):
                        target_dir = workspace_fs.create_scratch_sandbox()
                    else:
                        target_dir = str(body.get("path") or "").strip() or ws
                    res = ide_state.set_workspace(target_dir)
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            **res,
                            "tree": workspace_fs.list_file_tree(res["workspace_dir"]),
                            "git": workspace_fs.get_git_status(res["workspace_dir"]),
                            "session": ide_state.sessions.snapshot(),
                        },
                    )
                    return

                if path in ("/api/workspace/file/save", "/api/files/write"):
                    res = workspace_fs.write_file(ws, body.get("path"), body.get("content", ""))
                    self._send_json(200, {**res, "git": workspace_fs.get_git_status(ws)})
                    return

                if path == "/api/workspace/file/create":
                    res = workspace_fs.create_entry(
                        ws, body.get("path"), entry_type=body.get("type", "file"), initial_content=body.get("content", "")
                    )
                    self._send_json(
                        200, {"ok": True, **res, "tree": workspace_fs.list_file_tree(ws), "git": workspace_fs.get_git_status(ws)}
                    )
                    return

                if path == "/api/workspace/file/delete":
                    res = workspace_fs.delete_entry(ws, body.get("path"))
                    self._send_json(
                        200, {"ok": True, **res, "tree": workspace_fs.list_file_tree(ws), "git": workspace_fs.get_git_status(ws)}
                    )
                    return

                if path == "/api/workspace/file/restore":
                    res = workspace_fs.restore_deleted_entry(ws, body.get("path"), body.get("undo_token"))
                    self._send_json(200, {"ok": True, **res, "tree": workspace_fs.list_file_tree(ws)})
                    return

                if path in ("/api/workspace/git/checkpoint/restore", "/api/checkpoints/restore"):
                    res = workspace_fs.restore_checkpoint(ws, body.get("checkpoint_id"))
                    self._send_json(
                        200, {"ok": True, **res, "tree": workspace_fs.list_file_tree(ws), "git": workspace_fs.get_git_status(ws)}
                    )
                    return

                if path == "/api/checkpoints/create":
                    label = body.get("label") or "manual"
                    cp = workspace_fs.create_checkpoint(ws, label=label)
                    timeline = workspace_fs.record_checkpoint(ws, cp, label=label) if cp else workspace_fs.list_checkpoints(ws)
                    self._send_json(200, {"ok": True, "checkpoint_id": cp, "checkpoints": timeline})
                    return

                if path == "/api/onboarding/probe":
                    options = list_local_provider_options(probe=True, cwd=ws)
                    public = []
                    for opt in options:
                        public.append({
                            "id": opt.get("provider") or opt.get("id"),
                            "name": opt.get("name"),
                            "base_url": opt.get("base_url"),
                            "ready": bool(opt.get("ready")),
                            "reachable": bool(opt.get("reachable")),
                            "default_model": opt.get("default_model") or "",
                            "detected_models": list(opt.get("detected_models") or [])[:8],
                        })
                    self._send_json(200, {"ok": True, "local": public})
                    return

                if path == "/api/onboarding/verify":
                    result = verify_provider_connection(
                        body.get("provider_id") or body.get("provider") or "",
                        base_url=body.get("base_url") or "",
                        api_key=body.get("api_key") or "",
                    )
                    saved = None
                    if result.get("ok") and body.get("save"):
                        saved = _persist_verified_connection(body, result)
                    public = dict(result)
                    self._send_json(200, {"ok": True, "verification": public, "saved": saved})
                    return

                if path == "/api/onboarding/oauth/start":
                    self._send_json(200, ide_state.start_openrouter_oauth())
                    return

                if path == "/api/editor/inline_transform":
                    proposal = editor_ops.propose_inline_transform(
                        ws,
                        body.get("path"),
                        body.get("instruction"),
                        body.get("start_line") or 1,
                        body.get("end_line") or body.get("start_line") or 1,
                        endpoint_id=body.get("endpoint_id") or "",
                        model_id=body.get("model_id") or "",
                    )
                    self._send_json(200, proposal)
                    return

                if path == "/api/git/apply_hunk":
                    res = workspace_fs.apply_hunk(
                        ws,
                        body.get("path"),
                        body.get("start_line") or 1,
                        body.get("end_line") or body.get("start_line") or 1,
                        body.get("replacement") if body.get("replacement") is not None else "",
                    )
                    self._send_json(200, {**res, "git": workspace_fs.get_git_status(ws)})
                    return

                if path == "/api/arena/create":
                    record = arena.create_scratch_arena_run(ws, body.get("label") or "arena", slot_id=body.get("slot_id"))
                    self._send_json(200, {"ok": True, "scratch": record})
                    return

                if path == "/api/arena/diff":
                    scratch = arena.find_arena_run(body.get("slot_id"))
                    if not scratch:
                        raise ValueError("Unknown arena slot.")
                    self._send_json(200, {"ok": True, **arena.diff_scratch_vs_origin(scratch)})
                    return

                if path == "/api/arena/adopt":
                    res = arena.adopt_scratch_changes(body.get("slot_id"))
                    self._send_json(200, {"ok": True, **res})
                    return

                if path == "/api/arena/discard":
                    res = arena.discard_scratch_copy(body.get("slot_id"))
                    ide_state.sessions.close_arena_slot(body.get("slot_id"))
                    self._send_json(200, res)
                    return

                if path == "/api/arena/session/start":
                    scratch = arena.find_arena_run(body.get("slot_id"))
                    if not scratch:
                        raise ValueError("Unknown arena slot.")
                    hub = ide_state.sessions.arena_hub(body.get("slot_id"))
                    snap = hub.start(
                        workspace_dir=scratch["path"],
                        harness_id=body.get("harness_id") or "hotfix",
                        endpoint_id=body.get("endpoint_id") or "openrouter",
                        model_id=body.get("model_id") or "",
                        mode=body.get("mode") or "agent",
                    )
                    self._send_json(200, {"ok": True, "session": snap})
                    return

                if path == "/api/arena/session/send":
                    hub = ide_state.sessions.arena_hub(body.get("slot_id"))
                    res = hub.send(body.get("text"))
                    self._send_json(200, res)
                    return

                if path == "/api/session/start":
                    snap = ide_state.sessions.start(
                        workspace_dir=ws,
                        harness_id=str(body.get("harness_id") or "hotfix"),
                        endpoint_id=str(body.get("endpoint_id") or "openrouter"),
                        model_id=str(body.get("model_id") or ""),
                        mode=body.get("mode") or None,
                        resume_session_id=body.get("session_id") or None,
                    )
                    self._send_json(200, {"ok": True, "session": snap})
                    return

                if path == "/api/session/send":
                    ide_state.sessions.ensure(
                        workspace_dir=ws,
                        harness_id=str(body.get("harness_id") or "hotfix"),
                        endpoint_id=str(body.get("endpoint_id") or "openrouter"),
                        model_id=str(body.get("model_id") or ""),
                        mode=body.get("mode") or None,
                    )
                    res = ide_state.sessions.send(body.get("text"), pinned_files=body.get("pinned_files") or [])
                    self._send_json(200, res)
                    return

                if path == "/api/session/stop":
                    self._send_json(200, ide_state.sessions.stop())
                    return

                if path == "/api/session/answer":
                    self._send_json(200, ide_state.sessions.answer(body.get("id"), body.get("value")))
                    return

                if path == "/api/session/mode":
                    self._send_json(200, ide_state.sessions.set_mode(body.get("mode")))
                    return

                if path == "/api/session/load":
                    snap = ide_state.sessions.load_session(str(body.get("session_id") or ""))
                    self._send_json(200, {"ok": True, "session": snap})
                    return

                if path == "/api/session/new":
                    self._send_json(200, {"ok": True, "session": ide_state.sessions.new_session()})
                    return

                if path == "/api/session/close":
                    ide_state.sessions.close()
                    self._send_json(200, {"ok": True, "session": ide_state.sessions.snapshot()})
                    return

                if path == "/api/terminal/run":
                    res = ide_state.terminal.run_command(ws, body.get("command", ""))
                    self._send_json(200, res)
                    return

                if path == "/api/terminal/interrupt":
                    self._send_json(200, {"ok": True, **ide_state.terminal.interrupt()})
                    return

                if path == "/api/terminal/clear":
                    ide_state.terminal.clear()
                    self._send_json(200, {"ok": True})
                    return

                if path in ("/api/secrets/set", "/api/settings/secret"):
                    vault_bridge.save_vault_secret(body.get("name") or body.get("slot"), body.get("value", ""))
                    self._send_json(200, {"ok": True, "secrets": vault_bridge.list_secret_status()})
                    return

                if path == "/api/secrets/delete":
                    vault_bridge.delete_vault_secret(body.get("name"))
                    self._send_json(200, {"ok": True, "secrets": vault_bridge.list_secret_status()})
                    return

                if path == "/api/settings/config":
                    cfg = vault_bridge.save_merged_user_config(body, cwd=ws)
                    self._send_json(200, {"ok": True, "catalog": catalog.build_public_catalog(user_cfg=cfg)})
                    return

                if path == "/api/settings/endpoints/upsert":
                    ep = body.get("endpoint") or {}
                    check = vault_bridge.validate_endpoint_profile(ep)
                    if not check["ok"]:
                        self._send_json(400, {"ok": False, "error": "; ".join(check["violations"])})
                        return
                    cfg = vault_bridge.merge_user_config(ws)
                    custom = [item for item in (cfg.get("custom_endpoints") or []) if item.get("id") != ep.get("id")]
                    custom.append(ep)
                    vault_bridge.save_merged_user_config({"custom_endpoints": custom}, cwd=ws)
                    self._send_json(200, {"ok": True, "catalog": catalog.build_public_catalog()})
                    return

                self._send_json(404, {"ok": False, "error": "Unknown endpoint: " + path})
            except FileExistsError as exc:
                self._send_json(409, {"ok": False, "error": str(exc)})
            except FileNotFoundError as exc:
                self._send_json(404, {"ok": False, "error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except RuntimeError as exc:
                self._send_json(409, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

        def do_PUT(self):
            self.do_POST()

        def do_DELETE(self):
            self.do_POST()

    return StudioHandler


def create_server(workspace_dir, port=8765, host="127.0.0.1"):
    state = IDEState(workspace_dir)
    handler_cls = make_handler_class(state)
    httpd = ThreadingHTTPServer((host, int(port)), handler_cls)
    return httpd, state


def _latest_graph(event_bus):
    """Pull the newest work graph and verifier gates out of the SSE history."""
    graph = None
    gates = []
    for event in reversed(event_bus.recent(400)):
        data = event.get("data") or {}
        inner = data.get("event") if isinstance(data.get("event"), dict) else data
        etype = str(inner.get("type") or event.get("type") or "")
        if graph is None and etype in ("hotfix_work_graph", "tfc_work_graph") and inner.get("graph"):
            graph = inner.get("graph")
        if etype in ("hotfix_verifier_gate", "tfc_verifier_gate"):
            gates.append(inner)
    return graph, gates


def _persist_verified_connection(body, verification):
    """Save a connection the live handshake already accepted. Never returns the key."""
    provider = str(body.get("provider_id") or body.get("provider") or "").strip()
    base_url = str(body.get("base_url") or "").strip()
    api_key = str(body.get("api_key") or "")
    model_id = str(body.get("model_id") or "default").strip() or "default"
    if provider == "openrouter" or "openrouter.ai" in base_url:
        if api_key:
            activate_openrouter_key(api_key, config={"default_provider": "openrouter", "default_model": model_id})
        return {"provider": "openrouter", "model": model_id}
    if base_url:
        slot = str(body.get("api_key_slot") or "").strip()
        if api_key and slot:
            save_credential(slot, api_key)
        saved = save_custom_local_provider(
            provider or "local-custom",
            base_url,
            model_id,
            name=str(body.get("name") or ""),
            api_key_slot=slot,
        )
        return saved
    return {"provider": provider, "models": verification.get("models") or []}


def diagnostics_payload(workspace_dir):
    """Versions and source roots for the Settings environment tab. No secrets."""
    import sys

    from hotfix_harness import __version__ as harness_version
    from hotfix_harness.tools.common import coder_package_root, harness_package_root, studio_package_root
    from hotfix_studio import __version__ as studio_version

    thoughtflow_version = ""
    try:
        import thoughtflow

        thoughtflow_version = str(getattr(thoughtflow, "__version__", "") or "")
    except Exception:
        thoughtflow_version = ""
    return {
        "python": sys.version.split()[0],
        "studio_version": studio_version,
        "harness_version": harness_version,
        "thoughtflow_version": thoughtflow_version,
        "workspace_dir": str(workspace_dir),
        "self_root": harness_package_root(),
        "coder_root": coder_package_root() or "",
        "studio_root": studio_package_root() or "",
    }


def doctor_report(workspace_dir="."):
    """Read-only health lines for ``hotfix-studio --doctor``.

    A missing local model server is a warning, not a failure. Python below
    3.12 is a failure. Secret values are never printed.
    """
    import sys

    lines = []
    ok = True
    if sys.version_info < (3, 12):
        lines.append("[FAIL] Python %s is older than 3.12." % sys.version.split()[0])
        ok = False
    else:
        lines.append("[OK] Python %s." % sys.version.split()[0])
    facts = diagnostics_payload(workspace_dir)
    lines.append("[OK] hotfix-studio %s, hotfix-harness %s." % (facts["studio_version"], facts["harness_version"]))
    if facts["studio_root"]:
        lines.append("[OK] @studio/ %s" % facts["studio_root"])
    else:
        lines.append("[WARN] hotfix_studio package root was not found.")
    try:
        import socket

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.close()
        lines.append("[OK] Loopback bind is available.")
    except OSError as exc:
        lines.append("[FAIL] Cannot bind 127.0.0.1 (%s)." % exc)
        ok = False
    room = control_room.snapshot()
    mlx = room.get("mlx_local") or {}
    if mlx.get("reachable"):
        lines.append("[OK] Local MLX on port %s (%s)." % (mlx.get("port"), mlx.get("model") or "no model name"))
    else:
        lines.append("[WARN] No MLX server on the configured local port. That is fine if you use a cloud key.")
    for row in room.get("credentials") or []:
        if row.get("found"):
            lines.append("[OK] %s is set (%s)." % (row.get("name"), row.get("source") or "stored"))
        else:
            lines.append("[WARN] %s is not set." % row.get("name"))
    return {"ok": ok, "lines": lines}


def self_check(workspace_dir="."):
    ws = str(Path(workspace_dir).expanduser().resolve())
    cfg = vault_bridge.merge_user_config(ws)
    cat = catalog.build_public_catalog(user_cfg=cfg, probe_local=False)
    return {
        "ok": True,
        "app": "hotfix-studio",
        "workspace_dir": ws,
        "harness_count": len(cat.get("harnesses") or []),
        "model_count": len(cat.get("models") or []),
        "hotfix_home": "~/.hotfix",
    }