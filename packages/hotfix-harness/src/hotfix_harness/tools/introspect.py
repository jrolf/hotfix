"""First-class harness self-awareness (`<harness_identity>`), `introspect_self`, and `manage_harness_version`."""

import json
import os

from thoughtflow import TOOL

from hotfix_harness import __version__
from hotfix_harness.config import hotfix_home, list_tfc_harnesses
from hotfix_harness.ext.version_forge import (
    activate_harness_version,
    fork_harness_version,
    last_activation_previous,
    list_forged_versions,
    revert_to_previous,
    test_harness_version,
    versions_root,
)
from hotfix_harness.sovereignty.redact import redact_object
from hotfix_harness.tools.common import coder_package_root, harness_package_root


HARNESS_CANONICAL_ID = "hfx-v5a"


def format_harness_identity_block(session):
    """Build a deterministic, cache-stable Zone 2 ``<harness_identity>`` block (no wall timestamps)."""
    self_root = harness_package_root()
    hfx_home = os.path.abspath(session.home_dir or hotfix_home())
    builds = list_tfc_harnesses(home_dir=hfx_home)
    sibling_ids = [b["id"] for b in builds]
    prov = session.config.get("default_provider") or "openrouter"
    mod = session.config.get("default_model") or "auto"
    roles = list(session.agent_registry.list_names(include_dormant=False))
    mcp_count = len(session.mcp_servers or [])
    trust_label = "trusted" if session.trusted else "untrusted"

    coder_root = coder_package_root()
    lines = [
        "<harness_identity>",
        "harness_id: %s (hotfix-harness %s)" % (HARNESS_CANONICAL_ID, __version__),
        "profile: %s | mode: %s | trust: %s" % (session.profile, session.mode, trust_label),
        "workspace_cwd: %s | project_hotfix_dir: %s" % (session.cwd, os.path.join(session.cwd, ".hotfix")),
        "self_source_root (@self/): %s (read-only via scout/read_slice/grep/ast_search)" % self_root,
    ]
    if coder_root:
        lines.append(
            "coder_source_root (@coder/): %s (read-only; fork a version to change the interface)" % coder_root
        )
    lines.extend([
        "hotfix_home: %s | versions_dir: %s" % (hfx_home, versions_root(home_dir=hfx_home)),
        "installed_versions: %s" % (", ".join(sibling_ids) if sibling_ids else "hotfix"),
        "active_model: %s/%s" % (prov, mod),
        "active_specialists (%d): %s | configured_mcp_servers: %d" % (len(roles), ", ".join(roles), mcp_count),
        "</harness_identity>",
    ])
    return "\n".join(lines)


def _list_self_modules(self_root):
    """Return a clean subsystem -> module list map for ``@self/``."""
    layout = {}
    for entry in sorted(os.listdir(self_root)):
        if entry.startswith("_") and entry != "__init__.py" and entry != "__main__.py":
            continue
        if entry == "__pycache__" or entry.endswith(".pyc"):
            continue
        full = os.path.join(self_root, entry)
        if os.path.isdir(full):
            py_files = sorted(
                f for f in os.listdir(full)
                if f.endswith((".py", ".md")) and not f.startswith(".")
            )
            layout["@self/%s/" % entry] = py_files[:30]
        elif entry.endswith(".py"):
            layout.setdefault("@self/", []).append(entry)
    return layout


