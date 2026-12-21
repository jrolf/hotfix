"""Typed conversational extensibility tools (`manage_mcp`, `manage_capability`, `manage_workspace_trust`).

Gives the interactive Strategist first-class structured tools to onboard MCP servers,
collect missing secrets via masked UI prompts straight into ``0600`` ``~/.hotfix/secrets.json``
(zero plaintext secrets in ``MEMORY``), author/hot-reload ``skill``, ``rule``, ``agent``,
``tool``, ``hook``, and ``policy`` capabilities with ``ask_user`` preview cards, discover
and import the skills, rules, agents, commands, and MCP configs that Cursor and Claude
Code already keep on the machine (``discover_external`` / ``import_external``), and
inspect or request workspace trust.
"""

import json
import os

from thoughtflow import TOOL

from hotfix_harness.config import hotfix_home, project_hotfix_dir, project_legacy_tfc_dir
from hotfix_harness.ext.capabilities import CAPABILITY_KINDS, resolve_capability_path
from hotfix_harness.ext.importer import apply_import, discover_external_mcp_servers, summarize_external
from hotfix_harness.sovereignty import AuditLedger, is_repo_trusted, revoke_repo_trust, trust_repo
from hotfix_harness.sovereignty.redact import redact_object
from hotfix_harness.tools.mcp_router import (
    classify_mcp_error,
    describe_mcp_target,
    entries_share_target,
    find_missing_secrets,
    normalize_mcp_spec_entry,
)


CAPABILITY_APPROVE_CHOICE = "Approve & Hot-Reload"
CAPABILITY_REVISE_CHOICE = "Revise"
CAPABILITY_CANCEL_CHOICE = "Cancel"
IMPORT_APPROVE_CHOICE = "Import"
IMPORT_CANCEL_CHOICE = "Cancel"
TRUST_APPROVE_CHOICE = "Trust this workspace"
TRUST_CANCEL_CHOICE = "Keep untrusted"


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
    session.sync_mcp_servers()
    tool_count = len(connected.get("tools") or [])
    return "MCP server '%s' verified and saved to %s (%d tools)." % (server_name, mcp_path, tool_count)


def _verify_mcp_entry(session, spec, timeout=None):
    """Attempt the live MCP handshake for ``spec`` and return the connected record.

    Runs before anything is written to ``mcp.json`` so a dead URL never leaves an entry
    behind. The caller registers the returned record with the session's manager, which is
    what makes the server usable in the same turn it was added.
    """
    from hotfix_harness.tools.mcp_router import connect_mcp_server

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


def _scan_untrusted_project_extensions(cwd):
    """List files present under ``<cwd>/.hotfix/`` or ``<cwd>/.tfc/`` so trust requests are transparent.

    The home directory is skipped: a home launch is not a workspace, ``<home>/.hotfix`` is the
    Hotfix home itself rather than a project extension folder, and listing the user's own
    configuration as if it needed trust approval is the false prompt V7a set out to remove.
    """
    from hotfix_harness.config import is_unscoped_home_cwd

    if is_unscoped_home_cwd(cwd):
        return []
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
            session.sync_mcp_servers()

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


def run_external_import(session, names=None, kinds=None, scope="user"):
    """Import external customizations into Hotfix, hot-reload, and return the result dict.

    Shared by ``manage_capability(action="import_external")`` when the person's own
    message already approved it, and by the Strategist when the person answers the
    import approval card. ``names=None`` imports every available item in ``scope``.
    Imported skills are readable at once (``read_slice`` on their paths) and appear in
    the skill catalog from the next session, because that catalog is pinned in Zone 2.
    """
    sc = "project" if str(scope or "").strip().lower() == "project" else "user"
    result = apply_import(
        cwd=session.cwd,
        scope=sc,
        home_dir=getattr(session, "_external_user_home", None),
        tfc_home_dir=session.home_dir,
        kinds=list(kinds) if kinds else None,
        names=list(names) if names else None,
    )
    if result["summary"]["imported_count"]:
        session.hot_reload_extensions()
    # The Zone 2 "found, not imported" note is recomputed for the next epoch.
    session._external_import_hint = None
    result["note"] = (
        "Rules, agents, hooks, and MCP configs are live now. Imported skills can be read "
        "with read_slice at their dest_path now and join the skill catalog next session."
    )
    return result


def _select_external_items(session, names, kinds, scope):
    """Return the available items matching ``names`` (or every one for ``["all"]``) and ``kinds``."""
    wanted = [str(name).strip() for name in (names or []) if str(name).strip()]
    take_all = not wanted or [name.lower() for name in wanted] == ["all"]
    allowed_kinds = set(kinds) if kinds else None
    summary = summarize_external(
        cwd=session.cwd,
        scope=scope,
        home_dir=getattr(session, "_external_user_home", None),
        tfc_home_dir=session.home_dir,
    )
    chosen = []
    for group in summary["groups"]:
        if allowed_kinds and group["kind"] not in allowed_kinds:
            continue
        for item in group["items"]:
            if item["status"] != "available":
                continue
            if take_all or item["name"] in wanted:
                chosen.append(dict(item, kind=group["kind"], ecosystem=group["ecosystem"]))
    return chosen


