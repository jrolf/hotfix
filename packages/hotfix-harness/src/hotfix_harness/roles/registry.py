"""Data-driven ``AgentRegistry`` replacing hardcoded 6-role specialist tables in TFC V3.

Loads built-in specialist definitions from ``tfc/prompt/agents_builtin/*.md`` and overlays
custom user (``<HOTFIX_HOME>/agents/*.md``) and project (``<cwd>/.tfc/agents/*.md``, trusted
repos only) agents. Dormant agents (such as ``evolver``) are hidden from active delegation
lists unless explicitly requested, preserving zero daily overhead.
"""

import os

from hotfix_harness.config import project_hotfix_dir, project_legacy_tfc_dir, hotfix_home
from hotfix_harness.prompt.frontmatter import first_summary_line, parse_frontmatter


BUILTIN_AGENTS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "prompt",
    "agents_builtin",
)

# Canonical tool alias normalization so imported Cursor/Claude agents map cleanly to TFC V3 tools.
TOOL_ALIAS_MAP = {
    "read": "read_slice",
    "read_file": "read_slice",
    "read_slice": "read_slice",
    "grep": "grep",
    "search": "grep",
    "find": "find",
    "glob": "find",
    "ls": "ls",
    "repo_map": "repo_map",
    "repo_outline": "repo_outline",
    "ast_search": "ast_search",
    "ast-grep": "ast_search",
    "search_artifact": "search_artifact",
    "edit": "edit",
    "write": "write",
    "bash": "bash_scoped",
    "bash_scoped": "bash_scoped",
    "shell": "bash_scoped",
    "git_diff": "git_diff",
    "run_checks": "run_checks",
    "write_contract": "write_contract",
    "web_search": "web_search",
    "web_fetch": "web_fetch",
    "mcp": "mcp",
}


def _to_list(val):
    """Normalize a frontmatter string or list into a clean list of lowercase strings."""
    if not val:
        return []
    if isinstance(val, str):
        return [item.strip().lower() for item in val.split(",") if item.strip()]
    if isinstance(val, list):
        return [str(item).strip().lower() for item in val if str(item).strip()]
    return []


def _parse_budget_share(val):
    """Return a frontmatter ``budget_share`` as a float in ``(0, 1)``, or ``None``.

    ``budget_share`` lets an agent reserve a fraction of the cooperative turn budget in the
    V4a Stage Clock (``tfc/roles/stage_clock.py``). For example ``budget_share: 0.20`` on the
    verifier reserves 20% of the trial for the clean-room audit. Missing, malformed, or
    out-of-range values return ``None`` so the stage stays flexible.
    """
    if val is None or val == "":
        return None
    try:
        share = float(val)
    except (TypeError, ValueError):
        return None
    if 0.0 < share < 1.0:
        return share
    return None


VALID_DELEGATION_AUTHORITIES = ("none", "readonly", "tactical_mutating")


def _infer_delegation_authority(raw_authority, direct_mutation, subdelegations):
    """Normalize or infer ``delegation_authority`` separately from ``direct_mutation``."""
    explicit = str(raw_authority or "").strip().lower()
    if explicit in VALID_DELEGATION_AUTHORITIES:
        return explicit
    if not subdelegations:
        return "none"
    if direct_mutation or any(child in ("builder", "debugger") for child in subdelegations):
        return "tactical_mutating"
    return "readonly"


