"""Stateful ``MCPConnectionManager`` and Direct-vs-Gateway MCP router over ``thoughtflow.MCP``.

Hotfix V5 (`hfx-v5a`) upgrades MCP support with:
  1. ``MCPConnectionManager`` holding lazy or background-connected servers with a ``10 s``
     per-server handshake timeout and structured health states:
     ``"connected" | "missing_secret" | "auth_failed" | "unreachable" | "idle"``.
  2. Complete immunity to ``KeyError: 'tools'`` when raw specs or failed/malformed MCP servers
     are passed into ``build_mcp_tools``.
  3. Controlled MCP access across ``researcher``, ``scout``, ``builder`` (when MCP servers are
     connected), and custom specialists declaring ``mcp`` in frontmatter, plus read-only
     ``mcp_status`` and ``mcp_search_tools`` on the interactive Strategist.
  4. Project-local ``.hotfix/mcp.json`` / ``.tfc/mcp.json`` ignored unless ``trusted=True`` and
     stdio subprocesses launched with ``scrubbed_subprocess_env()``.
"""

import json
import os
import re
import threading

from thoughtflow import MCP, TOOL

from hotfix_harness.config import hotfix_home, project_hotfix_dir, project_legacy_tfc_dir
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.sovereignty.secrets import get_secret, scrubbed_subprocess_env
from hotfix_harness.tools.common import check_abort, finalize_tool_output


_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z0-9_]+)\}|\$([A-Za-z0-9_]+)")


def extract_secret_placeholders(raw_entry):
    """Return sorted list of ``$VAR`` / ``${VAR}`` secret names referenced in an MCP entry."""
    found = set()

    def _walk(val):
        if isinstance(val, str):
            for m in _ENV_VAR_RE.finditer(val):
                name = m.group(1) or m.group(2)
                if name:
                    found.add(name)
        elif isinstance(val, dict):
            for v in val.values():
                _walk(v)
        elif isinstance(val, list):
            for item in val:
                _walk(item)

    _walk(raw_entry)
    return sorted(found)


def find_missing_secrets(raw_entry, home_dir=None):
    """Return sorted list of placeholder secret names that have no configured value."""
    missing = []
    for var_name in extract_secret_placeholders(raw_entry):
        val = get_secret(var_name, home_dir=home_dir, check_keychain=False)
        if not val:
            missing.append(var_name)
    return missing


def _expand_secret_vars(value, home_dir=None):
    """Expand ``$VAR`` or ``${VAR}`` placeholders through ``get_secret``."""
    if not isinstance(value, str):
        return value

    def _repl(match):
        var_name = match.group(1) or match.group(2)
        return get_secret(var_name, home_dir=home_dir, check_keychain=False)

    return _ENV_VAR_RE.sub(_repl, value)


def normalize_mcp_spec_entry(name, entry, source="runtime", home_dir=None):
    """Normalize one ``mcpServers[name]`` dict, preserving raw placeholders for secret checks."""
    raw = dict(entry or {})
    req_secrets = extract_secret_placeholders(raw)
    missing_secrets = find_missing_secrets(raw, home_dir=home_dir)
    return {
        "name": str(name),
        "url": _expand_secret_vars(raw.get("url"), home_dir=home_dir),
        "command": raw.get("command"),
        "args": [str(a) for a in (raw.get("args") or [])],
        "headers": {
            str(k): _expand_secret_vars(v, home_dir=home_dir)
            for k, v in (raw.get("headers") or {}).items()
        },
        "env": {
            str(k): _expand_secret_vars(v, home_dir=home_dir)
            for k, v in (raw.get("env") or {}).items()
        },
        "raw_entry": raw,
        "required_secrets": req_secrets,
        "missing_secrets": missing_secrets,
        "mode": raw.get("mode") or "auto",
        "source": source,
    }