def make_manage_capability_tool(session, suspend_fn=None):
    """Build ``manage_capability``: list, author, and remove extensions, and import outside ones.

    Actions: ``list``, ``propose`` / ``install`` / ``commit`` / ``remove`` across the six
    capability kinds, plus ``discover_external`` (what Cursor and Claude Code keep on
    this machine, grouped, with what is already imported) and ``import_external``
    (copy chosen items in; the person approves through their own message or a card).
    """

    def _run_manage_capability(
        action="list",
        kind="skill",
        name="",
        content="",
        scope="user",
        rationale="",
        proposal_id="",
        names=None,
        kinds=None,
    ):
        act = str(action or "list").strip().lower()

        if act == "list":
            return json.dumps(redact_object(session.introspect_extensions()), indent=2, sort_keys=True)

        if act == "discover_external":
            # Always both scopes: the person wants to see everything, and each item
            # carries the scope to pass back to import_external.
            summary = summarize_external(
                cwd=session.cwd,
                scope="both",
                home_dir=getattr(session, "_external_user_home", None),
                tfc_home_dir=session.home_dir,
            )
            return json.dumps(redact_object(summary), indent=2, sort_keys=True)

        if act == "import_external":
            sc = "project" if str(scope or "").strip().lower() == "project" else "user"
            chosen = _select_external_items(session, names, kinds, sc)
            if not chosen:
                return json.dumps({
                    "ok": False,
                    "error": "Nothing available to import in %s scope for those names and kinds. "
                    "Run discover_external to see names, statuses, and scopes." % sc,
                }, indent=2)
            chosen_names = sorted(set(item["name"] for item in chosen))
            chosen_kinds = sorted(set(item["kind"] for item in chosen))
            htok = session.capability_manager.active_human_turn_token()
            if htok:
                result = run_external_import(session, names=chosen_names, kinds=chosen_kinds, scope=sc)
                return json.dumps(redact_object(result), indent=2, sort_keys=True)
            if callable(suspend_fn):
                lines = []
                for item in chosen[:40]:
                    lines.append("- %s %s (%s)" % (item["ecosystem"], item["kind"], item["name"]))
                if len(chosen) > 40:
                    lines.append("- ... and %d more" % (len(chosen) - 40))
                target = "~/.hotfix" if sc == "user" else "this project's .hotfix"
                question = "Copy %d item(s) into %s?\n\n%s" % (len(chosen), target, "\n".join(lines))
                suspend_fn(
                    question,
                    [IMPORT_APPROVE_CHOICE, IMPORT_CANCEL_CHOICE],
                    extra={
                        "kind": "external_import_approval",
                        "names": chosen_names,
                        "kinds": chosen_kinds,
                        "scope": sc,
                    },
                )
            return json.dumps({
                "ok": False,
                "approval_required": True,
                "scope": sc,
                "items": chosen,
            }, indent=2, sort_keys=True)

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
            "approval preview and instant hot-reload. For skills, rules, agents, commands, or MCP "
            "servers the person already has in Cursor or Claude Code, call `discover_external` first "
            "(one call lists everything, grouped, with what is already imported), then "
            "`import_external` with `names` (or [\"all\"]), optional `kinds`, and the item's `scope` "
            "(default `user`); never search the disk for them by hand. A custom `tool` mounts on the "
            "specialists that declare it, not on you at Depth 0: never present installing one as a way "
            "to reach a server or file you can already reach with `mcp_call` or `read_slice`."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "propose", "install", "commit", "remove", "discover_external", "import_external"],
                },
                "kind": {"type": "string", "enum": list(CAPABILITY_KINDS)},
                "name": {"type": "string", "description": "Slug matching ^[a-z0-9][a-z0-9_-]{0,63}$."},
                "content": {"type": "string", "description": "Markdown (with frontmatter), Python tool source, or hook/policy JSON."},
                "scope": {"type": "string", "enum": ["user", "project"]},
                "rationale": {"type": "string"},
                "proposal_id": {"type": "string"},
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "import_external: item names from discover_external, or [\"all\"].",
                },
                "kinds": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["skill", "rule", "agent", "command", "mcp"]},
                    "description": "import_external: limit to these kinds.",
                },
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
            from hotfix_harness.config import is_unscoped_home_cwd

            if is_unscoped_home_cwd(session.cwd):
                # A home launch has no project extensions to authorize. Asking here is the
                # false prompt of F9; the direct answer names the real next step instead.
                return json.dumps({
                    "ok": False,
                    "cwd": session.cwd,
                    "trusted": False,
                    "project_extension_files": ext_files,
                    "error": "The home directory is not a project, so there is nothing to trust. "
                             "Name a repository folder or switch with /cd <path>.",
                }, indent=2, sort_keys=True)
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