def build_self_introspection_report(session, section="summary"):
    """Assemble a secret-scrubbed introspection dictionary for ``section``."""
    sec = str(section or "summary").strip().lower()
    self_root = harness_package_root()
    coder_root = coder_package_root()
    hfx_home = os.path.abspath(session.home_dir or hotfix_home())

    identity = {
        "harness_id": HARNESS_CANONICAL_ID,
        "package_version": __version__,
        "profile": session.profile,
        "mode": session.mode,
        "workspace_cwd": session.cwd,
        "trusted": bool(session.trusted),
        "self_source_root": self_root,
        "self_path_alias": "@self/",
        "coder_source_root": coder_root or "",
        "coder_path_alias": "@coder/" if coder_root else "",
        "hotfix_home": hfx_home,
        "versions_root": versions_root(home_dir=hfx_home),
        "active_provider": session.config.get("default_provider"),
        "active_model": session.config.get("default_model"),
    }

    if sec == "architecture":
        return redact_object({
            "identity": identity,
            "hierarchy": "3-level: Depth 0 Strategist -> Depth 1 Tactical Specialists -> Depth 2 Leaf Workers",
            "self_module_map": _list_self_modules(self_root),
            "read_hint": "Delegate to 'scout' with '@self/' for the engine and '@coder/' for the interface (for example '@coder/interface.py').",
        })

    if sec == "roles":
        roles_data = []
        for spec in session.agent_registry.list_specs(include_dormant=True):
            roles_data.append({
                "name": spec["name"],
                "scope": spec.get("scope"),
                "dormant": bool(spec.get("dormant")),
                "direct_mutation": bool(spec.get("direct_mutation", spec.get("mutating"))),
                "delegation_authority": spec.get("delegation_authority", "none"),
                "allowed_subdelegations": list(spec.get("allowed_subdelegations") or []),
                "tools": list(spec.get("tools") or []),
                "max_output_tokens": spec.get("max_output_tokens"),
                "description": spec.get("description"),
            })
        return redact_object({"identity": identity, "roles": roles_data})

    if sec == "tools":
        strat_tools = [t.name for t in (getattr(session, "_last_tools", None) or session.build_strategist_tools())]
        return redact_object({
            "identity": identity,
            "depth0_strategist_tools": strat_tools,
            "specialist_toolkits": {
                spec["name"]: list(spec.get("tools") or [])
                for spec in session.agent_registry.list_specs(include_dormant=False)
            },
        })

    if sec == "config":
        safe_cfg = {}
        for k, v in sorted((session.config or {}).items()):
            if "secret" in k.lower() or "key" in k.lower() or "token_ledger" in k.lower():
                continue
            if isinstance(v, (str, int, float, bool, list, dict)) or v is None:
                safe_cfg[k] = v
        return redact_object({"identity": identity, "runtime_config": safe_cfg})

    if sec == "versions":
        return redact_object({
            "identity": identity,
            "available_harnesses": list_tfc_harnesses(home_dir=hfx_home),
            "forged_versions": list_forged_versions(home_dir=hfx_home),
        })

    if sec in ("mcp", "extensions"):
        ext = session.introspect_extensions()
        if hasattr(session, "mcp_manager") and session.mcp_manager is not None:
            ext["mcp_health"] = session.mcp_manager.status_rows()
        return redact_object({"identity": identity, "extensions": ext})

    return redact_object({
        "identity": identity,
        "self_subsystems": sorted(_list_self_modules(self_root).keys()),
        "roles": list(session.agent_registry.list_names(include_dormant=False)),
        "installed_versions": [b["id"] for b in list_tfc_harnesses(home_dir=hfx_home)],
        "extensions_summary": session.introspect_extensions(),
        "tip": "Call introspect_self(section='architecture'|'roles'|'tools'|'config'|'versions'|'extensions') or read '@self/<module>.py' and '@coder/interface.py'. A change to either tree is manage_harness_version (fork, edit inside the fork, test, activate). Revert is action 'revert'.",
    })


def make_introspect_self_tool(session):
    """Build ``introspect_self`` (`concurrent_safe = True`) for Depth 0 & Specialist self-awareness."""

    def _run_introspect_self(section="summary"):
        report = build_self_introspection_report(session, section=section)
        return json.dumps(report, indent=2, sort_keys=True)

    tool = TOOL(
        name="introspect_self",
        description=(
            "Inspect Hotfix's own live architecture, `@self/` source module map, active specialist roles, "
            "toolkits, sanitized runtime config, installed/forged versions, and MCP/extension state "
            "from any working directory."
        ),
        parameters={
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "enum": ["summary", "architecture", "roles", "tools", "config", "versions", "mcp", "extensions"],
                    "description": "Aspect of Hotfix to inspect (default 'summary').",
                },
            },
        },
        fn=_run_introspect_self,
    )
    tool.concurrent_safe = True
    return tool


