"""4,000-token Direct-vs-Gateway MCP router over ``thoughtflow.MCP`` for ``researcher``.

Mounts MCP servers exclusively inside ``researcher`` (never polluting the Strategist or
``builder``). Enforces two crucial safety upgrades over V1:
  1. Project-local ``.tfc/mcp.json`` is ignored unless ``trusted=True`` (``.cursor/mcp.json`` is never read directly at runtime).
  2. Stdio MCP subprocesses receive ``scrubbed_subprocess_env`` plus only explicitly configured
     ``env`` keys (preventing ambient secret leakage across ``TF-11``).
  3. Servers stay direct (``<server>__<tool>``) while total MCP schema tokens fit inside
     ``mcp_direct_budget_tokens`` (default ``4,000``), and automatically switch to shared
     ``mcp_list`` + ``mcp_call`` gateway tools once schemas exceed budget.
"""

import json
import os
import re
import threading

from thoughtflow import MCP, TOOL

from hotfix_harness.config import project_hotfix_dir, project_legacy_tfc_dir, hotfix_home
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.sovereignty.secrets import get_secret, scrubbed_subprocess_env
from hotfix_harness.tools.common import check_abort, finalize_tool_output


_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z0-9_]+)\}|\$([A-Za-z0-9_]+)")


def _expand_secret_vars(value, home_dir=None):
    """Expand ``$VAR`` or ``${VAR}`` placeholders through ``get_secret``."""
    if not isinstance(value, str):
        return value

    def _repl(match):
        var_name = match.group(1) or match.group(2)
        return get_secret(var_name, home_dir=home_dir, check_keychain=False)

    return _ENV_VAR_RE.sub(_repl, value)


def load_mcp_specs(cwd, trusted=False, home_dir=None):
    """Load enabled MCP server specs strictly from ``<HOTFIX_HOME>/mcp.json`` and (if trusted) ``<cwd>/.tfc/mcp.json``."""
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
            spec = {
                "name": str(name),
                "url": _expand_secret_vars(entry.get("url"), home_dir=home_dir),
                "command": entry.get("command"),
                "args": [str(a) for a in (entry.get("args") or [])],
                "headers": {
                    str(k): _expand_secret_vars(v, home_dir=home_dir)
                    for k, v in (entry.get("headers") or {}).items()
                },
                "env": {
                    str(k): _expand_secret_vars(v, home_dir=home_dir)
                    for k, v in (entry.get("env") or {}).items()
                },
                "mode": entry.get("mode") or "auto",
                "source": path,
            }
            if name not in by_name:
                order.append(name)
            by_name[name] = spec

    return [by_name[n] for n in order]


def connect_mcp_server(spec, timeout=20):
    """Connect to one ``spec`` using ``thoughtflow.MCP`` with a scrubbed stdio environment."""
    holder = {"client": None, "tools": [], "error": None}

    def _worker():
        try:
            if spec.get("url"):
                client = MCP(spec["url"], headers=spec.get("headers") or {}, timeout=timeout)
            else:
                argv = [str(spec["command"])] + list(spec.get("args") or [])
                child_env = scrubbed_subprocess_env()
                child_env.update(spec.get("env") or {})
                client = MCP(argv, env=child_env, timeout=timeout)

            listed = client.list_tools()
            normalized = []
            for item in listed:
                normalized.append({
                    "name": getattr(item, "name", None) or item.get("name"),
                    "description": getattr(item, "description", "") or (item.get("description") if isinstance(item, dict) else ""),
                    "parameters": getattr(item, "parameters", None) or (item.get("parameters") if isinstance(item, dict) else None) or {"type": "object", "properties": {}},
                })
            holder["client"] = client
            holder["tools"] = normalized
        except Exception as exc:
            holder["error"] = exc

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise ValueError("MCP server %s timed out after %ss" % (spec["name"], timeout))
    if holder["error"] is not None:
        raise ValueError("MCP server %s failed: %s" % (spec["name"], holder["error"]))
    return {
        "name": spec["name"],
        "client": holder["client"],
        "tools": holder["tools"],
        "lock": threading.Lock(),
        "mode": spec.get("mode") or "auto",
    }


