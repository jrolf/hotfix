"""First-class harness self-awareness (`<harness_identity>`), `introspect_self`, and `manage_harness_version`.

One identity, stated once. The generation badge (``HFX-V7D``), the slug
(``hfx-v7d``), and both package versions all come from
``hotfix_harness.__init__`` and the installed ``hotfix_coder`` package, never
from a constant restated here. That is what stops the Zone 2 greeting from
claiming a version the running process is not.
"""

import json
import os
import subprocess
import sys

from thoughtflow import TOOL

from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__
from hotfix_harness.config import hotfix_home, list_tfc_harnesses, project_hotfix_dir
from hotfix_harness.ext.version_forge import (
    activate_harness_version,
    delete_forged_version,
    fork_harness_version,
    last_activation_previous,
    list_forged_versions,
    revert_to_previous,
    test_harness_version,
    versions_root,
)
from hotfix_harness.prompt.assemble import IDENTITY_REFERENCE_DOCS, identity_doc_source
from hotfix_harness.sovereignty.redact import redact_object
from hotfix_harness.tools.common import coder_package_root, harness_package_root, studio_package_root


def _package_version(package_root, dist_name):
    """Return the version string for an optional Hotfix package, or ``""``.

    The number is read from the package source the running process would
    import. Package metadata is only a fallback, because an editable install
    keeps whatever version was current when it was linked, and the greeting
    must never quote a number the tree does not actually have.
    """
    if package_root:
        init_path = os.path.join(package_root, "__init__.py")
        try:
            with open(init_path, "r", encoding="utf-8") as handle:
                for line in handle:
                    stripped = line.strip()
                    if stripped.startswith("__version__"):
                        return stripped.split("=", 1)[1].strip().strip("\"'")
        except OSError:
            pass
    from importlib import metadata

    try:
        return str(metadata.version(dist_name))
    except Exception:
        return ""


def _coder_version():
    """Return the installed ``hotfix_coder`` version, or ``""`` when it is absent."""
    return _package_version(coder_package_root(), "hotfix-coder")


def _studio_version():
    """Return the installed ``hotfix_studio`` version, or ``""`` when it is absent."""
    return _package_version(studio_package_root(), "hotfix-studio")


def _active_git_state(package_root):
    """Return ``(branch@short-sha, dirty)`` for the checkout holding the running package.

    Empty when the tree is not a git checkout, which is normal for a frozen
    eval snapshot. Read-only subprocess calls with a short timeout; this
    block is built on every turn, so it must never block or raise.
    """
    state = ""
    coder_dirty = False
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=package_root,
            capture_output=True,
            text=True,
            timeout=2,
        )
        if top.returncode == 0:
            git_top = (top.stdout or "").strip()
            branch = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=git_top,
                capture_output=True,
                text=True,
                timeout=2,
            )
            sha = subprocess.run(
                ["git", "rev-parse", "--short=12", "HEAD"],
                cwd=git_top,
                capture_output=True,
                text=True,
                timeout=2,
            )
            status = subprocess.run(
                ["git", "status", "--porcelain", "--", package_root],
                cwd=git_top,
                capture_output=True,
                text=True,
                timeout=2,
            )
            if branch.returncode == 0 and sha.returncode == 0:
                state = "%s@%s" % ((branch.stdout or "").strip(), (sha.stdout or "").strip())
            coder_dirty = bool(status.returncode == 0 and (status.stdout or "").strip())
    except Exception:
        state = ""
    return state, coder_dirty


def _distribution_facts(name):
    """Return ``{"version", "path"}`` for an installed distribution, or ``{}`` when absent."""
    from importlib import metadata

    try:
        dist = metadata.distribution(name)
    except Exception:
        return {}
    try:
        return {"version": str(dist.version), "path": str(dist.locate_file(""))}
    except Exception:
        return {"version": str(dist.version), "path": ""}


def _inactive_builds(builds, self_root):
    """Return one label per build on disk that is not the running one.

    ``list_tfc_harnesses`` merges the generations with every forged
    directory, so a stale fork can appear beside the live build with no
    marker. Labeling each inactive row ``inactive`` is what keeps the agent
    from telling a person it is "running on top of" a fork it is not using.
    """
    labels = []
    active_real = os.path.realpath(self_root)
    for build in builds:
        build_path = os.path.realpath(str(build.get("path") or ""))
        if build_path and build_path == active_real:
            continue
        if build.get("active"):
            continue
        # A generation this release ships but has not unpacked yet is
        # choosable, not on disk; naming it here would overstate what exists.
        if build.get("on_disk") is False:
            continue
        labels.append(
            "%s (inactive, verified=%s, changed_files=%s)"
            % (
                build.get("id") or build.get("version") or "unknown",
                "yes" if build.get("verified") else "no",
                build.get("changed_files_count", "?") if build.get("forged") else "n/a",
            )
        )
    return labels


