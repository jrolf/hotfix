"""MCP servers from chat: status, search, call, and ``manage_mcp``.

Ported from Hotfix. A server is verified before it is written to ``mcp.json``,
a missing key is asked for in the masked prompt, and connections stay lazy:
nothing is contacted until the model looks at or calls a server.
"""

import json
import os

from thoughtflow import TOOL

from hotfix_harness.config import hotfix_home, project_hotfix_dir
from hotfix_harness.extras.interact import adapt_asking
from hotfix_harness.extras.toolkit import adapt
from hotfix_harness.sovereignty.redact import redact_object
from hotfix_harness.sovereignty.vault import resolve_refs
from hotfix_harness.tools.mcp_router import (
    MCPConnectionManager,
    classify_mcp_error,
    connect_mcp_server,
    describe_mcp_target,
    entries_share_target,
    find_missing_secrets,
    load_mcp_specs,
    make_mcp_call_tool,
    make_mcp_search_tools_tool,
    make_mcp_status_tool,
    normalize_mcp_spec_entry,
)
from hotfix_harness.extras.importer import discover_external_mcp_servers


def _mcp_json_path_for_scope(session, scope="user"):
    """Return ``mcp.json`` file path for ``scope`` ('user' or 'project')."""
    sc = "project" if str(scope or "").strip().lower() == "project" else "user"
    if sc == "project":
        return os.path.join(project_hotfix_dir(session.cwd), "mcp.json"), sc
    hfx_home = os.path.abspath(session.home_dir or hotfix_home())
    return os.path.join(hfx_home, "mcp.json"), sc


def _configured_server_targets(path):
    """Return ``[(server_name, entry), ...]`` from one ``mcp.json`` without side effects."""
    doc = _read_mcp_json(path)
    servers = doc.get("mcpServers")
    if not isinstance(servers, dict):
        return []
    return [(str(name), entry) for name, entry in servers.items() if isinstance(entry, dict)]


def _remember_pending_mcp_add(session, server_name, config_path, entry):
    """Record one verified-after-secret add so the resumed turn can finish it.

    A server whose secret is not yet registered cannot be verified, and an unverified
    server must not be written. Remembering ``(path, entry)`` across the suspension lets
    the resumed turn prove the handshake and then write the entry, which keeps the rule
    "only a server that has answered is allowed into the configuration" true in both the
    plain and the missing-secret paths.
    """
    pending = getattr(session, "_pending_mcp_adds", None)
    if pending is None:
        pending = {}
        session._pending_mcp_adds = pending
    pending[str(server_name)] = {"path": config_path, "entry": dict(entry or {})}


def complete_pending_mcp_add(session, server_name):
    """Verify and persist a remembered add after its secret was saved.

    Returns a short human note for the resumed turn, or ``""`` when nothing was pending.
    The verification failure is reported in the note instead of raising, because the
    secret save already succeeded and the person's turn must continue.
    """
    pending = getattr(session, "_pending_mcp_adds", None) or {}
    record = pending.pop(str(server_name), None)
    if not record:
        return ""
    mcp_path = record["path"]
    entry = record["entry"]
    hfx_home = os.path.abspath(session.home_dir or hotfix_home())
    mgr = getattr(session, "mcp_manager", None)
    spec = normalize_mcp_spec_entry(server_name, entry, source=mcp_path, home_dir=hfx_home)
    try:
        connected = _verify_mcp_entry(session, spec)
    except Exception as exc:
        if mgr is not None:
            mgr.register_entry(spec)
        return "MCP server '%s' still did not answer after the secret was saved (%s); nothing was written." % (
            server_name,
            exc,
        )
    doc = _read_mcp_json(mcp_path)
    doc.setdefault("mcpServers", {})[str(server_name)] = entry
    _write_mcp_json(mcp_path, doc)
    if mgr is not None:
        connected["source"] = mcp_path
        connected["spec"] = spec
        mgr.register_entry(connected)
    tool_count = len(connected.get("tools") or [])
    return "MCP server '%s' verified and saved to %s (%d tools)." % (server_name, mcp_path, tool_count)