def load_mcp_specs(cwd, trusted=False, home_dir=None):
    """Load enabled MCP server specs strictly from ``<HOTFIX_HOME>/mcp.json`` and (if trusted) ``<cwd>/.hotfix/mcp.json``."""
    paths = [os.path.join(home_dir or hotfix_home(), "mcp.json")]
    if trusted and cwd:
        paths.append(os.path.join(project_hotfix_dir(cwd), "mcp.json"))
        paths.append(os.path.join(project_legacy_tfc_dir(cwd), "mcp.json"))

    by_name = {}
    order = []
    for path in paths:
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                doc = json.load(handle)
        except (OSError, ValueError):
            continue
        servers = doc.get("mcpServers") if isinstance(doc, dict) else None
        if not isinstance(servers, dict):
            continue

        for name, entry in servers.items():
            if not isinstance(entry, dict) or entry.get("enabled", True) is False:
                continue
            spec = normalize_mcp_spec_entry(name, entry, source=path, home_dir=home_dir)
            if name not in by_name:
                order.append(name)
            by_name[name] = spec

    return [by_name[n] for n in order]


def _classify_mcp_error(exc):
    """Classify an MCP connection exception into ``auth_failed`` or ``unreachable``."""
    msg = str(exc or "").lower()
    if any(tok in msg for tok in ("401", "403", "unauthorized", "forbidden", "invalid token", "authentication", "auth")):
        return "auth_failed"
    return "unreachable"


def _normalize_tool_items(listed):
    """Defensively normalize ``client.list_tools()`` output without ever raising ``KeyError``."""
    if isinstance(listed, dict):
        if "error" in listed and "tools" not in listed:
            raise ValueError("MCP list_tools error: %s" % listed.get("error"))
        items = listed.get("tools") or []
    elif isinstance(listed, (list, tuple)):
        items = listed
    else:
        items = []

    normalized = []
    for item in items:
        if item is None:
            continue
        t_name = getattr(item, "name", None) or (item.get("name") if isinstance(item, dict) else None)
        if not t_name:
            continue
        t_desc = getattr(item, "description", "") or (item.get("description") if isinstance(item, dict) else "") or ""
        t_params = (
            getattr(item, "parameters", None)
            or (item.get("parameters") if isinstance(item, dict) else None)
            or (item.get("inputSchema") if isinstance(item, dict) else None)
            or {"type": "object", "properties": {}}
        )
        normalized.append({
            "name": str(t_name),
            "description": str(t_desc),
            "parameters": t_params,
        })
    return normalized


def connect_mcp_server(spec, timeout=10, client_factory=None):
    """Connect to one ``spec`` using ``thoughtflow.MCP`` with a scrubbed stdio environment."""
    holder = {"client": None, "tools": [], "error": None}
    mcp_cls = client_factory or MCP

    def _worker():
        try:
            if spec.get("url"):
                client = mcp_cls(spec["url"], headers=spec.get("headers") or {}, timeout=timeout)
            else:
                if not spec.get("command"):
                    raise ValueError("MCP spec requires 'url' or 'command'.")
                argv = [str(spec["command"])] + list(spec.get("args") or [])
                child_env = scrubbed_subprocess_env()
                child_env.update(spec.get("env") or {})
                client = mcp_cls(argv, env=child_env, timeout=timeout)

            listed = client.list_tools()
            holder["client"] = client
            holder["tools"] = _normalize_tool_items(listed)
        except Exception as exc:
            holder["error"] = exc

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise ValueError("MCP server %s timed out after %ss" % (spec.get("name") or "unknown", timeout))
    if holder["error"] is not None:
        raise ValueError("MCP server %s failed: %s" % (spec.get("name") or "unknown", holder["error"]))
    return {
        "name": spec["name"],
        "status": "connected",
        "client": holder["client"],
        "tools": holder["tools"],
        "lock": threading.Lock(),
        "mode": spec.get("mode") or "auto",
        "source": spec.get("source") or "runtime",
    }


