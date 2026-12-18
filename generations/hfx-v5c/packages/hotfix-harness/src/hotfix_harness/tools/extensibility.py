"""Typed conversational extensibility tools (`manage_mcp`, `manage_capability`, `manage_workspace_trust`).

Gives the interactive Strategist first-class structured tools to onboard MCP servers,
collect missing secrets via masked UI prompts straight into ``0600`` ``~/.hotfix/secrets.json``
(zero plaintext secrets in ``MEMORY``), author/hot-reload ``skill``, ``rule``, ``agent``,
``tool``, ``hook``, and ``policy`` capabilities with ``ask_user`` preview cards, and inspect
or request workspace trust.
"""

import json
import os

from thoughtflow import TOOL

from hotfix_harness.config import hotfix_home, project_hotfix_dir, project_legacy_tfc_dir
from hotfix_harness.ext.capabilities import CAPABILITY_KINDS, resolve_capability_path
from hotfix_harness.ext.importer import discover_external_mcp_servers
from hotfix_harness.sovereignty import AuditLedger, is_repo_trusted, revoke_repo_trust, trust_repo
from hotfix_harness.sovereignty.redact import redact_object
from hotfix_harness.tools.mcp_router import find_missing_secrets, normalize_mcp_spec_entry


CAPABILITY_APPROVE_CHOICE = "Approve & Hot-Reload"
CAPABILITY_REVISE_CHOICE = "Revise"
CAPABILITY_CANCEL_CHOICE = "Cancel"
TRUST_APPROVE_CHOICE = "Trust this workspace"
TRUST_CANCEL_CHOICE = "Keep untrusted"


def _mcp_json_path_for_scope(session, scope="user"):
    """Return ``mcp.json`` file path for ``scope`` ('user' or 'project')."""
    sc = "project" if str(scope or "").strip().lower() == "project" else "user"
    if sc == "project":
        return os.path.join(project_hotfix_dir(session.cwd), "mcp.json"), sc
    hfx_home = os.path.abspath(session.home_dir or hotfix_home())
    return os.path.join(hfx_home, "mcp.json"), sc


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


def _scan_untrusted_project_extensions(cwd):
    """List files present under ``<cwd>/.hotfix/`` or ``<cwd>/.tfc/`` so trust requests are transparent."""
    found = []
    for base in (project_hotfix_dir(cwd), project_legacy_tfc_dir(cwd)):
        if not os.path.isdir(base):
            continue
        for sub in ("rules", "skills", "agents", "tools", "mcp.json", "hooks.json", "policy.json"):
            target = os.path.join(base, sub)
            if os.path.isfile(target):
                rel = os.path.relpath(target, cwd).replace(os.sep, "/")
                if rel not in found:
                    found.append(rel)
            elif os.path.isdir(target):
                for root, _dirs, files in os.walk(target):
                    for fn in sorted(files):
                        if fn.startswith("."):
                            continue
                        rel = os.path.relpath(os.path.join(root, fn), cwd).replace(os.sep, "/")
                        if rel not in found:
                            found.append(rel)
    return found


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
    ):
        act = str(action or "list").strip().lower()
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
                    "error": "Workspace is untrusted; call manage_workspace_trust(action='request_trust') first or use scope='user'.",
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

            doc = _read_mcp_json(mcp_path)
            doc.setdefault("mcpServers", {})[srv_name] = entry
            _write_mcp_json(mcp_path, doc)

            spec = normalize_mcp_spec_entry(srv_name, entry, source=mcp_path, home_dir=hfx_home)
            if mgr is not None:
                mgr.register_entry(spec)
            session.sync_mcp_servers()

            missing = find_missing_secrets(entry, home_dir=hfx_home)
            if missing and prompt_missing_secret and callable(suspend_fn):
                sec_key = missing[0]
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
                    "server": srv_name,
                    "status": "missing_secret",
                    "missing_secrets": missing,
                    "prompted_secret": sec_key,
                    "config_path": mcp_path,
                }, indent=2, sort_keys=True)

            status_row = mgr.connect_one(srv_name) if mgr is not None else {"name": srv_name, "status": "idle"}
            session.sync_mcp_servers()
            return json.dumps(redact_object({
                "ok": True,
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
            session.sync_mcp_servers()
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
                session.sync_mcp_servers()
                return json.dumps(redact_object({"ok": row.get("status") == "connected", "connection": row}), indent=2, sort_keys=True)
            rows = mgr.connect_all(background=False)
            session.sync_mcp_servers()
            return json.dumps(redact_object({"ok": True, "servers": rows}), indent=2, sort_keys=True)

        return json.dumps({"ok": False, "error": "Unknown manage_mcp action %r." % act})

    return TOOL(
        name="manage_mcp",
        description=(
            "Discover, configure, test, and live-connect MCP servers (`list`, `discover_external`, "
            "`add`, `remove`, `test_connect`, `reconnect`). Scans Cursor/Claude MCP configs safely "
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
            },
            "required": ["action"],
        },
        fn=_run_manage_mcp,
    )


def make_manage_capability_tool(session, suspend_fn=None):
    """Build ``manage_capability`` (`list | propose | install | remove` across all 6 capability kinds)."""

    def _run_manage_capability(
        action="list",
        kind="skill",
        name="",
        content="",
        scope="user",
        rationale="",
        proposal_id="",
    ):
        act = str(action or "list").strip().lower()

        if act == "list":
            return json.dumps(redact_object(session.introspect_extensions()), indent=2, sort_keys=True)

        if act in ("propose", "install"):
            staged = session.capability_manager.stage_proposal(
                kind=kind,
                name=name,
                content=content,
                scope=scope,
                rationale=rationale,
            )
            if not staged.get("ok"):
                return json.dumps(staged, indent=2, sort_keys=True)

            pid = staged["proposal_id"]
            htok = session.capability_manager.active_human_turn_token()
            if htok:
                committed = session.capability_manager.commit_proposal(pid, human_turn_token=htok)
                if committed.get("ok"):
                    session.hot_reload_extensions()
                return json.dumps(redact_object(committed), indent=2, sort_keys=True)

            if callable(suspend_fn):
                preview = str(content or "").strip()
                if len(preview) > 600:
                    preview = preview[:600] + "\n... [truncated preview]"
                question = (
                    "Install %s '%s' (%s scope -> %s)?\n\n%s"
                    % (staged["kind"], staged["name"], staged["scope"], staged["target_path"], preview)
                )
                suspend_fn(
                    question,
                    [CAPABILITY_APPROVE_CHOICE, CAPABILITY_REVISE_CHOICE, CAPABILITY_CANCEL_CHOICE],
                    extra={
                        "kind": "capability_approval",
                        "proposal_id": pid,
                        "capability_kind": staged["kind"],
                        "capability_name": staged["name"],
                        "target_path": staged["target_path"],
                    },
                )
            return json.dumps(redact_object(staged), indent=2, sort_keys=True)

        if act == "commit" and proposal_id:
            htok = session.capability_manager.active_human_turn_token()
            committed = session.capability_manager.commit_proposal(proposal_id, human_turn_token=htok)
            if committed.get("ok"):
                session.hot_reload_extensions()
            return json.dumps(redact_object(committed), indent=2, sort_keys=True)

        if act == "remove":
            sc = "project" if str(scope or "").strip().lower() == "project" else "user"
            target_path, _ = resolve_capability_path(
                str(kind or "").strip().lower(),
                str(name or "").strip().lower(),
                scope=sc,
                cwd=session.cwd,
                home_dir=session.home_dir,
            )
            if os.path.isfile(target_path):
                os.remove(target_path)
                session.hot_reload_extensions()
                return json.dumps({"ok": True, "removed": target_path}, indent=2)
            return json.dumps({"ok": False, "error": "Capability file not found: %s" % target_path}, indent=2)

        return json.dumps({"ok": False, "error": "Unknown manage_capability action %r." % act})

    return TOOL(
        name="manage_capability",
        description=(
            "List, propose/install, or remove Hotfix extensions (`skill`, `rule`, `agent`, `tool`, "
            "`hook`, `policy`) in `user` (`~/.hotfix/`) or `project` (`.hotfix/`) scope with live "
            "approval preview and instant hot-reload."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "propose", "install", "commit", "remove"]},
                "kind": {"type": "string", "enum": list(CAPABILITY_KINDS)},
                "name": {"type": "string", "description": "Slug matching ^[a-z0-9][a-z0-9_-]{0,63}$."},
                "content": {"type": "string", "description": "Markdown (with frontmatter), Python tool source, or hook/policy JSON."},
                "scope": {"type": "string", "enum": ["user", "project"]},
                "rationale": {"type": "string"},
                "proposal_id": {"type": "string"},
            },
            "required": ["action"],
        },
        fn=_run_manage_capability,
    )