def format_harness_identity_block(session):
    """Build a deterministic, cache-stable Zone 2 ``<harness_identity>`` block (no wall timestamps).

    Exactly one build is named as active, with its source path and git state.
    Every other build on disk is listed as inactive so a greeting can never
    claim the running process is a fork it merely found on disk.
    """
    self_root = harness_package_root()
    hfx_home = os.path.abspath(session.home_dir or hotfix_home())
    builds = list_tfc_harnesses(home_dir=hfx_home)
    prov = session.config.get("default_provider") or "openrouter"
    mod = session.config.get("default_model") or "auto"
    roles = list(session.agent_registry.list_names(include_dormant=False))
    mcp_count = len(session.mcp_servers or [])
    trust_label = "trusted" if session.trusted else "untrusted"

    coder_root = coder_package_root()
    coder_ver = _coder_version()
    studio_root = studio_package_root()
    studio_ver = _studio_version()
    git_state, git_dirty = _active_git_state(self_root)
    inactive = _inactive_builds(builds, self_root)

    packages = "hotfix-harness %s" % __version__
    if coder_ver:
        packages += ", hotfix-coder %s" % coder_ver
    if studio_ver:
        packages += ", hotfix-studio %s" % studio_ver
    lines = [
        "<harness_identity>",
        "harness: %s (%s, %s)" % (HARNESS_GENERATION, HARNESS_ID, packages),
        "profile: %s | mode: %s | trust: %s" % (session.profile, session.mode, trust_label),
        "workspace_cwd: %s | project_hotfix_dir: %s" % (session.cwd, project_hotfix_dir(session.cwd)),
        "active_build_source (@self/): %s%s"
        % (self_root, (" | git %s%s" % (git_state, ", dirty" if git_dirty else "")) if git_state else ""),
    ]
    if coder_root:
        lines.append(
            "coder_source_root (@coder/): %s (read-only; fork a version to change the interface)" % coder_root
        )
    if studio_root:
        lines.append(
            "studio_source_root (@studio/): %s (read-only; fork a version to change the browser IDE)" % studio_root
        )
    lines.extend([
        "hotfix_home: %s | versions_dir: %s" % (hfx_home, versions_root(home_dir=hfx_home)),
        "other_builds_on_disk: %s" % ("; ".join(inactive) if inactive else "none"),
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
    studio_root = studio_package_root()
    hfx_home = os.path.abspath(session.home_dir or hotfix_home())
    coder_ver = _coder_version()
    studio_ver = _studio_version()
    git_state, git_dirty = _active_git_state(self_root)

    identity = {
        "harness_generation": HARNESS_GENERATION,
        "harness_id": HARNESS_ID,
        "harness_version": __version__,
        "coder_version": coder_ver,
        "studio_version": studio_ver,
        "profile": session.profile,
        "mode": session.mode,
        "workspace_cwd": session.cwd,
        "trusted": bool(session.trusted),
        "active_build_source": self_root,
        "git_state": git_state,
        "git_dirty": bool(git_dirty),
        "self_path_alias": "@self/",
        "coder_source_root": coder_root or "",
        "coder_path_alias": "@coder/" if coder_root else "",
        "studio_source_root": studio_root or "",
        "studio_path_alias": "@studio/" if studio_root else "",
        "hotfix_home": hfx_home,
        "versions_root": versions_root(home_dir=hfx_home),
        "active_provider": session.config.get("default_provider"),
        "active_model": session.config.get("default_model"),
    }

    if sec == "runtime":
        # Why the running interpreter and library paths are here: a report of
        # "which Hotfix am I" is incomplete without knowing which Python and
        # which ThoughtFlow are executing, because a stale install in a
        # different environment looks identical from the outside.
        return redact_object({
            "identity": identity,
            "python_executable": sys.executable,
            "python_version": sys.version.split()[0],
            "thoughtflow": _distribution_facts("thoughtflow"),
            "numpy": _distribution_facts("numpy"),
        })

    if sec == "architecture":
        return redact_object({
            "identity": identity,
            "hierarchy": "3-level: Depth 0 Strategist -> Depth 1 Tactical Specialists -> Depth 2 Leaf Workers",
            "self_module_map": _list_self_modules(self_root),
            "read_hint": "Delegate to 'scout' with '@self/' for the engine, '@coder/' for the terminal interface (for example '@coder/interface.py'), and '@studio/' for the browser IDE (for example '@studio/server.py').",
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

    if sec == "identity":
        # Points at the written record of who Hotfix is, so identity answers are read,
        # not improvised. SOUL.md is already in the system prompt; the reference docs
        # are read on demand with read_slice.
        def _source_label(name):
            path = identity_doc_source(name, home_dir=hfx_home)
            if not path:
                return "missing"
            if path.startswith(hfx_home):
                return "override"
            return "shipped"

        reference_docs = []
        for name in IDENTITY_REFERENCE_DOCS:
            reference_docs.append({
                "name": name,
                "read_path": "@self/prompt/identity/%s" % name,
                "source": _source_label(name),
            })
        soul_source = _source_label("SOUL.md")
        return redact_object({
            "identity": identity,
            "soul": {
                "in_system_prompt": session.profile == "interactive" and soul_source != "missing",
                "source": soul_source,
                "read_path": "@self/prompt/identity/SOUL.md",
            },
            "reference_docs": reference_docs,
            "override_dir": os.path.join(hfx_home, "prompt", "identity"),
            "tip": "Read a reference doc with read_slice('@self/prompt/identity/<FILE>.md') before answering identity questions. Overrides in override_dir replace the shipped file; a 0-byte file disables it.",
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
        "other_builds_on_disk": _inactive_builds(list_tfc_harnesses(home_dir=hfx_home), self_root),
        "extensions_summary": session.introspect_extensions(),
        "tip": "Call introspect_self(section='identity'|'architecture'|'roles'|'tools'|'config'|'versions'|'runtime'|'extensions') or read '@self/<module>.py', '@coder/interface.py', and '@studio/server.py'. A change to any of those trees is manage_harness_version (fork, edit inside the fork, test, activate). Revert is action 'revert'.",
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
                    "enum": ["summary", "identity", "architecture", "roles", "tools", "config", "versions", "runtime", "mcp", "extensions"],
                    "description": "Aspect of Hotfix to inspect (default 'summary').",
                },
            },
        },
        fn=_run_introspect_self,
    )
    tool.concurrent_safe = True
    return tool


def _forge_row_for_version(hfx_home, version):
    """Return the ``list_forged_versions`` row naming ``version``, or ``None``.

    The agent may type either the bare slug or the ``hotfix-<slug>`` id, so both spellings
    are matched. ``None`` means no such build exists yet; callers must not treat that as
    "zero changes", because the real error is a missing fork.
    """
    wanted = str(version or "").strip()
    if not wanted:
        return None
    bare = wanted[len("hotfix-"):] if wanted.lower().startswith("hotfix-") else wanted
    wanted_id = "hotfix-%s" % bare
    for row in list_forged_versions(home_dir=hfx_home):
        if row.get("id") == wanted_id or row.get("version") == bare:
            return row
    return None


def _zero_diff_refusal(action, version, row):
    """Return the refusal payload for a fork that would prove nothing, or ``None``.

    A fork is a byte-for-byte copy of its baseline until someone edits it. Testing that
    copy passes every check and proves nothing about a fix; activating it replaces a
    working harness with an identical one. Both are refused here, in the agent-facing
    tool, so the Version Forge library keeps its frozen-snapshot semantics.

    ``action`` is ``"test"`` or ``"activate"``. ``row`` is the ``list_forged_versions``
    row, or ``None`` when no such build exists (a missing fork keeps its own error).
    """
    if row is None:
        return None
    count = int(row.get("changed_files_count") or 0)
    recorded_count = row.get("last_test_changed_files_count")
    last_test_was_empty = recorded_count == 0
    empty_now = count == 0
    if action == "test" and not empty_now:
        return None
    if action == "activate" and not (empty_now or last_test_was_empty):
        return None

    version_slug = row.get("version") or str(version).strip()
    if action == "test":
        message = (
            "This fork has no changes since its baseline, so a green test would prove nothing. "
            "Edit it under '@forge/%s/' first, then test it again." % version_slug
        )
    else:
        message = (
            "This fork has no changes since its baseline, so there is nothing to activate. "
            "Edit it under '@forge/%s/' first, test it, then activate it." % version_slug
        )
    return {
        "ok": False,
        "id": row.get("id") or "hotfix-%s" % version_slug,
        "changed_files": [],
        "changed_files_count": count,
        "error": message,
    }


def make_manage_harness_version_tool(session, suspend_fn=None):
    """Build ``manage_harness_version`` for side-by-side Version Forge (list/fork/test/activate/delete)."""

    def _run_manage_version(action="list", version="", summary="", run_unit_tests=False, overwrite=False):
        act = str(action or "list").strip().lower()
        hfx_home = os.path.abspath(session.home_dir or hotfix_home())

        if act == "list":
            forged_rows = list_forged_versions(home_dir=hfx_home)
            counts = {
                str(row.get("id") or ""): int(row.get("changed_files_count") or 0)
                for row in forged_rows
            }
            harness_rows = list_tfc_harnesses(home_dir=hfx_home)
            for row in harness_rows:
                # Every row carries the count so a zero-diff fork is visible before it is
                # tested or activated. The built-in build has no baseline commit and is
                # therefore always 0; a forged row keeps its own measured number.
                row["changed_files_count"] = counts.get(str(row.get("id") or ""), 0)
            return json.dumps({
                "ok": True,
                "harnesses": harness_rows,
                "forged": forged_rows,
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
            refusal = _zero_diff_refusal("test", version, _forge_row_for_version(hfx_home, version))
            if refusal is not None:
                return json.dumps(refusal, indent=2, sort_keys=True)
            res = test_harness_version(
                version=version,
                home_dir=hfx_home,
                run_unit_tests=bool(run_unit_tests),
            )
            changed = list(res.get("changed_files") or [])
            res = dict(res)
            res["changed_files_count"] = len(changed)
            if not changed and res.get("ok"):
                # Defense in depth: the library can also report a green run with an empty
                # diff (for example a fork whose edits were reverted). The tool still says so.
                res["ok"] = False
                res["error"] = (
                    "This fork has no changes since its baseline, so a green test proves nothing. "
                    "Edit it under '@forge/%s/' first, then test again." % str(version).strip()
                )
            return json.dumps(redact_object(res), indent=2, sort_keys=True)

        if act == "activate":
            if not version:
                return json.dumps({"ok": False, "error": "'version' is required for action='activate'."})
            refusal = _zero_diff_refusal("activate", version, _forge_row_for_version(hfx_home, version))
            if refusal is not None:
                return json.dumps(refusal, indent=2, sort_keys=True)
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

        if act == "delete":
            if not version:
                return json.dumps({"ok": False, "error": "'version' is required for action='delete'."})
            engine = getattr(session, "_bound_engine", None)
            active_root = None
            if engine is not None and getattr(engine, "session", None) is not None:
                # The session's own package is the tree this process imported, which is the
                # only reliable "active" answer when the engine is bound.
                active_root = harness_package_root()
            res = delete_forged_version(version=version, home_dir=hfx_home, active_root=active_root)
            return json.dumps(redact_object(res), indent=2, sort_keys=True)

        return json.dumps({
            "ok": False,
            "error": "Unknown action %r; expected list|fork|test|activate|revert|delete." % act,
        })

    return TOOL(
        name="manage_harness_version",
        description=(
            "Manage side-by-side Hotfix versions under `~/.hotfix/versions/hotfix-<version>` without "
            "mutating the live `@self/`, `@coder/`, or `@studio/` trees: list versions, fork a new version, run "
            "constitutional + self-check tests on a fork, activate a verified fork, revert to the "
            "version that was current before the latest activation, or delete an inactive unverified "
            "fork. A fork with no changes since its baseline cannot be tested or activated; edit it "
            "under '@forge/<version>/' first."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "fork", "test", "activate", "revert", "delete"],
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


def make_lookup_trace_tool(session):
    """Build ``lookup_trace`` (`concurrent_safe = True`) so the agent can inspect its own traces."""

    def _run_lookup_trace(trace_id="", include_turn=True):
        from hotfix_harness.conversation.store import default_sessions_dir, find_trace

        sessions_dir = str(
            (getattr(session, "config", None) or {}).get("sessions_dir") or default_sessions_dir()
        )
        result = find_trace(
            sessions_dir,
            trace_id,
            current_session_id=getattr(session, "session_id", None),
            cwd=getattr(session, "cwd", None),
        )
        if not include_turn and isinstance(result, dict):
            result.pop("turn_events", None)
        return json.dumps(result, indent=2, sort_keys=True, default=str)

    tool = TOOL(
        name="lookup_trace",
        description=(
            "Look up a 16-character Hotfix event/trace ID (such as the Trace ID shown in a turn footer) "
            "across recent session event logs and return the matched event and surrounding turn context "
            "(user prompt, thoughts, tool calls, metrics, and reply) for self-analysis."
        ),
        parameters={
            "type": "object",
            "properties": {
                "trace_id": {
                    "type": "string",
                    "description": "The 16-character event/trace ID (or unique prefix) to look up.",
                },
                "include_turn": {
                    "type": "boolean",
                    "description": "Include all events from the matching turn (default true).",
                },
            },
            "required": ["trace_id"],
        },
        fn=_run_lookup_trace,
    )
    tool.concurrent_safe = True
    return tool