def _verify_mcp_entry(session, spec, timeout=None):
    """Attempt the live MCP handshake for ``spec`` and return the connected record.

    Runs before anything is written to ``mcp.json`` so a dead URL never leaves an entry
    behind. The caller registers the returned record with the session's manager, which is
    what makes the server usable in the same turn it was added.
    """
    mgr = getattr(session, "mcp_manager", None)
    factory = getattr(mgr, "client_factory", None) if mgr is not None else None
    effective_timeout = int(timeout or (getattr(mgr, "timeout", 10) if mgr is not None else 10))
    return connect_mcp_server(spec, timeout=effective_timeout, client_factory=factory)


def _read_mcp_json(path):
    if not os.path.isfile(path):
        return {"mcpServers": {}}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"mcpServers": {}}


def _write_mcp_json(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(tmp, path)


def make_manage_mcp_tool(session, suspend_fn=None):
    """Build ``manage_mcp`` (`list | discover_external | add | remove | test_connect | reconnect`)."""

    def _run_manage_mcp(
        action="list",
        name="",
        scope="user",
        url="",
        command="",
        args=None,
        env=None,
        headers=None,
        mode="auto",
        prompt_missing_secret=True,
        save_disconnected=False,
    ):
        act = str(action or "list").strip().lower()
        # A vault reference (hfx-secret-XXXX) in headers or env stands for the pasted value.
        from hotfix_harness.sovereignty.vault import resolve_refs

        if isinstance(headers, dict):
            headers = {k: resolve_refs(v) for k, v in headers.items()}
        if isinstance(env, dict):
            env = {k: resolve_refs(v) for k, v in env.items()}
        hfx_home = os.path.abspath(session.home_dir or hotfix_home())
        mgr = getattr(session, "mcp_manager", None)

        if act == "list":
            rows = mgr.status_rows() if mgr is not None else []
            return json.dumps({"ok": True, "servers": rows}, indent=2, sort_keys=True)

        if act == "discover_external":
            user_home = getattr(session, "_external_user_home", None)
            found = discover_external_mcp_servers(cwd=session.cwd, user_home=user_home, hotfix_home_dir=hfx_home)
            return json.dumps(redact_object({"ok": True, **found}), indent=2, sort_keys=True)

        if act == "add":
            srv_name = str(name or "").strip()
            if not srv_name:
                return json.dumps({"ok": False, "error": "'name' is required for action='add'."})
            if not url and not command:
                return json.dumps({"ok": False, "error": "Either 'url' or 'command' is required for action='add'."})
            mcp_path, resolved_scope = _mcp_json_path_for_scope(session, scope=scope)
            if resolved_scope == "project" and not session.trusted:
                return json.dumps({
                    "ok": False,
                    "error": "Workspace is untrusted; ask the person to trust it, or use scope='user'.",
                })

            entry = {"mode": str(mode or "auto")}
            if url:
                entry["url"] = str(url)
            if command:
                entry["command"] = str(command)
            if args:
                entry["args"] = [str(a) for a in args]
            if isinstance(env, dict) and env:
                entry["env"] = {str(k): str(v) for k, v in env.items()}
            if isinstance(headers, dict) and headers:
                entry["headers"] = {str(k): str(v) for k, v in headers.items()}

            # 1. A duplicate adds nothing. Check the live manager first (a server connected
            #    under another name), then the target config file (an entry left from an
            #    earlier session that never connected).
            duplicate_name = ""
            if mgr is not None:
                duplicate_name = mgr.find_duplicate_target(url=url, command=command, args=args)
            if not duplicate_name:
                for existing_name, existing_entry in _configured_server_targets(mcp_path):
                    if entries_share_target(existing_entry, entry):
                        duplicate_name = existing_name
                        break
            if duplicate_name:
                return json.dumps(redact_object({
                    "ok": True,
                    "written": False,
                    "duplicate": True,
                    "server": duplicate_name,
                    "requested_name": srv_name,
                    "message": (
                        "%r already targets that endpoint (as %r); nothing was written. Call "
                        "mcp_call with server=%r, or remove that server first if you meant to "
                        "replace it." % (srv_name, duplicate_name, duplicate_name)
                    ),
                }), indent=2, sort_keys=True)

            # 2. A secret the specification refers to must be registered before the
            #    handshake can possibly succeed. Asking for it first keeps the turn cost
            #    at one prompt instead of a failed connect followed by a prompt. The entry
            #    is remembered but not yet written: it reaches mcp.json only after a
            #    handshake succeeds, which is the same rule as the dead-URL case.
            missing = find_missing_secrets(entry, home_dir=hfx_home)
            if missing and prompt_missing_secret and callable(suspend_fn):
                sec_key = missing[0]
                spec = normalize_mcp_spec_entry(srv_name, entry, source=mcp_path, home_dir=hfx_home)
                if mgr is not None:
                    mgr.register_entry(spec)
                _remember_pending_mcp_add(session, srv_name, mcp_path, entry)
                suspend_fn(
                    "Enter value for secret %s (saved directly to ~/.hotfix/secrets.json with mode 0600, never stored in chat memory):"
                    % sec_key,
                    None,
                    extra={
                        "kind": "secret_input",
                        "secret_name": sec_key,
                        "mcp_server": srv_name,
                        "masked": True,
                    },
                )
                return json.dumps({
                    "ok": True,
                    "written": False,
                    "server": srv_name,
                    "status": "missing_secret",
                    "missing_secrets": missing,
                    "prompted_secret": sec_key,
                    "config_path": mcp_path,
                }, indent=2, sort_keys=True)

            # 3. Verify before persisting. The entry reaches mcp.json only after the server
            #    has answered, so a dead URL leaves the file byte-identical. save_disconnected
            #    is the explicit escape hatch for a server the person knows is offline.
            spec = normalize_mcp_spec_entry(srv_name, entry, source=mcp_path, home_dir=hfx_home)
            try:
                connected = _verify_mcp_entry(session, spec)
            except Exception as exc:
                if not bool(save_disconnected):
                    return json.dumps(redact_object({
                        "ok": False,
                        "written": False,
                        "server": srv_name,
                        "target": describe_mcp_target(entry)[1],
                        "error": str(exc),
                        "status": classify_mcp_error(exc),
                        "message": "The handshake failed, so nothing was written to %s." % mcp_path,
                    }), indent=2, sort_keys=True)
                connected = None

            doc = _read_mcp_json(mcp_path)
            doc.setdefault("mcpServers", {})[srv_name] = entry
            _write_mcp_json(mcp_path, doc)

            if connected is not None and mgr is not None:
                connected["source"] = mcp_path
                # The connected record carries no url or command; the normalized spec
                # travels with it so mcp_status can still name the target afterwards.
                connected["spec"] = spec
                mgr.register_entry(connected)
            elif mgr is not None:
                mgr.register_entry(spec)

            if connected is None:
                return json.dumps(redact_object({
                    "ok": True,
                    "written": True,
                    "server": srv_name,
                    "config_path": mcp_path,
                    "connection": {"name": srv_name, "status": "unreachable"},
                }), indent=2, sort_keys=True)

            status_row = mgr.status_row(srv_name) if mgr is not None else {
                "name": srv_name,
                "status": "connected",
                "tools_count": len(connected.get("tools") or []),
            }
            return json.dumps(redact_object({
                "ok": True,
                "written": True,
                "server": srv_name,
                "config_path": mcp_path,
                "connection": status_row,
            }), indent=2, sort_keys=True)

        if act == "remove":
            srv_name = str(name or "").strip()
            if not srv_name:
                return json.dumps({"ok": False, "error": "'name' is required for action='remove'."})
            mcp_path, _ = _mcp_json_path_for_scope(session, scope=scope)
            doc = _read_mcp_json(mcp_path)
            removed_cfg = doc.get("mcpServers", {}).pop(srv_name, None) is not None
            if removed_cfg:
                _write_mcp_json(mcp_path, doc)
            removed_live = mgr.remove_server(srv_name) if mgr is not None else False
            return json.dumps({"ok": True, "name": srv_name, "removed": bool(removed_cfg or removed_live)}, indent=2)

        if act in ("test_connect", "reconnect"):
            if mgr is None:
                return json.dumps({"ok": False, "error": "MCPConnectionManager is not initialized."})
            srv_name = str(name or "").strip()
            if srv_name:
                row = mgr.connect_one(srv_name)
                if row.get("status") == "missing_secret" and row.get("missing_secrets") and prompt_missing_secret and callable(suspend_fn):
                    sec_key = row["missing_secrets"][0]
                    suspend_fn(
                        "Enter value for secret %s (saved directly to ~/.hotfix/secrets.json with mode 0600):"
                        % sec_key,
                        None,
                        extra={"kind": "secret_input", "secret_name": sec_key, "mcp_server": srv_name, "masked": True},
                    )
                return json.dumps(redact_object({"ok": row.get("status") == "connected", "connection": row}), indent=2, sort_keys=True)
            rows = mgr.connect_all(background=False)
            return json.dumps(redact_object({"ok": True, "servers": rows}), indent=2, sort_keys=True)

        return json.dumps({"ok": False, "error": "Unknown manage_mcp action %r." % act})

    return TOOL(
        name="manage_mcp",
        description=(
            "Discover, configure, test, and live-connect MCP servers (`list`, `discover_external`, "
            "`add`, `remove`, `test_connect`, `reconnect`). `add` verifies the live handshake before "
            "writing, refuses a server that already targets the same endpoint, and leaves `mcp.json` "
            "untouched when the handshake fails; pass `save_disconnected=true` only when you mean to "
            "keep an entry for a server you know is offline. Scans Cursor/Claude MCP configs safely "
            "and prompts for missing secrets via masked input straight into `0600` `~/.hotfix/secrets.json`."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "discover_external", "add", "remove", "test_connect", "reconnect"],
                },
                "name": {"type": "string", "description": "MCP server name (for add/remove/test_connect/reconnect)."},
                "scope": {"type": "string", "enum": ["user", "project"], "description": "Config scope (default 'user')."},
                "url": {"type": "string", "description": "HTTP/SSE MCP endpoint URL."},
                "command": {"type": "string", "description": "Stdio MCP executable command."},
                "args": {"type": "array", "items": {"type": "string"}, "description": "Stdio command arguments."},
                "env": {"type": "object", "description": "Environment map (use '${SECRET_NAME}' placeholders for secrets)."},
                "headers": {"type": "object", "description": "HTTP headers (use '${SECRET_NAME}' placeholders for tokens)."},
                "mode": {"type": "string", "enum": ["auto", "direct", "gateway"]},
                "prompt_missing_secret": {"type": "boolean"},
                "save_disconnected": {
                    "type": "boolean",
                    "description": "Add despite a failed handshake. Default false: nothing is written unless the server answers.",
                },
            },
            "required": ["action"],
        },
        fn=_run_manage_mcp,
    )