def make_manage_workspace_trust_tool(session, suspend_fn=None):
    """Build ``manage_workspace_trust`` (`status | request_trust | revoke`)."""

    def _run_manage_trust(action="status"):
        act = str(action or "status").strip().lower()
        ext_files = _scan_untrusted_project_extensions(session.cwd)

        if act == "status":
            return json.dumps({
                "ok": True,
                "cwd": session.cwd,
                "trusted": bool(session.trusted),
                "project_extension_files": ext_files,
            }, indent=2, sort_keys=True)

        if act == "request_trust":
            if session.trusted:
                return json.dumps({"ok": True, "cwd": session.cwd, "trusted": True, "already_trusted": True}, indent=2)
            htok = session.capability_manager.active_human_turn_token()
            if htok:
                session.grant_workspace_trust()
                return json.dumps({"ok": True, "cwd": session.cwd, "trusted": True, "reloaded": True}, indent=2)
            if callable(suspend_fn):
                listing = ", ".join(ext_files[:8]) if ext_files else "(no existing .hotfix files)"
                suspend_fn(
                    "Trust workspace %s so project-scoped .hotfix extensions (%s) can load?" % (session.cwd, listing),
                    [TRUST_APPROVE_CHOICE, TRUST_CANCEL_CHOICE],
                    extra={"kind": "workspace_trust_approval", "cwd": session.cwd, "files": ext_files},
                )
            return json.dumps({
                "ok": True,
                "pending_approval": True,
                "cwd": session.cwd,
                "project_extension_files": ext_files,
            }, indent=2, sort_keys=True)

        if act == "revoke":
            hfx_home = os.path.abspath(session.home_dir or hotfix_home())
            revoke_repo_trust(session.cwd, ledger=AuditLedger(home_dir=hfx_home), home_dir=hfx_home)
            session.trusted = False
            session.capability_manager.trusted = False
            session.agent_registry.trusted = False
            session.policy_engine.trusted = False
            session.hook_bus.trusted = False
            session.hot_reload_extensions()
            return json.dumps({"ok": True, "cwd": session.cwd, "trusted": False}, indent=2)

        return json.dumps({"ok": False, "error": "Unknown manage_workspace_trust action %r." % act})

    return TOOL(
        name="manage_workspace_trust",
        description="Inspect workspace trust status and pending `.hotfix/` extensions, request user trust approval, or revoke trust.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "request_trust", "revoke"]},
            },
            "required": ["action"],
        },
        fn=_run_manage_trust,
    )
