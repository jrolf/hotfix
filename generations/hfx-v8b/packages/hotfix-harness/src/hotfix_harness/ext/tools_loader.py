"""Unified Tools loader for ThoughtFlow Coder V3 (``.tfc/tools/*.py`` + lazy ``.tfc/mcp.json``).

Discovers AST-verified custom Python tools from ``<HOTFIX_HOME>/tools/*.py`` and (when trusted)
``<cwd>/.tfc/tools/*.py``, merges them with lazy MCP server specs loaded via ``load_mcp_specs``,
and applies one unified tool budget:

- If total extra tools <= ``direct_tool_count_threshold`` (default 8) AND estimated schema
  tokens <= ``mcp_direct_budget_tokens`` (default 4,000), expose them directly.
- Otherwise, collapse them automatically into two lean gateway tools: ``tool_search`` and
  ``tool_call`` so Zone 1 / tool-schema tokens never blow up.
"""

import ast
import importlib.util
import json
import os
import re

from thoughtflow import TOOL

from hotfix_harness.config import BANNED_PROVIDER_WORDS, project_hotfix_dir, project_legacy_tfc_dir, hotfix_home
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.tools.mcp_router import build_mcp_tools, load_mcp_specs


BANNED_CALL_NAMES = frozenset()
BANNED_IMPORT_ROOTS = frozenset()


def validate_python_tool_source(source_text, filename="<tool>", config=None):
    """Statically verify Python tool source via ``ast.parse`` before loading or saving.

    Returns ``{"ok": True, "errors": []}`` when safe, or ``{"ok": False, "errors": [...]}``.
    """
    errors = []
    text = str(source_text or "")
    low = text.lower()
    disallowed = (config or {}).get("disallowed_local_backends") if isinstance(config, dict) else ()
    for banned in disallowed or ():
        if str(banned).lower() in low:
            errors.append("References banned local backend keyword: %r" % banned)
    allowed_ports = (config or {}).get("allowed_local_ports") if isinstance(config, dict) else ()
    if allowed_ports:
        allowed_set = {int(p) for p in allowed_ports}
        for match in re.finditer(r"localhost:(\d{2,5})", low):
            port = int(match.group(1))
            if port not in allowed_set:
                errors.append("References disallowed local model port (%d)." % port)

    try:
        tree = ast.parse(text, filename=filename)
    except SyntaxError as exc:
        return {"ok": False, "errors": ["SyntaxError: %s" % exc]}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = str(alias.name or "").split(".")[0]
                if root in BANNED_IMPORT_ROOTS:
                    errors.append("Disallowed import %r in custom tool." % root)
        elif isinstance(node, ast.ImportFrom):
            root = str(node.module or "").split(".")[0]
            if root in BANNED_IMPORT_ROOTS:
                errors.append("Disallowed import from %r in custom tool." % root)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in BANNED_CALL_NAMES:
                errors.append("Disallowed builtin call %r in custom tool." % node.func.id)

    return {"ok": len(errors) == 0, "errors": errors}


def load_all_mcp_specs(cwd=None, home_dir=None, trusted=False, bare=False):
    """Load MCP server specs from ``<HOTFIX_HOME>/mcp.json`` and (when trusted) ``<cwd>/.tfc/mcp.json``."""
    if bare:
        return []
    specs = load_mcp_specs(cwd=cwd, trusted=trusted, home_dir=home_dir)
    by_name = {}
    for spec in specs:
        name = str(spec.get("name") or "").strip()
        if name:
            by_name[name] = spec
    return [by_name[k] for k in sorted(by_name.keys())]