class MCPConnectionManager:
    """Session-scoped stateful MCP connection manager with structured health states."""

    def __init__(self, specs=None, home_dir=None, timeout=10, client_factory=None):
        self.home_dir = home_dir
        self.timeout = int(timeout or 10)
        self.client_factory = client_factory
        self._lock = threading.Lock()
        self._specs = {}
        self._records = {}
        for item in specs or []:
            if isinstance(item, dict) and item.get("name"):
                self.register_entry(item)

    def register_entry(self, entry):
        """Register either an already-connected server dict or a raw MCP spec dict."""
        name = str(entry.get("name") or "").strip()
        if not name:
            return
        with self._lock:
            if entry.get("client") is not None and isinstance(entry.get("tools"), list):
                rec = dict(entry)
                rec.setdefault("status", "connected")
                rec.setdefault("lock", threading.Lock())
                rec.setdefault("tools", [])
                rec.setdefault("error", "")
                rec.setdefault("missing_secrets", [])
                self._records[name] = rec
                self._specs[name] = entry
                return

            if "raw_entry" in entry:
                spec = normalize_mcp_spec_entry(
                    name,
                    entry["raw_entry"],
                    source=entry.get("source") or "runtime",
                    home_dir=self.home_dir,
                )
            else:
                spec = normalize_mcp_spec_entry(
                    name,
                    entry,
                    source=entry.get("source") or "runtime",
                    home_dir=self.home_dir,
                )
            self._specs[name] = spec
            if spec["missing_secrets"]:
                self._records[name] = {
                    "name": name,
                    "status": "missing_secret",
                    "tools": [],
                    "client": None,
                    "lock": threading.Lock(),
                    "mode": spec.get("mode") or "auto",
                    "missing_secrets": list(spec["missing_secrets"]),
                    "error": "Missing required secret(s): %s" % ", ".join(spec["missing_secrets"]),
                    "source": spec.get("source") or "runtime",
                }
            elif name not in self._records:
                self._records[name] = {
                    "name": name,
                    "status": "idle",
                    "tools": [],
                    "client": None,
                    "lock": threading.Lock(),
                    "mode": spec.get("mode") or "auto",
                    "missing_secrets": [],
                    "error": "",
                    "source": spec.get("source") or "runtime",
                }

    def connect_one(self, name, timeout=None):
        """Connect or re-connect a single registered server and return its status row."""
        srv_name = str(name or "").strip()
        with self._lock:
            raw_spec = self._specs.get(srv_name)
        if raw_spec is None:
            return {"name": srv_name, "status": "unreachable", "tools_count": 0, "error": "Unknown MCP server %r." % srv_name}

        # Re-evaluate secrets right before connecting (in case a secret was just saved!).
        if raw_spec.get("client") is not None and "raw_entry" not in raw_spec and not raw_spec.get("url") and not raw_spec.get("command"):
            with self._lock:
                rec = self._records.get(srv_name) or {}
            return self._format_status_row(rec)

        spec = normalize_mcp_spec_entry(
            srv_name,
            raw_spec.get("raw_entry") or raw_spec,
            source=raw_spec.get("source") or "runtime",
            home_dir=self.home_dir,
        )
        with self._lock:
            self._specs[srv_name] = spec

        if spec["missing_secrets"]:
            rec = {
                "name": srv_name,
                "status": "missing_secret",
                "tools": [],
                "client": None,
                "lock": threading.Lock(),
                "mode": spec.get("mode") or "auto",
                "missing_secrets": list(spec["missing_secrets"]),
                "error": "Missing required secret(s): %s" % ", ".join(spec["missing_secrets"]),
                "source": spec.get("source") or "runtime",
            }
            with self._lock:
                self._records[srv_name] = rec
            return self._format_status_row(rec)

        try:
            connected = connect_mcp_server(
                spec,
                timeout=int(timeout or self.timeout or 10),
                client_factory=self.client_factory,
            )
            connected["missing_secrets"] = []
            connected["error"] = ""
            with self._lock:
                self._records[srv_name] = connected
            return self._format_status_row(connected)
        except Exception as exc:
            status = _classify_mcp_error(exc)
            rec = {
                "name": srv_name,
                "status": status,
                "tools": [],
                "client": None,
                "lock": threading.Lock(),
                "mode": spec.get("mode") or "auto",
                "missing_secrets": [],
                "error": str(exc),
                "source": spec.get("source") or "runtime",
            }
            with self._lock:
                self._records[srv_name] = rec
            return self._format_status_row(rec)

    def connect_all(self, background=False, timeout=None):
        """Connect all idle servers (either synchronously or in daemon threads)."""
        with self._lock:
            names = [
                n for n, rec in self._records.items()
                if rec.get("status") in ("idle", "missing_secret")
            ]
        if not names:
            return self.status_rows()

        def _connect_batch():
            threads = []
            for n in names:
                t = threading.Thread(target=self.connect_one, args=(n, timeout), daemon=True)
                t.start()
                threads.append(t)
            for t in threads:
                t.join(int(timeout or self.timeout or 10) + 2)

        if background:
            threading.Thread(target=_connect_batch, daemon=True).start()
            return self.status_rows()

        _connect_batch()
        return self.status_rows()

    def ensure_connected(self):
        """Lazily connect any ``idle`` servers and return all ``connected`` server dicts."""
        with self._lock:
            has_idle = any(rec.get("status") == "idle" for rec in self._records.values())
        if has_idle:
            self.connect_all(background=False)
        return self.connected_servers()

    def connected_servers(self):
        """Return list of currently connected server dicts ready for ``build_mcp_tools``."""
        with self._lock:
            return [
                rec for rec in self._records.values()
                if rec.get("status") == "connected" and rec.get("client") is not None
            ]

    def remove_server(self, name):
        """Disconnect and remove ``name`` from manager state."""
        srv_name = str(name or "").strip()
        with self._lock:
            rec = self._records.pop(srv_name, None)
            self._specs.pop(srv_name, None)
        if rec and rec.get("client") is not None and hasattr(rec["client"], "close"):
            try:
                rec["client"].close()
            except Exception:
                pass
        return rec is not None

    def close_all(self):
        """Close all connected MCP clients cleanly."""
        with self._lock:
            recs = list(self._records.values())
        for rec in recs:
            client = rec.get("client")
            if client is not None and hasattr(client, "close"):
                try:
                    client.close()
                except Exception:
                    pass

    def _format_status_row(self, rec):
        tools = rec.get("tools") or []
        return {
            "name": rec.get("name") or "",
            "status": rec.get("status") or "unreachable",
            "tools_count": len(tools),
            "tool_names": [t["name"] for t in tools[:25] if isinstance(t, dict) and t.get("name")],
            "missing_secrets": list(rec.get("missing_secrets") or []),
            "error": str(rec.get("error") or ""),
            "source": str(rec.get("source") or ""),
        }

    def status_rows(self):
        """Return secret-safe health summaries for every registered server."""
        with self._lock:
            names = sorted(self._records.keys())
            recs = [self._records[n] for n in names]
        return [self._format_status_row(r) for r in recs]

    def search_tools(self, query="", server=None, limit=20):
        """Search tools across connected MCP servers by keyword."""
        self.ensure_connected()
        q = str(query or "").strip().lower()
        srv_filter = str(server or "").strip()
        matches = []
        for srv in self.connected_servers():
            if srv_filter and srv["name"] != srv_filter:
                continue
            for t in srv.get("tools") or []:
                t_name = str(t.get("name") or "")
                t_desc = str(t.get("description") or "")
                if not q or q in t_name.lower() or q in t_desc.lower() or q in srv["name"].lower():
                    matches.append({
                        "server": srv["name"],
                        "tool": t_name,
                        "qualified_name": _safe_tool_name(srv["name"], t_name),
                        "description": t_desc[:240],
                        "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                    })
        return matches[: max(1, int(limit or 20))]


def _safe_tool_name(server_name, tool_name):
    """Format ``<server>__<tool>`` sanitized to OpenAI's 64-character identifier limit."""
    clean_srv = re.sub(r"[^A-Za-z0-9_-]", "_", str(server_name))
    clean_tl = re.sub(r"[^A-Za-z0-9_-]", "_", str(tool_name))
    combined = "%s__%s" % (clean_srv, clean_tl)
    return combined[:64]


def _coerce_connected_servers(servers, runtime_ctx=None):
    """Ensure ``build_mcp_tools`` never crashes with ``KeyError: 'tools'`` on raw specs or partial dicts."""
    mgr = (runtime_ctx or {}).get("mcp_manager")
    if mgr is not None and not servers:
        return mgr.ensure_connected()

    ready = []
    for item in servers or []:
        if not isinstance(item, dict):
            continue
        if item.get("client") is not None:
            safe = dict(item)
            safe["tools"] = [
                t for t in (item.get("tools") or [])
                if isinstance(t, dict) and t.get("name")
            ]
            safe.setdefault("lock", threading.Lock())
            ready.append(safe)
        elif mgr is not None and item.get("name"):
            mgr.register_entry(item)
    if mgr is not None and not ready:
        return mgr.ensure_connected()
    return ready


def build_mcp_tools(connected_servers, runtime_ctx, budget_tokens=4000):
    """Route ``connected_servers`` into direct ``TOOL``s or shared ``mcp_list`` + ``mcp_call`` gateway."""
    cal = default_calibrator()
    valid_servers = _coerce_connected_servers(connected_servers, runtime_ctx=runtime_ctx)
    direct_tools = []
    gateway_servers = {}
    used_tokens = 0

    for srv in valid_servers:
        srv_tools = srv.get("tools") or []
        srv_schemas = [
            {
                "type": "function",
                "function": {
                    "name": _safe_tool_name(srv["name"], t["name"]),
                    "description": t.get("description") or "",
                    "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                },
            }
            for t in srv_tools
        ]
        est = cal.estimate_tools(srv_schemas)
        mode = srv.get("mode") or "auto"
        use_direct = mode == "direct" or (mode == "auto" and (used_tokens + est) <= int(budget_tokens))

        if use_direct and not runtime_ctx.get("mcp_gateway_only", False):
            used_tokens += est
            for t_spec in srv_tools:
                full_name = _safe_tool_name(srv["name"], t_spec["name"])
                direct_tools.append(_make_direct_mcp_tool(srv, t_spec, full_name, runtime_ctx))
        else:
            gateway_servers[srv["name"]] = srv

    all_lookup = {srv["name"]: srv for srv in valid_servers}
    out = list(direct_tools)
    if gateway_servers or runtime_ctx.get("always_expose_mcp_gateway", False):
        out.append(make_mcp_list_tool(all_lookup, runtime_ctx))
        out.append(make_mcp_call_tool(all_lookup, runtime_ctx))
    return out


def _call_server_tool(srv, tool_name, arguments, runtime_ctx):
    """Thread-safe invocation of one MCP tool with quarantined output shaping."""
    check_abort(runtime_ctx)
    lock = srv.get("lock") or threading.Lock()
    with lock:
        try:
            raw = srv["client"].call_tool(tool_name, arguments or {})
        except Exception as exc:
            return finalize_tool_output("mcp_call", "Error calling %s.%s: %s" % (srv["name"], tool_name, exc), runtime_ctx, is_error=True)
    text = raw if isinstance(raw, str) else json.dumps(raw, indent=2, default=str)
    wrapped = "<untrusted_mcp_data server=\"%s\" tool=\"%s\">\n%s\n</untrusted_mcp_data>" % (
        srv["name"],
        tool_name,
        text,
    )
    return finalize_tool_output("mcp_call", wrapped, runtime_ctx)


def _make_direct_mcp_tool(srv, t_spec, full_name, runtime_ctx):
    """Wrap one MCP tool directly as ``<server>__<tool>``."""
    orig_name = t_spec["name"]

    def _invoke(**kwargs):
        return _call_server_tool(srv, orig_name, kwargs, runtime_ctx)

    return TOOL(
        name=full_name,
        description="[MCP %s] %s" % (srv["name"], t_spec.get("description") or orig_name),
        parameters=t_spec.get("parameters") or {"type": "object", "properties": {}},
        fn=_invoke,
    )


def make_mcp_list_tool(server_lookup, runtime_ctx):
    """Build ``mcp_list`` inspecting available MCP servers and tool schemas on demand."""

    def _run_mcp_list(server=None):
        check_abort(runtime_ctx)
        if not server_lookup:
            return "(no MCP servers connected)"
        if server:
            srv = server_lookup.get(str(server))
            if not srv:
                return "Error: unknown MCP server %r. Available: %s" % (server, ", ".join(sorted(server_lookup)))
            return finalize_tool_output("mcp_list", json.dumps(srv.get("tools") or [], indent=2, sort_keys=True), runtime_ctx)

        lines = []
        for name in sorted(server_lookup):
            srv = server_lookup[name]
            srv_tools = srv.get("tools") or []
            tool_names = ", ".join(t["name"] for t in srv_tools[:15])
            lines.append("%s (%d tools): %s" % (name, len(srv_tools), tool_names))
        return finalize_tool_output("mcp_list", "\n".join(lines), runtime_ctx)

    tool = TOOL(
        name="mcp_list",
        description="List connected MCP servers or inspect full tool schemas for a named server.",
        parameters={
            "type": "object",
            "properties": {
                "server": {"type": "string", "description": "Optional server name to inspect full schemas."},
            },
        },
        fn=_run_mcp_list,
    )
    tool.concurrent_safe = True
    return tool


def make_mcp_call_tool(server_lookup, runtime_ctx):
    """Build ``mcp_call`` invoking any tool on a connected MCP server."""

    def _run_mcp_call(server, tool, arguments=None):
        srv = server_lookup.get(str(server or ""))
        if not srv:
            if not server_lookup:
                return "Error: no MCP servers are configured."
            return "Error: unknown MCP server %r. Available: %s" % (server, ", ".join(sorted(server_lookup)))
        return _call_server_tool(srv, str(tool), arguments or {}, runtime_ctx)

    return TOOL(
        name="mcp_call",
        description="Call a tool on a connected MCP server by server name, tool name, and arguments object.",
        parameters={
            "type": "object",
            "properties": {
                "server": {"type": "string", "description": "Connected MCP server name."},
                "tool": {"type": "string", "description": "Tool name on that server."},
                "arguments": {"type": "object", "description": "JSON object of tool arguments."},
            },
            "required": ["server", "tool"],
        },
        fn=_run_mcp_call,
    )


def make_mcp_status_tool(mcp_manager):
    """Read-only ``mcp_status`` tool (`concurrent_safe = True`) for Depth 0 Strategist."""

    def _run_mcp_status(connect_idle=True):
        if mcp_manager is None:
            return json.dumps({"servers": []}, indent=2)
        if connect_idle:
            mcp_manager.ensure_connected()
        return json.dumps({"servers": mcp_manager.status_rows()}, indent=2, sort_keys=True)

    tool = TOOL(
        name="mcp_status",
        description="Inspect connection health ('connected', 'missing_secret', 'auth_failed', 'unreachable') and tool counts of configured MCP servers.",
        parameters={
            "type": "object",
            "properties": {
                "connect_idle": {"type": "boolean", "description": "Attempt lazy handshake for idle servers (default true)."},
            },
        },
        fn=_run_mcp_status,
    )
    tool.concurrent_safe = True
    return tool


def make_mcp_search_tools_tool(mcp_manager):
    """Read-only ``mcp_search_tools`` tool (`concurrent_safe = True`) for Depth 0 Strategist."""

    def _run_mcp_search(query="", server=None, limit=20):
        if mcp_manager is None:
            return json.dumps({"matches": []}, indent=2)
        matches = mcp_manager.search_tools(query=query, server=server, limit=limit)
        return json.dumps({"matches": matches, "count": len(matches)}, indent=2, sort_keys=True)

    tool = TOOL(
        name="mcp_search_tools",
        description="Search tools and parameter schemas across connected MCP servers before delegating to researcher, scout, or builder.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword filter over tool name or description."},
                "server": {"type": "string", "description": "Optional server name filter."},
                "limit": {"type": "integer", "description": "Max matches to return (default 20)."},
            },
        },
        fn=_run_mcp_search,
    )
    tool.concurrent_safe = True
    return tool