def register(session, cwd, home_dir):
    """Attach the MCP tools to ``session``; return the function that closes connections."""
    specs = list(session.config.get("mcp_servers") or [])
    specs.extend(load_mcp_specs(cwd=cwd, trusted=session.trusted, home_dir=home_dir))
    timeout = int(session.config.get("mcp_handshake_timeout_seconds") or 10)
    manager = MCPConnectionManager(specs=specs, home_dir=home_dir, timeout=timeout)
    session.mcp_manager = manager
    runtime_ctx = {}

    def _servers():
        return {server["name"]: server for server in manager.ensure_connected()}

    read_entries = [
        adapt(make_mcp_status_tool(manager), parallel=True),
        adapt(make_mcp_search_tools_tool(manager), parallel=True),
    ]
    call_entry = adapt(make_mcp_call_tool(_servers, runtime_ctx), mutating=True)
    manage_entry = adapt_asking(session, lambda suspend_fn: make_manage_mcp_tool(session, suspend_fn), mutating=True)

    def _tools(agent, mode):
        entries = read_entries + [call_entry]
        if agent["depth"] == 0:
            entries.append(manage_entry)
        return entries

    session.extra_providers.append(_tools)

    # A key requested by manage_mcp finishes the pending add once it is saved.
    save_secret = session.resume_handlers["secret_input"]

    def _resume(pending, text):
        note = save_secret(pending, text)
        server = pending.get("mcp_server")
        if server and note.startswith("[Secret "):
            done = complete_pending_mcp_add(session, server)
            if done:
                note = "%s\n[%s]" % (note, done)
        return note

    session.resume_handlers["secret_input"] = _resume
    return manager.close_all