def _safe_tool_name(server_name, tool_name):
    """Format ``<server>__<tool>`` sanitized to OpenAI's 64-character identifier limit."""
    clean_srv = re.sub(r"[^A-Za-z0-9_-]", "_", str(server_name))
    clean_tl = re.sub(r"[^A-Za-z0-9_-]", "_", str(tool_name))
    combined = "%s__%s" % (clean_srv, clean_tl)
    return combined[:64]


def build_mcp_tools(connected_servers, runtime_ctx, budget_tokens=4000):
    """Route ``connected_servers`` into direct ``TOOL``s or shared ``mcp_list`` + ``mcp_call`` gateway.

    Always exposes ``mcp_list`` and ``mcp_call`` when ``always_expose_gateway`` is True (used by
    ``researcher``'s fixed 6-tool allowlist) or when any server overflows ``budget_tokens``.
    """
    cal = default_calibrator()
    direct_tools = []
    gateway_servers = {}
    used_tokens = 0

    for srv in connected_servers or []:
        srv_schemas = [
            {"type": "function", "function": {"name": _safe_tool_name(srv["name"], t["name"]), "description": t["description"], "parameters": t["parameters"]}}
            for t in srv["tools"]
        ]
        est = cal.estimate_tools(srv_schemas)
        mode = srv.get("mode") or "auto"
        use_direct = mode == "direct" or (mode == "auto" and (used_tokens + est) <= int(budget_tokens))

        if use_direct and not runtime_ctx.get("mcp_gateway_only", False):
            used_tokens += est
            for t_spec in srv["tools"]:
                full_name = _safe_tool_name(srv["name"], t_spec["name"])
                direct_tools.append(_make_direct_mcp_tool(srv, t_spec, full_name, runtime_ctx))
        else:
            gateway_servers[srv["name"]] = srv

    # Also register direct servers in gateway_servers lookup so mcp_list / mcp_call work uniformly.
    all_lookup = {srv["name"]: srv for srv in (connected_servers or [])}
    out = list(direct_tools)
    if gateway_servers or runtime_ctx.get("always_expose_mcp_gateway", False):
        out.append(make_mcp_list_tool(all_lookup, runtime_ctx))
        out.append(make_mcp_call_tool(all_lookup, runtime_ctx))
    return out


def _call_server_tool(srv, tool_name, arguments, runtime_ctx):
    """Thread-safe invocation of one MCP tool with quarantined output shaping."""
    check_abort(runtime_ctx)
    with srv["lock"]:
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
        """List connected MCP servers and their tools (with parameter schemas when ``server`` is named)."""
        check_abort(runtime_ctx)
        if not server_lookup:
            return "(no MCP servers connected)"
        if server:
            srv = server_lookup.get(str(server))
            if not srv:
                return "Error: unknown MCP server %r. Available: %s" % (server, ", ".join(sorted(server_lookup)))
            return finalize_tool_output("mcp_list", json.dumps(srv["tools"], indent=2, sort_keys=True), runtime_ctx)

        lines = []
        for name in sorted(server_lookup):
            srv = server_lookup[name]
            tool_names = ", ".join(t["name"] for t in srv["tools"][:15])
            lines.append("%s (%d tools): %s" % (name, len(srv["tools"]), tool_names))
        return finalize_tool_output("mcp_list", "\n".join(lines), runtime_ctx)

    return TOOL(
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


def make_mcp_call_tool(server_lookup, runtime_ctx):
    """Build ``mcp_call`` invoking any tool on a connected MCP server."""

    def _run_mcp_call(server, tool, arguments=None):
        """Invoke ``tool`` on MCP ``server`` with ``arguments``."""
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