def _parse_agent_file(path, source_scope="builtin"):
    """Parse one Markdown agent spec into a normalized plain dict."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            raw = handle.read()
    except OSError:
        return None

    meta, body = parse_frontmatter(raw)
    stem = os.path.splitext(os.path.basename(path))[0].strip().lower()
    name = str(meta.get("name") or stem).strip().lower()
    if not name:
        return None

    raw_tools = _to_list(meta.get("tools"))
    norm_tools = []
    for tok in raw_tools:
        mapped = TOOL_ALIAS_MAP.get(tok, tok)
        if mapped not in norm_tools:
            norm_tools.append(mapped)
    if not norm_tools:
        norm_tools = ["read_slice", "grep", "find", "ls"]

    default_mut = any(t in ("edit", "write", "bash_scoped") for t in norm_tools)
    if "direct_mutation" in meta:
        direct_mutation = bool(meta.get("direct_mutation"))
    else:
        direct_mutation = bool(meta.get("mutating", default_mut))
    subdelegations = _to_list(meta.get("allowed_subdelegations"))
    delegation_authority = _infer_delegation_authority(
        meta.get("delegation_authority"),
        direct_mutation=direct_mutation,
        subdelegations=subdelegations,
    )
    desc = str(meta.get("description") or "").strip() or first_summary_line(body)

    return {
        "name": name,
        "description": desc,
        "tools": norm_tools,
        "mutating": direct_mutation,
        "direct_mutation": direct_mutation,
        "delegation_authority": delegation_authority,
        "allowed_subdelegations": subdelegations,
        "max_output_tokens": int(meta.get("max_output_tokens") or 3072),
        "reasoning_effort": str(meta.get("reasoning_effort") or "low").strip().lower(),
        "dormant": bool(meta.get("dormant", False)),
        "budget_share": _parse_budget_share(meta.get("budget_share")),
        "body": body.strip(),
        "path": path,
        "scope": source_scope,
    }


class AgentRegistry:
    """Data-driven registry of built-in, portable ``team.json``, and custom specialist agents."""

    def __init__(self, cwd=None, home_dir=None, trusted=False, bare=False, team_agents=None, hermetic=False):
        self.cwd = cwd
        self.home_dir = home_dir
        self.trusted = bool(trusted)
        self.bare = bool(bare)
        self.team_agents = dict(team_agents) if isinstance(team_agents, dict) else None
        self.hermetic = bool(hermetic)
        self._agents = {}
        self.reload()

    def _normalize_team_agent(self, name, raw):
        """Normalize one ``team.json`` agent spec dict into the canonical registry shape."""
        norm_tools = []
        for tok in _to_list(raw.get("tools")):
            mapped = TOOL_ALIAS_MAP.get(tok, tok)
            if mapped not in norm_tools:
                norm_tools.append(mapped)
        if not norm_tools:
            norm_tools = ["read_slice", "grep", "find", "ls"]
        default_mut = any(t in ("edit", "write", "bash_scoped") for t in norm_tools)
        if "direct_mutation" in raw:
            direct_mutation = bool(raw.get("direct_mutation"))
        else:
            direct_mutation = bool(raw.get("mutating", default_mut))
        subdelegations = _to_list(raw.get("allowed_subdelegations"))
        delegation_authority = _infer_delegation_authority(
            raw.get("delegation_authority"),
            direct_mutation=direct_mutation,
            subdelegations=subdelegations,
        )
        sys_prompt = str(raw.get("system_prompt") or raw.get("body") or "").strip()
        return {
            "name": str(name).strip().lower(),
            "description": str(raw.get("description") or "").strip() or first_summary_line(sys_prompt),
            "tools": norm_tools,
            "mutating": direct_mutation,
            "direct_mutation": direct_mutation,
            "delegation_authority": delegation_authority,
            "allowed_subdelegations": subdelegations,
            "max_output_tokens": int(raw.get("max_output_tokens") or 3072),
            "reasoning_effort": str(raw.get("reasoning_effort") or "low").strip().lower(),
            "dormant": bool(raw.get("dormant", False)),
            "budget_share": _parse_budget_share(raw.get("budget_share")),
            "body": sys_prompt,
            "system_prompt": sys_prompt,
            "seed_skill": str(raw.get("seed_skill") or "").strip(),
            "path": "<team.json>",
            "scope": "team",
        }

    def reload(self):
        """Reload built-in/team agents and (unless ``bare`` or ``hermetic``) user/project ``.tfc/agents/*.md``."""
        loaded = {}
        if self.team_agents is not None:
            for rname, raw in self.team_agents.items():
                if isinstance(raw, dict):
                    spec = self._normalize_team_agent(rname, raw)
                    loaded[spec["name"]] = spec
        else:
            if os.path.isdir(BUILTIN_AGENTS_DIR):
                for fname in sorted(os.listdir(BUILTIN_AGENTS_DIR)):
                    if fname.startswith(".") or fname == "README.md" or not fname.endswith(".md"):
                        continue
                    spec = _parse_agent_file(os.path.join(BUILTIN_AGENTS_DIR, fname), source_scope="builtin")
                    if spec:
                        loaded[spec["name"]] = spec

        if not self.bare and not self.hermetic:
            disk_roots = [("user", os.path.join(self.home_dir or hotfix_home(), "agents"))]
            if self.cwd and self.trusted:
                disk_roots.append(("project", os.path.join(project_hotfix_dir(self.cwd), "agents")))
                disk_roots.append(("project-legacy", os.path.join(project_legacy_tfc_dir(self.cwd), "agents")))
            for scope_label, folder in disk_roots:
                if not os.path.isdir(folder):
                    continue
                for fname in sorted(os.listdir(folder)):
                    if fname.startswith(".") or fname == "README.md" or not fname.endswith(".md"):
                        continue
                    spec = _parse_agent_file(os.path.join(folder, fname), source_scope=scope_label)
                    if spec:
                        loaded[spec["name"]] = spec

        self._agents = loaded
        return self._agents

    def get(self, name):
        """Return the normalized agent spec dict for ``name``, or ``None``."""
        return self._agents.get(str(name or "").strip().lower())

    def has(self, name):
        """Return True if ``name`` is registered (active or dormant)."""
        return self.get(name) is not None

    def list_names(self, include_dormant=False):
        """Return ordered role names (built-in 6 first, then custom alphabetically)."""
        canonical = ["scout", "researcher", "architect", "builder", "debugger", "verifier"]
        out = []
        for c in canonical:
            spec = self._agents.get(c)
            if spec and (include_dormant or not spec.get("dormant")):
                out.append(c)
        for name in sorted(self._agents.keys()):
            if name in out:
                continue
            spec = self._agents[name]
            if include_dormant or not spec.get("dormant"):
                out.append(name)
        return tuple(out)

    def list_specs(self, include_dormant=False):
        """Return list of agent spec dicts in deterministic order."""
        return [self._agents[n] for n in self.list_names(include_dormant=include_dormant)]

    def is_mutating(self, name):
        """Return True if role ``name`` holds ``direct_mutation`` authority on workspace files."""
        spec = self.get(name)
        if spec is None:
            return False
        return bool(spec.get("direct_mutation", spec.get("mutating")))

    def direct_mutation(self, name):
        """Return True if role ``name`` directly mutates repository files."""
        return self.is_mutating(name)

    def delegation_authority(self, name):
        """Return ``'none' | 'readonly' | 'tactical_mutating'`` for ``name``."""
        r = str(name or "").strip().lower()
        if r == "strategist":
            return "tactical_mutating"
        spec = self.get(r)
        if spec is None:
            return "none"
        return str(spec.get("delegation_authority") or "none")

    def budget_share(self, name):
        """Return the agent's reserved ``budget_share`` fraction, or ``None`` when flexible."""
        spec = self.get(name)
        if spec is None:
            return None
        return spec.get("budget_share")

    def allowed_subdelegations(self, role):
        """Return tuple of child role names ``role`` is allowed to delegate to."""
        r = str(role or "").strip().lower()
        if r == "strategist":
            return self.list_names(include_dormant=False)
        spec = self.get(r)
        if spec is None:
            return ()
        return tuple(spec.get("allowed_subdelegations") or ())

    def custom_agents_catalog(self):
        """Render a compact Zone 2 summary of custom (non-builtin, non-dormant) agents, or ``''``."""
        customs = [
            spec for spec in self.list_specs(include_dormant=False)
            if spec.get("scope") != "builtin"
        ]
        if not customs:
            return ""
        lines = ["Custom Project/User Specialists available via delegate_task:"]
        for spec in customs[:20]:
            mode = "mutating" if spec["mutating"] else "read-only"
            lines.append("- %s (%s): %s" % (spec["name"], mode, spec["description"]))
        return "\n".join(lines)
