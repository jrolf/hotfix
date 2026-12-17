"""Role-scoped ``thoughtflow.TOOL`` toolkit builders for the 6 Specialists and control baselines."""

from hotfix_harness.tools.ast_search import make_ast_search_tool
from hotfix_harness.tools.bash_scoped import make_bash_scoped_tool, make_git_diff_tool, make_run_checks_tool
from hotfix_harness.tools.common import (
    ToolError,
    bump_workspace_epoch,
    check_path_lease,
    finalize_tool_output,
    resolve_workspace_path,
)
from hotfix_harness.tools.edit import apply_edits_to_file, make_edit_tool
from hotfix_harness.tools.mcp_router import build_mcp_tools, connect_mcp_server, load_mcp_specs
from hotfix_harness.tools.read_slice import make_read_slice_tool, make_unpack_context_tool
from hotfix_harness.tools.search import (
    make_find_tool,
    make_grep_tool,
    make_ls_tool,
    make_repo_map_tool,
    make_repo_outline_tool,
    make_search_artifact_tool,
)
from hotfix_harness.tools.toolchain import (
    ensure_recon_toolchain,
    format_recon_toolchain_header,
    prepend_toolchain_path,
)
from hotfix_harness.tools.web import make_web_fetch_tool, make_web_search_tool
from hotfix_harness.tools.write import make_write_contract_tool, make_write_tool


SPECIALIST_ROLES = ("scout", "researcher", "architect", "builder", "debugger", "verifier")


def _build_named_tool_map(runtime_ctx, mcp_servers=None):
    """Return a name -> builder lambda map for data-driven AgentRegistry tool assembly."""
    return {
        "read_slice": lambda: [make_read_slice_tool(runtime_ctx)],
        "grep": lambda: [make_grep_tool(runtime_ctx)],
        "find": lambda: [make_find_tool(runtime_ctx)],
        "ls": lambda: [make_ls_tool(runtime_ctx)],
        "repo_map": lambda: [make_repo_map_tool(runtime_ctx)],
        "repo_outline": lambda: [make_repo_outline_tool(runtime_ctx)],
        "ast_search": lambda: [make_ast_search_tool(runtime_ctx)],
        "search_artifact": lambda: [make_search_artifact_tool(runtime_ctx)],
        "edit": lambda: [make_edit_tool(runtime_ctx)],
        "write": lambda: [make_write_tool(runtime_ctx)],
        "bash_scoped": lambda: [make_bash_scoped_tool(runtime_ctx)],
        "git_diff": lambda: [make_git_diff_tool(runtime_ctx)],
        "run_checks": lambda: [make_run_checks_tool(runtime_ctx)],
        "write_contract": lambda: [make_write_contract_tool(runtime_ctx)],
        "web_search": lambda: [make_web_search_tool(runtime_ctx)],
        "web_fetch": lambda: [make_web_fetch_tool(runtime_ctx)],
        "mcp": lambda: build_mcp_tools(
            mcp_servers or [],
            dict(runtime_ctx, always_expose_mcp_gateway=True, mcp_gateway_only=True),
            budget_tokens=int((runtime_ctx.get("config") or {}).get("mcp_direct_budget_tokens", 4000)),
        ),
    }


def _bump_epoch_after_delegation(delegate_tool, runtime_ctx):
    """Make a finished sub-delegation invalidate this specialist's memoized shell reads (V7h).

    A child builder or debugger writes files through its own tool session, so this
    specialist's ``edit`` and ``write`` never see the change. Bumping the epoch here keeps
    the V7h read memo honest. The wrapper mutates the tool in place (the batch coalescer
    too, because ``MMUAgent`` prefers it) and is inert when no read is memoized.
    """
    if delegate_tool is None:
        return None
    inner_fn = delegate_tool.fn

    def _fn_then_bump(*args, **kwargs):
        try:
            return inner_fn(*args, **kwargs)
        finally:
            bump_workspace_epoch(runtime_ctx)

    delegate_tool.fn = _fn_then_bump
    inner_coalescer = getattr(delegate_tool, "coalesce_batch", None)
    if callable(inner_coalescer):

        def _coalesce_then_bump(batch_items):
            try:
                return inner_coalescer(batch_items)
            finally:
                bump_workspace_epoch(runtime_ctx)

        delegate_tool.coalesce_batch = _coalesce_then_bump
    return delegate_tool


