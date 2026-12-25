"""Portable, versioned, inheritable Team Constitution (``team.json``) for ThoughtFlow Coder V3.

Encodes an entire agent team - central orchestrator, specialist subagents, system prompts,
seed skills, delegation graph, routing bindings, runtime budgets, rules, skills, policy,
hooks, and MCP servers - in a single plain-JSON object (``schema_version: 1``).

Core operations:
  - ``build_default_team_config()`` compiles shipped V3 defaults into ``builtin:default``.
  - ``resolve_team_config(...)`` loads a ``team.json`` file or dict, resolves recursive
    ``extends`` chains (with cycle detection and ``null`` agent deletion), and enforces
    workspace model-serving policy safety.
  - ``apply_team_to_runtime_config(base_config, team_config)`` projects runtime and per-role
    model/token/reasoning settings into the standard ``config`` dict consumed by ``llm_factory``.
  - ``export_team_config(...)`` materializes a complete standalone snapshot or a minimal
    ``delta`` over ``builtin:default`` with literal secrets scrubbed to ``${ENV_VAR}``.
  - ``diff_team_configs(team_a, team_b)`` computes a deterministic structural diff between two
    team versions.
"""

import copy
import json
import os
import re

from hotfix_harness.config import (
    DEFAULT_CONFIG,
    assert_policy_safe_provider,
    merge_config,
)
from hotfix_harness.ext.hooks import HOOK_EVENTS, HookBus
from hotfix_harness.ext.policy import PolicyEngine
from hotfix_harness.prompt.assemble import load_role_disposition
from hotfix_harness.prompt.rules import load_workspace_rules
from hotfix_harness.prompt.skills import discover_extra_skills, load_seed_skill
from hotfix_harness.roles.registry import AgentRegistry, TOOL_ALIAS_MAP
from hotfix_harness.tools.mcp_router import load_mcp_specs


TEAM_SCHEMA_VERSION = 1

RUNTIME_PORTABLE_KEYS = (
    "per_agent_context_cap_tokens",
    "soft_epoch_watermark_ratio",
    "reply_reserve_tokens",
    "zone1_frozen_cap_tokens",
    "zone2_contract_cap_tokens",
    "zone4_tail_cap_tokens",
    "inline_observation_cap_tokens",
    "read_slice_inline_cap_tokens",
    "upward_verdict_cap_tokens",
    "epoch_checkpoint_cap_tokens",
    "epoch_keep_recent_turns",
    "snip_keep_recent_messages",
    "snip_batch_messages",
    "history_snip_threshold_tokens",
    "history_snip_side_tokens",
    "zone4_lazy_ratio",
    "zone2_evidence_cap_tokens",
    "force_strategist_delegation",
    "max_delegation_hops",
    "hop_max_iterations",
    "llm_call_timeout_seconds",
    "parallel_read_max_workers",
    "parallel_write_worktrees",
    "require_fresh_verifier_gate",
    "enable_fast_path",
    "tier1_max_mutated_files",
    # default_provider and default_model stay out of the builtin team on purpose.
    # They are the person's choice (settings, onboarding, the model chip). Copying
    # the shipped pair into every team runtime made apply_team_to_runtime_config
    # put a session back on OpenRouter after the person had connected another
    # provider. A team.json that sets either key still overrides, because apply
    # copies whatever runtime keys the resolved team actually contains.
    "default_thinking_level",
    "mcp_direct_budget_tokens",
    "zone2_rules_cap_tokens",
    "direct_tool_count_threshold",
)

_SECRET_LITERAL_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{12,}|Bearer\s+\S{12,})"
)