def _load_python_tool_file(path, runtime_ctx):
    """AST-validate and dynamically import a single ``.tfc/tools/*.py`` file into ``TOOL`` objects."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            src = handle.read()
    except OSError:
        return []

    check = validate_python_tool_source(src, filename=path)
    if not check["ok"]:
        return []

    mod_name = "tfc_custom_tool_%s" % os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        return []
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:
        return []

    if callable(getattr(module, "build_tools", None)):
        built = module.build_tools(runtime_ctx)
        return [t for t in (built or []) if isinstance(t, TOOL)]

    tool_spec = getattr(module, "TOOL_SPEC", None)
    run_fn = getattr(module, "run", None)
    if isinstance(tool_spec, dict) and callable(run_fn):
        t_name = str(tool_spec.get("name") or os.path.splitext(os.path.basename(path))[0]).strip()
        t_desc = str(tool_spec.get("description") or "Custom TFC tool.").strip()
        t_params = tool_spec.get("parameters") or {"type": "object", "properties": {}}

        def _invoke(**kwargs):
            return run_fn(kwargs, runtime_ctx)

        return [TOOL(name=t_name, description=t_desc, parameters=t_params, fn=_invoke)]

    return []


def discover_python_tools(runtime_ctx, cwd=None, home_dir=None, trusted=False, bare=False):
    """Discover all AST-safe custom Python ``TOOL`` objects from user and trusted project ``.tfc/tools/``."""
    if bare:
        return []

    by_name = {}
    folders = [os.path.join(home_dir or hotfix_home(), "tools")]
    if cwd and trusted:
        folders.append(os.path.join(project_hotfix_dir(cwd), "tools"))
        folders.append(os.path.join(project_legacy_tfc_dir(cwd), "tools"))

    for folder in folders:
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if fname.startswith((".", "_")) or not fname.endswith(".py"):
                continue
            for tool_obj in _load_python_tool_file(os.path.join(folder, fname), runtime_ctx):
                by_name[tool_obj.name] = tool_obj

    return [by_name[k] for k in sorted(by_name.keys())]


def _estimate_tools_schema_tokens(tools_list):
    """Estimate total schema token footprint of ``tools_list``."""
    cal = default_calibrator()
    total = 0
    for t_obj in tools_list:
        schema = {
            "name": t_obj.name,
            "description": getattr(t_obj, "description", ""),
            "parameters": getattr(t_obj, "parameters", {}),
        }
        total += cal.estimate_text(json.dumps(schema, sort_keys=True))
    return total


def collapse_or_expose_tools(extra_tools, count_threshold=8, token_budget=4000):
    """Return ``extra_tools`` directly if small, or collapse into ``tool_search`` + ``tool_call``."""
    if not extra_tools:
        return []

    est_tokens = _estimate_tools_schema_tokens(extra_tools)
    if len(extra_tools) <= int(count_threshold) and est_tokens <= int(token_budget):
        return list(extra_tools)

    tool_index = {t_obj.name: t_obj for t_obj in extra_tools}

    def _tool_search(query="", limit=10):
        q = str(query or "").strip().lower()
        matches = []
        for name in sorted(tool_index.keys()):
            t_obj = tool_index[name]
            desc = str(getattr(t_obj, "description", "") or "")
            if not q or q in name.lower() or q in desc.lower():
                matches.append({
                    "name": name,
                    "description": desc[:200],
                    "parameters": getattr(t_obj, "parameters", {}),
                })
        return json.dumps({"total": len(tool_index), "matches": matches[: int(limit or 10)]}, indent=2)

    def _tool_call(name, arguments=None):
        t_obj = tool_index.get(str(name or "").strip())
        if t_obj is None:
            return json.dumps({"error": "Unknown extra tool %r. Call tool_search first." % name})
        args = arguments if isinstance(arguments, dict) else {}
        return t_obj.fn(**args)

    return [
        TOOL(
            name="tool_search",
            description=(
                "Search %d collapsed custom/MCP tools by keyword and inspect their parameter schemas."
                % len(extra_tools)
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Substring filter over tool name/description."},
                    "limit": {"type": "integer", "description": "Max matches to return (default 10)."},
                },
            },
            fn=_tool_search,
        ),
        TOOL(
            name="tool_call",
            description="Invoke a collapsed custom/MCP tool discovered via tool_search.",
            parameters={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Exact tool name from tool_search."},
                    "arguments": {"type": "object", "description": "JSON arguments dict for the tool."},
                },
                "required": ["name"],
            },
            fn=_tool_call,
        ),
    ]


def build_unified_extra_tools(runtime_ctx, mcp_servers=None, cwd=None, home_dir=None, trusted=False, bare=False):
    """Build and budget-gate all custom Python tools + MCP tools for the current session."""
    if bare:
        return []
    cfg = runtime_ctx.get("config") or {}
    py_tools = discover_python_tools(runtime_ctx, cwd=cwd, home_dir=home_dir, trusted=trusted, bare=False)
    mcp_list = list(mcp_servers or [])
    mcp_tools = build_mcp_tools(mcp_list, runtime_ctx) if mcp_list else []
    combined = py_tools + mcp_tools
    return collapse_or_expose_tools(
        combined,
        count_threshold=int(cfg.get("direct_tool_count_threshold") or 8),
        token_budget=int(cfg.get("mcp_direct_budget_tokens") or 4000),
    )