def build_specialist_tools(role, runtime_ctx, delegate_tool=None, mcp_servers=None, agent_spec=None):
    """Build the narrowed ``thoughtflow.TOOL`` list for built-in or custom ``AgentRegistry`` roles."""
    delegate_tool = _bump_epoch_after_delegation(delegate_tool, runtime_ctx)
    if agent_spec is not None and role not in SPECIALIST_ROLES:
        tool_map = _build_named_tool_map(runtime_ctx, mcp_servers=mcp_servers)
        tools = []
        seen = set()
        for tname in agent_spec.get("tools") or ("read_slice", "grep", "find", "ls"):
            builder = tool_map.get(str(tname).strip().lower())
            if builder is None:
                continue
            for t_obj in builder():
                if t_obj.name not in seen:
                    seen.add(t_obj.name)
                    tools.append(t_obj)
        if delegate_tool is not None and delegate_tool.name not in seen:
            tools.append(delegate_tool)
        return tools

    if role == "scout":
        tools = [
            make_read_slice_tool(runtime_ctx),
            make_grep_tool(runtime_ctx),
            make_find_tool(runtime_ctx),
            make_ls_tool(runtime_ctx),
            make_repo_map_tool(runtime_ctx),
            make_ast_search_tool(runtime_ctx),
        ]
        if mcp_servers:
            mcp_ctx = dict(runtime_ctx, mcp_gateway_only=True)
            tools.extend(
                build_mcp_tools(
                    mcp_servers,
                    mcp_ctx,
                    budget_tokens=int((runtime_ctx.get("config") or {}).get("mcp_direct_budget_tokens", 4000)),
                )
            )
        if delegate_tool is not None:
            tools.append(delegate_tool)
        return tools

    if role == "researcher":
        ctx_copy = dict(runtime_ctx)
        ctx_copy["always_expose_mcp_gateway"] = True
        ctx_copy["mcp_gateway_only"] = True
        mcp_tools = build_mcp_tools(
            mcp_servers or [],
            ctx_copy,
            budget_tokens=int((runtime_ctx.get("config") or {}).get("mcp_direct_budget_tokens", 4000)),
        )
        return [
            make_web_search_tool(runtime_ctx),
            make_web_fetch_tool(runtime_ctx),
            *mcp_tools,
            make_read_slice_tool(runtime_ctx),
            make_search_artifact_tool(runtime_ctx),
        ]

    if role == "architect":
        tools = [
            make_read_slice_tool(runtime_ctx),
            make_grep_tool(runtime_ctx),
            make_find_tool(runtime_ctx),
            make_ls_tool(runtime_ctx),
            make_repo_map_tool(runtime_ctx),
            make_ast_search_tool(runtime_ctx),
            make_write_contract_tool(runtime_ctx),
        ]
        if delegate_tool is not None:
            tools.append(delegate_tool)
        return tools

    if role == "builder":
        tools = [
            make_read_slice_tool(runtime_ctx),
            make_edit_tool(runtime_ctx),
            make_write_tool(runtime_ctx),
            make_bash_scoped_tool(runtime_ctx),
            make_grep_tool(runtime_ctx),
            make_find_tool(runtime_ctx),
            make_ls_tool(runtime_ctx),
            make_repo_map_tool(runtime_ctx),
            make_ast_search_tool(runtime_ctx),
            make_git_diff_tool(runtime_ctx),
        ]
        if mcp_servers:
            mcp_ctx = dict(runtime_ctx, mcp_gateway_only=True)
            tools.extend(
                build_mcp_tools(
                    mcp_servers,
                    mcp_ctx,
                    budget_tokens=int((runtime_ctx.get("config") or {}).get("mcp_direct_budget_tokens", 4000)),
                )
            )
        if delegate_tool is not None:
            tools.append(delegate_tool)
        return tools

    if role == "debugger":
        tools = [
            make_read_slice_tool(runtime_ctx),
            make_edit_tool(runtime_ctx),
            make_write_tool(runtime_ctx),
            make_bash_scoped_tool(runtime_ctx),
            make_grep_tool(runtime_ctx),
            make_find_tool(runtime_ctx),
            make_ls_tool(runtime_ctx),
            make_repo_map_tool(runtime_ctx),
            make_ast_search_tool(runtime_ctx),
            make_search_artifact_tool(runtime_ctx),
        ]
        if delegate_tool is not None:
            tools.append(delegate_tool)
        return tools

    if role == "verifier":
        return [
            make_read_slice_tool(runtime_ctx),
            make_git_diff_tool(runtime_ctx),
            make_run_checks_tool(runtime_ctx),
            make_grep_tool(runtime_ctx),
            make_ast_search_tool(runtime_ctx),
            make_search_artifact_tool(runtime_ctx),
        ]

    raise ValueError("Unknown specialist role: %r" % (role,))


def build_monolithic_workspace_tools(runtime_ctx, mcp_servers=None):
    """Build an all-in-one tool bundle for the ``Monolithic-50k`` benchmark control baseline."""
    ctx_copy = dict(runtime_ctx)
    ctx_copy["always_expose_mcp_gateway"] = True
    return [
        make_read_slice_tool(ctx_copy),
        make_unpack_context_tool(ctx_copy),
        make_edit_tool(ctx_copy),
        make_write_tool(ctx_copy),
        make_bash_scoped_tool(ctx_copy),
        make_grep_tool(ctx_copy),
        make_find_tool(ctx_copy),
        make_ls_tool(ctx_copy),
        make_repo_map_tool(ctx_copy),
        make_ast_search_tool(ctx_copy),
        make_search_artifact_tool(ctx_copy),
        make_git_diff_tool(ctx_copy),
        make_run_checks_tool(ctx_copy),
        make_write_contract_tool(ctx_copy),
        make_web_search_tool(ctx_copy),
        make_web_fetch_tool(ctx_copy),
        *build_mcp_tools(mcp_servers or [], ctx_copy),
    ]


__all__ = [
    "SPECIALIST_ROLES",
    "ToolError",
    "apply_edits_to_file",
    "build_mcp_tools",
    "build_monolithic_workspace_tools",
    "build_specialist_tools",
    "check_path_lease",
    "connect_mcp_server",
    "ensure_recon_toolchain",
    "finalize_tool_output",
    "format_recon_toolchain_header",
    "load_mcp_specs",
    "make_ast_search_tool",
    "make_repo_outline_tool",
    "make_unpack_context_tool",
    "prepend_toolchain_path",
    "resolve_workspace_path",
]