def _scrub_secret_values(obj, parent_key="", in_env=False):
    """Replace literal secret tokens with ``${ENV_VAR}`` placeholders when exporting team JSON."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            key_str = str(k)
            out[k] = _scrub_secret_values(v, parent_key=key_str, in_env=(in_env or key_str == "env"))
        return out
    if isinstance(obj, list):
        return [_scrub_secret_values(item, parent_key=parent_key, in_env=in_env) for item in obj]
    if isinstance(obj, str):
        if obj.startswith("${") and obj.endswith("}"):
            return obj
        if _SECRET_LITERAL_RE.search(obj) or (
            in_env and any(tok in parent_key.upper() for tok in ("API_KEY", "SECRET", "TOKEN", "PASSWORD"))
        ):
            env_name = re.sub(r"[^A-Za-z0-9_]+", "_", parent_key.upper()).strip("_") or "REDACTED_SECRET"
            return "${%s}" % env_name
    return obj


def build_default_team_config():
    """Compile shipped V3 defaults, built-in prompts, seed skills, and agents into ``builtin:default``."""
    runtime = {}
    for key in RUNTIME_PORTABLE_KEYS:
        if key in DEFAULT_CONFIG:
            runtime[key] = copy.deepcopy(DEFAULT_CONFIG[key])

    orch_prompt = load_role_disposition("strategist", cwd=None, home_dir=None, zone1_frozen=True)
    orchestrator = {
        "name": "strategist",
        "system_prompt": orch_prompt,
        "model": None,
        "reasoning_effort": str((DEFAULT_CONFIG.get("role_reasoning_effort") or {}).get("strategist", "low")),
        "max_output_tokens": int((DEFAULT_CONFIG.get("role_max_output_tokens") or {}).get("strategist", 2048)),
        "routing": {
            "enable_fast_path": bool(DEFAULT_CONFIG.get("enable_fast_path", True)),
            "readonly_role": "scout",
            "mutating_role": "builder",
            "verifier_role": "verifier",
            "repair_role": "debugger",
            "require_fresh_verifier_gate": bool(DEFAULT_CONFIG.get("require_fresh_verifier_gate", True)),
        },
    }

    reg = AgentRegistry(cwd=None, home_dir=None, trusted=False, bare=True)
    agents = {}
    for spec in reg.list_specs(include_dormant=True):
        rname = spec["name"]
        role_disp = load_role_disposition(rname, cwd=None, home_dir=None, zone1_frozen=True)
        # For dormant/custom built-in roles without a separate roles/<name>.md file, use the agent body.
        if role_disp == ("You are the %s specialist." % rname) and spec.get("body"):
            role_disp = spec["body"]
        agents[rname] = {
            "description": spec.get("description") or "",
            "system_prompt": role_disp,
            "seed_skill": load_seed_skill(rname),
            "tools": list(spec.get("tools") or []),
            "mutating": bool(spec.get("mutating", False)),
            "allowed_subdelegations": list(spec.get("allowed_subdelegations") or []),
            "model": None,
            "reasoning_effort": str(
                (DEFAULT_CONFIG.get("role_reasoning_effort") or {}).get(rname, spec.get("reasoning_effort") or "low")
            ),
            "max_output_tokens": int(
                (DEFAULT_CONFIG.get("role_max_output_tokens") or {}).get(rname, spec.get("max_output_tokens") or 3072)
            ),
            "dormant": bool(spec.get("dormant", False)),
        }

    return {
        "schema_version": TEAM_SCHEMA_VERSION,
        "id": "tfc-coding-default",
        "version": "1.0.0",
        "extends": None,
        "description": "Default ThoughtFlow Coder V3 50k supervisor-specialist coding team.",
        "runtime": runtime,
        "orchestrator": orchestrator,
        "agents": agents,
        "rules": [],
        "skills": [],
        "policy": {"deny": [], "ask": [], "allow": []},
        "hooks": {ev: [] for ev in HOOK_EVENTS},
        "mcp_servers": {},
    }


def _deep_merge_team(base, overlay):
    """Merge child ``overlay`` team dict onto ``base``, supporting ``agents[name] = None`` deletion."""
    merged = copy.deepcopy(base)
    for key in ("schema_version", "id", "version", "description"):
        if key in overlay and overlay[key] is not None:
            merged[key] = copy.deepcopy(overlay[key])
    if "extends" in overlay:
        merged["extends"] = overlay["extends"]

    if isinstance(overlay.get("runtime"), dict):
        merged["runtime"].update(copy.deepcopy(overlay["runtime"]))

    if isinstance(overlay.get("orchestrator"), dict):
        o_in = overlay["orchestrator"]
        for ok, ov in o_in.items():
            if ok == "routing" and isinstance(ov, dict):
                merged["orchestrator"]["routing"].update(copy.deepcopy(ov))
            else:
                merged["orchestrator"][ok] = copy.deepcopy(ov)

    if isinstance(overlay.get("agents"), dict):
        for aname, aspec in overlay["agents"].items():
            norm_name = str(aname).strip().lower()
            if aspec is None:
                merged["agents"].pop(norm_name, None)
                continue
            if not isinstance(aspec, dict):
                continue
            if norm_name in merged["agents"]:
                merged["agents"][norm_name].update(copy.deepcopy(aspec))
            else:
                merged["agents"][norm_name] = {
                    "description": "",
                    "system_prompt": "",
                    "seed_skill": "",
                    "tools": ["read_slice", "grep", "find", "ls"],
                    "mutating": False,
                    "allowed_subdelegations": [],
                    "model": None,
                    "reasoning_effort": "low",
                    "max_output_tokens": 3072,
                    "dormant": False,
                }
                merged["agents"][norm_name].update(copy.deepcopy(aspec))

    for list_key in ("rules", "skills"):
        if isinstance(overlay.get(list_key), list):
            merged[list_key] = copy.deepcopy(overlay[list_key])

    if isinstance(overlay.get("policy"), dict):
        for bucket in ("deny", "ask", "allow"):
            if isinstance(overlay["policy"].get(bucket), list):
                merged["policy"][bucket] = copy.deepcopy(overlay["policy"][bucket])

    if isinstance(overlay.get("hooks"), dict):
        for ev in HOOK_EVENTS:
            if isinstance(overlay["hooks"].get(ev), list):
                merged["hooks"][ev] = copy.deepcopy(overlay["hooks"][ev])

    if isinstance(overlay.get("mcp_servers"), dict):
        for sname, sspec in overlay["mcp_servers"].items():
            if sspec is None:
                merged["mcp_servers"].pop(sname, None)
            elif isinstance(sspec, dict):
                merged["mcp_servers"][sname] = copy.deepcopy(sspec)

    return merged


def validate_team_config(team, policy_config=None):
    """Validate a resolved portable ``team.json`` dict for schema, routing, and serving policy safety."""
    errors = []
    warnings = []
    if not isinstance(team, dict):
        return {"ok": False, "errors": ["Team config must be a JSON object."], "warnings": []}

    sv = team.get("schema_version")
    if sv != TEAM_SCHEMA_VERSION:
        errors.append("Unsupported schema_version %r; expected %d." % (sv, TEAM_SCHEMA_VERSION))

    runtime = team.get("runtime") or {}
    effective_policy = policy_config if isinstance(policy_config, dict) else (runtime if isinstance(runtime, dict) else {})
    if not isinstance(runtime, dict):
        errors.append("'runtime' must be an object.")
    else:
        try:
            assert_policy_safe_provider(
                runtime.get("default_provider") or "openrouter",
                model_id=runtime.get("default_model"),
                config=effective_policy,
            )
        except ValueError as exc:
            errors.append(str(exc))

    orch = team.get("orchestrator") or {}
    if not isinstance(orch, dict):
        errors.append("'orchestrator' must be an object.")
    else:
        if not str(orch.get("system_prompt") or "").strip():
            errors.append("orchestrator.system_prompt must be non-empty.")
        om = orch.get("model")
        if isinstance(om, dict):
            try:
                assert_policy_safe_provider(
                    om.get("provider"),
                    model_id=om.get("model"),
                    config=effective_policy,
                )
            except ValueError as exc:
                errors.append("orchestrator.model: %s" % exc)

    agents = team.get("agents") or {}
    if not isinstance(agents, dict) or not agents:
        errors.append("'agents' must be a non-empty object mapping role names to specs.")
    else:
        for rname, spec in agents.items():
            if not isinstance(spec, dict):
                errors.append("agents.%s must be an object." % rname)
                continue
            if not str(spec.get("system_prompt") or "").strip():
                warnings.append("agents.%s has an empty system_prompt." % rname)
            am = spec.get("model")
            if isinstance(am, dict):
                try:
                    assert_policy_safe_provider(
                        am.get("provider"),
                        model_id=am.get("model"),
                        config=effective_policy,
                    )
                except ValueError as exc:
                    errors.append("agents.%s.model: %s" % (rname, exc))
            for tok in spec.get("tools") or []:
                low = str(tok).strip().lower()
                if low not in TOOL_ALIAS_MAP:
                    warnings.append("agents.%s references non-builtin tool %r." % (rname, tok))

        # Validate orchestrator routing references point to defined agents (when non-null).
        routing = orch.get("routing") if isinstance(orch, dict) else {}
        if isinstance(routing, dict):
            for rkey in ("readonly_role", "mutating_role", "verifier_role", "repair_role"):
                target = routing.get(rkey)
                if target and str(target).strip().lower() not in agents:
                    errors.append(
                        "orchestrator.routing.%s references unknown agent %r." % (rkey, target)
                    )

    mcp_servers = team.get("mcp_servers") or {}
    banned_words = tuple(str(w).lower() for w in (effective_policy.get("disallowed_local_backends") or ()))
    if isinstance(mcp_servers, dict) and banned_words:
        for sname, sspec in mcp_servers.items():
            blob = json.dumps(sspec).lower()
            if any(word in blob for word in banned_words):
                errors.append("mcp_servers.%s references a banned local backend." % sname)

    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings}


def _load_team_file(path):
    """Read and parse one ``team.json`` file."""
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("Team config file %r must contain a JSON object." % path)
    return data


def resolve_team_config(team_path=None, team_dict=None, cwd=None, trusted=False, _visited=None):
    """Load and resolve a portable ``team.json`` with recursive ``extends`` and ``builtin:default`` fallback.

    Precedence:
      1. Explicit ``team_dict`` or ``team_path``
      2. If neither is provided and ``trusted=True``, optional ``<cwd>/.tfc/team.json``
      3. Otherwise ``build_default_team_config()``
    """
    visited = set(_visited or ())
    base_dir = os.path.abspath(cwd or os.getcwd())

    if team_dict is not None:
        raw = copy.deepcopy(team_dict)
        source_dir = base_dir
    elif team_path is not None:
        abs_path = os.path.abspath(team_path)
        if abs_path in visited:
            raise ValueError("Cyclic team.json extends chain detected at %r." % abs_path)
        visited.add(abs_path)
        raw = _load_team_file(abs_path)
        source_dir = os.path.dirname(abs_path)
    else:
        proj_team = os.path.join(base_dir, ".tfc", "team.json") if (cwd and trusted) else ""
        if proj_team and os.path.isfile(proj_team):
            return resolve_team_config(team_path=proj_team, cwd=cwd, trusted=trusted, _visited=visited)
        return build_default_team_config()

    extends_ref = raw.get("extends")
    if not extends_ref or str(extends_ref).strip().lower() == "builtin:default":
        parent = build_default_team_config()
    else:
        ref_str = str(extends_ref).strip()
        parent_path = ref_str if os.path.isabs(ref_str) else os.path.normpath(os.path.join(source_dir, ref_str))
        parent = resolve_team_config(team_path=parent_path, cwd=cwd, trusted=trusted, _visited=visited)

    resolved = _deep_merge_team(parent, raw)
    # Normalize agent tool aliases cleanly on load.
    for _rname, spec in resolved.get("agents", {}).items():
        norm_tools = []
        for tok in spec.get("tools") or []:
            mapped = TOOL_ALIAS_MAP.get(str(tok).strip().lower(), str(tok).strip().lower())
            if mapped not in norm_tools:
                norm_tools.append(mapped)
        spec["tools"] = norm_tools

    verdict = validate_team_config(resolved)
    if not verdict["ok"]:
        raise ValueError("Invalid team config: " + "; ".join(verdict["errors"]))
    return resolved


def apply_team_to_runtime_config(base_config, team_config):
    """Project a resolved ``team_config`` into the runtime ``config`` dict used by ``llm_factory`` and MMU."""
    if not team_config:
        return dict(base_config)

    patch = {}
    for k, v in (team_config.get("runtime") or {}).items():
        patch[k] = copy.deepcopy(v)

    role_models = dict(base_config.get("role_models") or {})
    role_efforts = dict(base_config.get("role_reasoning_effort") or {})
    role_max_out = dict(base_config.get("role_max_output_tokens") or {})

    orch = team_config.get("orchestrator") or {}
    if isinstance(orch.get("model"), dict):
        role_models["strategist"] = dict(orch["model"])
    if orch.get("reasoning_effort"):
        role_efforts["strategist"] = str(orch["reasoning_effort"])
    if orch.get("max_output_tokens"):
        role_max_out["strategist"] = int(orch["max_output_tokens"])

    routing = orch.get("routing") or {}
    if "enable_fast_path" in routing:
        patch["enable_fast_path"] = bool(routing["enable_fast_path"])
    if "require_fresh_verifier_gate" in routing:
        patch["require_fresh_verifier_gate"] = bool(routing["require_fresh_verifier_gate"])

    for rname, spec in (team_config.get("agents") or {}).items():
        if isinstance(spec.get("model"), dict):
            role_models[rname] = dict(spec["model"])
        if spec.get("reasoning_effort"):
            role_efforts[rname] = str(spec["reasoning_effort"])
        if spec.get("max_output_tokens"):
            role_max_out[rname] = int(spec["max_output_tokens"])

    patch["role_models"] = role_models
    patch["role_reasoning_effort"] = role_efforts
    patch["role_max_output_tokens"] = role_max_out
    return merge_config(base_config, patch)


def _compute_delta(default_team, current_team):
    """Compute a minimal portable delta JSON inheriting from ``builtin:default``."""
    delta = {
        "schema_version": TEAM_SCHEMA_VERSION,
        "id": current_team.get("id") or "custom-team",
        "version": current_team.get("version") or "1.0.0",
        "extends": "builtin:default",
        "description": current_team.get("description") or "",
    }

    rt_diff = {}
    for k, v in (current_team.get("runtime") or {}).items():
        if (default_team.get("runtime") or {}).get(k) != v:
            rt_diff[k] = copy.deepcopy(v)
    if rt_diff:
        delta["runtime"] = rt_diff

    orch_diff = {}
    d_orch = default_team.get("orchestrator") or {}
    c_orch = current_team.get("orchestrator") or {}
    for k, v in c_orch.items():
        if k == "routing":
            r_diff = {rk: copy.deepcopy(rv) for rk, rv in (v or {}).items() if (d_orch.get("routing") or {}).get(rk) != rv}
            if r_diff:
                orch_diff["routing"] = r_diff
        elif d_orch.get(k) != v:
            orch_diff[k] = copy.deepcopy(v)
    if orch_diff:
        delta["orchestrator"] = orch_diff

    agents_diff = {}
    d_agents = default_team.get("agents") or {}
    c_agents = current_team.get("agents") or {}
    for rname in sorted(set(d_agents.keys()) | set(c_agents.keys())):
        if rname not in c_agents:
            agents_diff[rname] = None
        elif rname not in d_agents:
            agents_diff[rname] = copy.deepcopy(c_agents[rname])
        elif d_agents[rname] != c_agents[rname]:
            sub = {k: copy.deepcopy(v) for k, v in c_agents[rname].items() if d_agents[rname].get(k) != v}
            if sub:
                agents_diff[rname] = sub
    if agents_diff:
        delta["agents"] = agents_diff

    for section in ("rules", "skills", "policy", "hooks", "mcp_servers"):
        if current_team.get(section) != default_team.get(section):
            delta[section] = copy.deepcopy(current_team.get(section))

    return delta


def export_team_config(cwd=None, home_dir=None, trusted=False, team_config=None, delta=False):
    """Materialize the active team constitution as a secret-free portable JSON dict."""
    default_team = build_default_team_config()
    if team_config is not None:
        current = copy.deepcopy(team_config)
    else:
        current = resolve_team_config(cwd=cwd, trusted=trusted)
        # Overlay active disk extensions into the exported snapshot.
        reg = AgentRegistry(cwd=cwd, home_dir=home_dir, trusted=trusted, bare=False)
        for spec in reg.list_specs(include_dormant=True):
            if spec.get("scope") != "builtin":
                current["agents"][spec["name"]] = {
                    "description": spec.get("description") or "",
                    "system_prompt": spec.get("body") or "",
                    "seed_skill": "",
                    "tools": list(spec.get("tools") or []),
                    "mutating": bool(spec.get("mutating", False)),
                    "allowed_subdelegations": list(spec.get("allowed_subdelegations") or []),
                    "model": None,
                    "reasoning_effort": spec.get("reasoning_effort") or "low",
                    "max_output_tokens": int(spec.get("max_output_tokens") or 3072),
                    "dormant": bool(spec.get("dormant", False)),
                }

        disk_rules = load_workspace_rules(cwd, home_dir=home_dir, bare=False, trusted=trusted)
        if disk_rules:
            current["rules"] = [
                {
                    "name": r["name"],
                    "always": r["always"],
                    "globs": list(r["globs"]),
                    "description": r["description"],
                    "body": r["body"],
                }
                for r in disk_rules
            ]

        disk_skills = discover_extra_skills(role=None, cwd=cwd, home_dir=home_dir, trusted=trusted, bare=False)
        if disk_skills:
            current["skills"] = [
                {
                    "name": s["name"],
                    "roles": list(s["roles"]),
                    "description": s["description"],
                    "user_invocable": s["user_invocable"],
                    "model_invocable": s["model_invocable"],
                    "context": s["context"],
                    "agent": s["agent"],
                    "body": s["body"],
                }
                for s in disk_skills
            ]

        pol = PolicyEngine(cwd=cwd, home_dir=home_dir, trusted=trusted, bare=False)
        if any(pol.rules.get(b) for b in ("deny", "ask", "allow")):
            current["policy"] = copy.deepcopy(pol.rules)

        hbus = HookBus(cwd=cwd, home_dir=home_dir, trusted=trusted, bare=False)
        if any(hbus._shell_hooks.get(ev) for ev in HOOK_EVENTS):
            current["hooks"] = copy.deepcopy(hbus._shell_hooks)

        mcp_specs = load_mcp_specs(cwd=cwd, trusted=trusted, home_dir=home_dir)
        if mcp_specs:
            current["mcp_servers"] = {s["name"]: {k: v for k, v in s.items() if k != "name"} for s in mcp_specs}

    out = _compute_delta(default_team, current) if delta else current
    return _scrub_secret_values(out)


def diff_team_configs(team_a, team_b):
    """Return a deterministic structural diff between two resolved team config dicts."""
    diff = {
        "meta_changes": {},
        "runtime_changes": {},
        "orchestrator_changes": {},
        "agents_added": [],
        "agents_removed": [],
        "agents_modified": {},
        "sections_changed": [],
    }

    for key in ("id", "version", "description"):
        if team_a.get(key) != team_b.get(key):
            diff["meta_changes"][key] = {"from": team_a.get(key), "to": team_b.get(key)}

    rt_a = team_a.get("runtime") or {}
    rt_b = team_b.get("runtime") or {}
    for k in sorted(set(rt_a.keys()) | set(rt_b.keys())):
        if rt_a.get(k) != rt_b.get(k):
            diff["runtime_changes"][k] = {"from": rt_a.get(k), "to": rt_b.get(k)}

    oa = team_a.get("orchestrator") or {}
    ob = team_b.get("orchestrator") or {}
    for k in sorted(set(oa.keys()) | set(ob.keys())):
        if oa.get(k) != ob.get(k):
            diff["orchestrator_changes"][k] = {"from": oa.get(k), "to": ob.get(k)}

    aa = team_a.get("agents") or {}
    ab = team_b.get("agents") or {}
    for rname in sorted(set(aa.keys()) | set(ab.keys())):
        if rname not in aa:
            diff["agents_added"].append(rname)
        elif rname not in ab:
            diff["agents_removed"].append(rname)
        elif aa[rname] != ab[rname]:
            field_diffs = {}
            for fk in sorted(set(aa[rname].keys()) | set(ab[rname].keys())):
                if aa[rname].get(fk) != ab[rname].get(fk):
                    field_diffs[fk] = {"from": aa[rname].get(fk), "to": ab[rname].get(fk)}
            diff["agents_modified"][rname] = field_diffs

    for section in ("rules", "skills", "policy", "hooks", "mcp_servers"):
        if team_a.get(section) != team_b.get(section):
            diff["sections_changed"].append(section)

    diff["identical"] = not any([
        diff["meta_changes"],
        diff["runtime_changes"],
        diff["orchestrator_changes"],
        diff["agents_added"],
        diff["agents_removed"],
        diff["agents_modified"],
        diff["sections_changed"],
    ])
    return diff