def make_manage_harness_version_tool(session, suspend_fn=None):
    """Build ``manage_harness_version`` for side-by-side Version Forge (list/fork/test/activate)."""

    def _run_manage_version(action="list", version="", summary="", run_unit_tests=False, overwrite=False):
        act = str(action or "list").strip().lower()
        hfx_home = os.path.abspath(session.home_dir or hotfix_home())

        if act == "list":
            return json.dumps({
                "ok": True,
                "harnesses": list_tfc_harnesses(home_dir=hfx_home),
                "forged": list_forged_versions(home_dir=hfx_home),
            }, indent=2, sort_keys=True)

        if act == "fork":
            if not version:
                return json.dumps({"ok": False, "error": "'version' is required for action='fork'."})
            res = fork_harness_version(
                version=version,
                summary=summary,
                home_dir=hfx_home,
                overwrite=bool(overwrite),
            )
            return json.dumps(redact_object(res), indent=2, sort_keys=True)

        if act == "test":
            if not version:
                return json.dumps({"ok": False, "error": "'version' is required for action='test'."})
            res = test_harness_version(
                version=version,
                home_dir=hfx_home,
                run_unit_tests=bool(run_unit_tests),
            )
            return json.dumps(redact_object(res), indent=2, sort_keys=True)

        if act == "activate":
            if not version:
                return json.dumps({"ok": False, "error": "'version' is required for action='activate'."})
            has_human_token = bool(session.capability_manager.active_human_turn_token())
            if not has_human_token and callable(suspend_fn):
                suspend_fn(
                    "Activate forged Hotfix version 'hotfix-%s' and switch this session to it?" % str(version).lstrip("hotfix-"),
                    ["Approve activation", "Keep current version"],
                    extra={"kind": "version_activate_approval", "version": version},
                )
                return json.dumps({
                    "ok": True,
                    "pending_approval": True,
                    "version": version,
                    "message": "Asked the user to confirm switching to forged version %r." % version,
                }, indent=2, sort_keys=True)

            engine = getattr(session, "_bound_engine", None)
            res = activate_harness_version(version=version, engine=engine, home_dir=hfx_home, require_verified=True)
            return json.dumps(redact_object(res), indent=2, sort_keys=True)

        if act == "revert":
            previous = last_activation_previous(hfx_home)
            if not previous:
                return json.dumps({"ok": False, "error": "No previous version is recorded."})
            has_human_token = bool(session.capability_manager.active_human_turn_token())
            if not has_human_token and callable(suspend_fn):
                suspend_fn(
                    "Return this session to %s?" % previous,
                    ["Approve return", "Keep current version"],
                    extra={"kind": "version_revert_approval", "version": previous},
                )
                return json.dumps({
                    "ok": True,
                    "pending_approval": True,
                    "version": previous,
                    "message": "Asked the user to confirm returning to %r." % previous,
                }, indent=2, sort_keys=True)
            res = revert_to_previous(home_dir=hfx_home, engine=getattr(session, "_bound_engine", None))
            return json.dumps(redact_object(res), indent=2, sort_keys=True)

        return json.dumps({"ok": False, "error": "Unknown action %r; expected list|fork|test|activate|revert." % act})

    return TOOL(
        name="manage_harness_version",
        description=(
            "Manage side-by-side Hotfix versions under `~/.hotfix/versions/hotfix-<version>` without "
            "mutating the live `@self/` or `@coder/` trees: list versions, fork a new version, run "
            "constitutional + self-check tests on a fork, activate a verified fork, or revert to the "
            "version that was current before the latest activation."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "fork", "test", "activate", "revert"],
                },
                "version": {
                    "type": "string",
                    "description": "Version slug such as '0.6.1-exp1' (stored as ~/.hotfix/versions/hotfix-0.6.1-exp1).",
                },
                "summary": {"type": "string", "description": "Description of the forged version (for fork)."},
                "run_unit_tests": {"type": "boolean", "description": "Also run unit tests during action='test'."},
                "overwrite": {"type": "boolean", "description": "Allow replacing an existing unactivated fork."},
            },
            "required": ["action"],
        },
        fn=_run_manage_version,
    )
