"""Central parameterized configuration contract and model-serving policy checks for TFC V2.

Every quantitative threshold governing context budgets, cache epochs, delegation depth,
concurrency, and semantic retrieval lives in ``DEFAULT_CONFIG`` as one plain-dict source
of truth. Configurations layer cleanly from lowest to highest precedence:

    1. ``DEFAULT_CONFIG`` (shipped defaults in this module)
    2. Workspace ``config/settings.json`` compatibility defaults (provider, model, thinking)
    3. User global ``<HOTFIX_HOME>/settings.json``
    4. Project-local ``<cwd>/.tfc/settings.json``
    5. Explicit CLI flags or live Studio Protocol v2 ``update_config`` patches

MODEL-SERVING POLICY INVARIANT
------------------------------
In accordance with the workspace ``AGENTS.md`` rule, local endpoints on this machine must
point exclusively to ``AI-SERVER-01`` at ``http://localhost:8741/v1`` (MLX backend). Ollama,
``llama.cpp``, ``llama-server``, and raw subprocess ports (such as ``8081`` or ``11434``) are
refused everywhere, including chat, decision, and embedding configurations.
"""

import copy
import json
import os
import re
import shutil
import sys
from urllib.parse import urlparse


AI_SERVER_PORT = 8741
LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]")
BANNED_PROVIDER_WORDS = ("ollama", "llama.cpp", "llamacpp", "llama-server")


DEFAULT_CONFIG = {
    # 1. Central Context Engineering and Token Ceilings (applies per-agent independently)
    "per_agent_context_cap_tokens": 64000,
    "soft_epoch_watermark_ratio": 0.86,
    "reply_reserve_tokens": 4096,
    "zone1_frozen_cap_tokens": 3200,
    "zone2_contract_cap_tokens": 4000,
    "zone4_tail_cap_tokens": 1200,
    "inline_observation_cap_tokens": 1500,
    "shell_inline_cap_tokens": 1400,
    "search_inline_cap_tokens": 800,
    "read_slice_inline_cap_tokens": 3500,
    "upward_verdict_cap_tokens": 1200,
    "epoch_checkpoint_cap_tokens": 1500,
    "epoch_keep_recent_turns": 4,

    # 1b. V3a Append-Only Zone 3 + Legacy V2a Snipping Controls + Lazy Zone 4
    "append_only_zone3": True,
    "single_prefix_default": True,
    "snip_keep_recent_messages": 8,
    "snip_batch_messages": 6,
    "history_snip_threshold_tokens": 600,
    "history_snip_side_tokens": 250,
    "zone4_lazy_ratio": 0.85,
    "zone2_evidence_cap_tokens": 1500,

    # 2. 70/30 Context Purity vs KV-Cache Governor
    "context_purity_weight": 0.70,
    "prompt_cache_weight": 0.30,
    "cache_read_price_ratio": 0.10,
    "cache_ttl_seconds": 300,
    "preserve_intra_turn_reasoning": True,

    # 3. Delegation Tree and Concurrency Governance
    "force_strategist_delegation": True,
    "max_delegation_hops": 3,
    "hop_max_iterations": [44, 44, 16, 8],
    "llm_call_timeout_seconds": 180,
    "parallel_read_max_workers": 3,
    "parallel_write_worktrees": False,
    "require_fresh_verifier_gate": True,
    "enable_fast_path": True,
    "tier1_max_mutated_files": 2,

    # 4. Retrieval and Vector Similarity (ThoughtFlow EMBED + NumPy)
    "enable_vector_index": True,
    "vector_top_k": 8,
    "vector_min_cosine": 0.32,
    "embedding_provider": None,
    "embedding_model": None,

    # 5. Model Selection and Per-Role Reasoning / Output Ceilings
    "default_provider": "openrouter",
    "default_model": "z-ai/glm-5.3",
    "default_thinking_level": "off",
    # Full-screen interface color theme id (see hotfix_harness/conversation/themes.py); switched live with /theme.
    "theme": "slate-paper",
    # Which ThoughtFlow Coder build the global ``tfc`` launcher starts: ``latest`` (highest
    # runnable ``legacy/tf-coder-v*``) or a build id such as ``tfc-v4b``. Switched live with /harness.
    "default_harness": "latest",
    "role_models": {},
    "role_reasoning_effort": {
        "strategist": "low",
        "scout": "low",
        "researcher": "low",
        "architect": "low",
        "builder": "low",
        "debugger": "low",
        "verifier": "low",
    },
    "role_max_output_tokens": {
        "strategist": 8192,
        "scout": 4096,
        "researcher": 4096,
        "architect": 8192,
        "builder": 16384,
        "debugger": 16384,
        "verifier": 8192,
    },
    "mcp_direct_budget_tokens": 4000,

    # 6. V3 Extensibility, Copy-On-Import, and Sovereign Self-Evolution
    "bare": False,
    "zone2_rules_cap_tokens": 1800,
    "direct_tool_count_threshold": 8,
    "enable_self_evolution": True,

    # 7. V3a Phase-Budget Governor, Runaway-CoT Guard, and Workspace Integrity
    "trial_wall_budget_seconds": None,
    "trial_token_budget": None,
    "first_draft_max_turns": 6,
    "first_draft_wall_ratio": 0.35,
    "hard_draft_max_turns": 10,
    "hard_draft_wall_ratio": 0.55,
    "stabilize_budget_ratio": 0.75,
    "hard_wrap_budget_ratio": 0.88,
    "hard_clamp_budget_ratio": 0.95,
    "runaway_cot_threshold_tokens": 9000,
    "protect_baseline_tests": True,
    "eval_preserve_git_diff": False,

    # 8. V3b/V3c Zero-Cold-Drop Warm Spine, Length Recovery & Warm Tier-1 Repair
    "deterministic_fast_path_verdict": True,
    "tier2_only_on_failure_or_multifile": True,
    "max_length_truncation_retries": 2,
    "warm_tier1_repair_max_iters": 6,

    # 9. V4a Stage Clock, Per-Call Ceilings, Green Closure (docs/V4A_DESIGN.md)
    # Slice A: the clean-room verifier reserves this fraction of the cooperative turn budget.
    # It is a floor, not a cap: builder time left unused rolls forward to verify and repair.
    # An agent's ``budget_share`` frontmatter overrides it for that role.
    "verifier_budget_share": 0.20,
    # Slice A: how many check -> repair rounds the fast path may run inside the turn budget.
    "max_verify_rounds": 2,
    # Slice A: a re-verification round needs at least this many seconds left to start.
    "min_verifier_seconds": 30,
    # Slice B: per-call ceiling = clamp(fraction * stage_remaining, floor, cap), where the cap
    # is ``call_ceiling_draft_s`` before the agent's first write and ``call_ceiling_working_s``
    # after. A call that hits its ceiling is abandoned and the agent gets a write-now notice.
    "per_call_ceiling_enabled": True,
    # V4b: turn loop. "eval" (library default) is V4a exactly; the CLI, TUI, and RPC entry
    # points apply tfc.conversation.INTERACTIVE_CONFIG ("interactive": the Strategist owns
    # every reply and the per-call ceiling is off). See docs/V4B_CONVERSATION_DESIGN.md.
    "profile": "eval",
    # V4b: starting session mode (auto | agent | plan | ask); ask and plan are read-only on
    # every hop. Interactive entry points start in agent mode (INTERACTIVE_CONFIG).
    "session_mode": "auto",
    # V4b: treat policy "ask" rules as allow (interactive sessions are YOLO; nobody is
    # prompted mid-tool). Off for eval, where "ask" keeps refusing the tool.
    "policy_ask_as_allow": False,
    # V4b: character budget of the conversation brief attached to specialist contracts.
    "conversation_brief_chars": 4000,
    "call_ceiling_fraction": 0.3333,
    "call_ceiling_draft_s": 45,
    "call_ceiling_working_s": 90,
    "call_ceiling_floor_s": 15,
    "max_ceiling_recoveries": 3,
    # Slice D: a builder/debugger may hand off only after a passing executable check that
    # follows its last edit; otherwise it is nudged to write and run one (bounded retries).
    "require_green_closure": True,
    "max_green_closure_nudges": 2,
    # Slice E: V3a/V3c governors superseded by the Stage Clock and call ceilings. Off by
    # default; flip to True to restore V3c behavior for ablations.
    "enable_stabilize_verify": False,
    "enable_hard_wrap_up": False,
    "enable_runaway_cot_guard": False,
    # V4c umbrella: every V4c benchmark behavior (draft-first tool gating, forced drafts,
    # reduced-thinking ceiling retries, token-aware finishing, contract-aware verification)
    # runs only when this is True AND the profile is "eval" (see ``eval_enforced``). It
    # defaults to False and ``INTERACTIVE_CONFIG`` pins it False, so a person using ``tfc``
    # interactively never sees tool blocking, forced drafts, or changed verifier prompts.
    # The HARNESS SAGE runner turns it on for ``tfc-v4c`` trials.
    "eval_enforcement": False,

    "disallowed_local_backends": [],
    "allowed_local_ports": [],


    # V4c Slice A (draft-first, all inert unless ``eval_enforced``): after COMMIT_DRAFT_HARD plus
    # this many model calls with no edit, a builder is offered only the lock tools; once pressure
    # reaches ``forced_draft_pressure`` (or the lock held this many more calls) it is offered only
    # the forced tools, at most ``forced_draft_max`` times; ``max_no_draft_reentries`` bounds the
    # re-entries after a builder stops without writing anything.
    "draft_lock_after_turns": 2,
    "draft_lock_allowed_tools": ["edit", "write", "read_slice", "run_checks"],
    "forced_draft_pressure": 0.60,
    "forced_draft_after_lock_turns": 3,
    "forced_draft_max": 2,
    "forced_draft_tools": ["edit", "write"],
    "max_no_draft_reentries": 2,
    # V4c Slice B (inert unless ``eval_enforced``): after a per-call ceiling abort and before the
    # first draft, the retry caps ``max_tokens`` and lowers reasoning effort; after
    # ``ceiling_abort_force_after`` consecutive aborts the builder gets the Slice A forced draft.
    "ceiling_retry_max_tokens": 8000,
    "ceiling_retry_reasoning_effort": "low",
    "ceiling_abort_force_after": 2,
    # V4c Slice D: token axis of the Stage Clock. Under eval enforcement every model call adds
    # its tokens to one ledger shared by all agents of the trial, and no new call starts once
    # the ledger reaches this fraction of ``trial_token_budget``, so the trial ends cleanly
    # with its workspace intact instead of by HTTP 429 at the proxy.
    "token_finish_ratio": 0.92,
    # V4c Slice E: verifier temp files (TMPDIR/GOTMPDIR) go to one per-workspace directory that is
    # deleted whenever it grows past this many MiB, and 'go test ./...' is refused under eval.
    "verifier_scratch_quota_mb": 512,
}


def eval_enforced(config):
    """Return True only when V4c eval enforcement is on AND the session is an eval session.

    Two conditions on purpose. ``eval_enforcement`` is the switch the benchmark runner flips.
    The ``profile`` check is defense in depth: an interactive session (profile ``interactive``)
    can never enforce, even if a stray config file or environment sets ``eval_enforcement``.

    Examples::

        >>> eval_enforced({"eval_enforcement": True, "profile": "eval"})
        True
        >>> eval_enforced({"eval_enforcement": True, "profile": "interactive"})
        False
        >>> eval_enforced({"profile": "eval"})
        False
    """
    cfg = config or {}
    if not bool(cfg.get("eval_enforcement", False)):
        return False
    return str(cfg.get("profile", "eval")) == "eval"




STRICT_AI_SERVER_POLICY = {
    "disallowed_local_backends": ["ollama", "llama.cpp", "llamacpp", "llama-server"],
    "allowed_local_ports": [8741],
}


def hotfix_home(env=None):
    """Return global Hotfix home (``$HOTFIX_HOME``, else ``$TFC_HOME``, else ``~/.hotfix``)."""
    source = env if env is not None else os.environ
    configured = source.get("HOTFIX_HOME") or source.get("TFC_HOME")
    if configured:
        return os.path.abspath(os.path.expanduser(configured))
    return os.path.expanduser("~/.hotfix")


tfc_home = hotfix_home


def project_hotfix_dir(cwd=None):
    """Return ``<cwd>/.hotfix`` for project-scoped durable state and prompt overrides."""
    base = os.path.abspath(cwd or os.getcwd())
    return os.path.join(base, ".hotfix")


project_tfc_dir = project_hotfix_dir


def project_legacy_tfc_dir(cwd=None):
    """Return legacy ``<cwd>/.tfc`` when present for backward-compatible overrides."""
    base = os.path.abspath(cwd or os.getcwd())
    return os.path.join(base, ".tfc")


def is_project_meta_path(rel):
    """Return True when ``rel`` is Hotfix/TFC durable state (not user source)."""
    clean = str(rel or "").strip().lstrip("./").replace("\\", "/")
    for prefix in (".tfc/", ".hotfix/", "tfc/", "hotfix/"):
        if clean.startswith(prefix):
            return True
    return clean in (".tfc", ".hotfix", "tfc", "hotfix")


def packaged_data_dir():
    """Return the directory holding packaged ``data/models.json``."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def workspace_root():
    """Return the PI-CODER workspace root two levels above ``legacy/tf-coder-v2``."""
    package_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.dirname(package_dir)
    projects_dir = os.path.dirname(project_root)
    return os.path.dirname(projects_dir)


_TFC_PROJECT_RE = re.compile(r"^tf-coder-v(\d+)(?:\.(\d+))?([a-z]*)$")


def project_root():
    """Return the installed package root for this Hotfix harness build (wheel or editable ``src`` layout)."""
    package_dir = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(package_dir)
    if os.path.basename(parent) == "src":
        return os.path.dirname(parent)
    return parent


def normalize_harness_id(name):
    """Return the canonical build id (``tfc-v4b``) for ``v4b``, ``tfc-v4b``, or ``tf-coder-v4b``; ``latest`` stays.

    Example::

        >>> normalize_harness_id("V4c")
        'tfc-v4c'
    """
    text = str(name or "").strip().lower()
    if text in ("", "latest"):
        return "latest"
    if text in ("hotfix", "hfx"):
        return "hotfix"
    for prefix in ("tf-coder-", "tfc-"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return "tfc-" + text


def list_tfc_harnesses(projects_dir=None, active_root=None):
    """List the conversational ThoughtFlow Coder builds that can be switched to, oldest first.

    A build qualifies when ``legacy/tf-coder-v*`` has an executable ``bin/hotfix``, a
    ``.venv/bin/python``, and ``tfc/tui/interface.py`` (the V4b-and-later conversational
    client); earlier builds have no resumable ``SessionEngine`` and are skipped.

    Returns a list of dicts: ``id`` (``tfc-v4b``), ``version`` (``v4b``), ``path``, ``bin``,
    and ``active`` (True for the build this process is running).
    """
    projects = projects_dir or os.path.join(workspace_root(), "projects")
    active = os.path.realpath(active_root or project_root())
    rows = []
    try:
        entries = os.listdir(projects)
    except OSError:
        entries = []
    for entry in entries:
        match = _TFC_PROJECT_RE.match(entry)
        if not match:
            continue
        path = os.path.join(projects, entry)
        launcher = ""
        for candidate in ("hotfix", "hfx", "tfc"):
            launch_path = os.path.join(path, "bin", candidate)
            if os.access(launch_path, os.X_OK):
                launcher = launch_path
                break
        venv_python = os.path.join(path, ".venv", "bin", "python")
        clients = (
            os.path.join(path, "hotfix_coder", "interface.py"),
            os.path.join(path, "tfc", "tui", "interface.py"),
        )
        if not (launcher and os.path.isfile(venv_python) and any(os.path.isfile(p) for p in clients)):
            continue
        version = entry[len("tf-coder-"):]
        key = (int(match.group(1)), int(match.group(2) or 0), match.group(3) or "")
        rows.append((key, {
            "id": "tfc-" + version,
            "version": version,
            "path": path,
            "bin": launcher,
            "active": os.path.realpath(path) == active,
        }))
    rows.sort(key=lambda item: item[0])
    discovered = [row for _, row in rows]
    if projects_dir is not None:
        return discovered
    return _merge_standalone_hotfix_build(discovered, active)


def _merge_standalone_hotfix_build(rows, active_realpath):
    """Ensure the running Hotfix install appears in harness listings for standalone installs."""
    from hotfix_harness import __version__

    root = os.path.realpath(project_root())
    for row in rows:
        if os.path.realpath(row.get("path") or "") == root:
            return rows
    standalone = {
        "id": "hotfix",
        "version": __version__,
        "path": root,
        "bin": shutil.which("hotfix") or sys.executable,
        "active": root == active_realpath,
    }
    if not rows:
        return [standalone]
    merged = list(rows)
    merged.append(standalone)
    merged.sort(key=lambda row: (not row.get("active"), str(row.get("version") or "")))
    return merged


def is_local_host(hostname):
    """Return True when ``hostname`` resolves to the local machine."""
    if not hostname:
        return False
    lowered = hostname.lower()
    if lowered in LOCAL_HOSTS:
        return True
    return lowered.endswith(".local")


def _policy_lists(config=None, env=None):
    """Resolve disallowed backend tokens and allowed localhost ports."""
    cfg = config or {}
    source = env if env is not None else os.environ
    disallowed = list(cfg.get("disallowed_local_backends") or [])
    allowed_ports = list(cfg.get("allowed_local_ports") or [])
    env_dis = source.get("HOTFIX_DISALLOWED_LOCAL_BACKENDS") or source.get("TFC_DISALLOWED_LOCAL_BACKENDS")
    if env_dis:
        disallowed = [part.strip() for part in str(env_dis).split(",") if part.strip()]
    env_ports = source.get("HOTFIX_ALLOWED_LOCAL_PORTS") or source.get("TFC_ALLOWED_LOCAL_PORTS")
    if env_ports:
        allowed_ports = []
        for part in str(env_ports).split(","):
            part = part.strip()
            if part:
                try:
                    allowed_ports.append(int(part))
                except ValueError:
                    pass
    return disallowed, allowed_ports


def assert_policy_safe_provider(provider_name, base_url=None, model_id=None, config=None):
    """Raise ValueError when provider, model, or URL violates configured serving policy."""
    disallowed, allowed_ports = _policy_lists(config=config)
    fields = [
        ("provider", provider_name or ""),
        ("model", model_id or ""),
        ("base_url", base_url or ""),
    ]
    for label, text in fields:
        lowered = str(text).lower()
        for banned in disallowed:
            if banned and banned.lower() in lowered:
                raise ValueError(
                    "Model-serving policy violation in %s %r: %r is banned."
                    % (label, text, banned)
                )
    if base_url and allowed_ports:
        parsed = urlparse(str(base_url))
        if is_local_host(parsed.hostname):
            port = parsed.port
            if port is None:
                port = 443 if parsed.scheme == "https" else 80
            if int(port) not in allowed_ports:
                raise ValueError(
                    "Model-serving policy violation: local URL %r port %s not in %s."
                    % (base_url, port, allowed_ports)
                )


def _read_json_dict(path):
    """Read a JSON dictionary from ``path``; return ``{}`` when absent."""
    if not path or not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        return {}
    return data


def _translate_pi_settings(raw):
    """Map shared workspace ``config/settings.json`` keys onto TFC V2 keys when present."""
    mapped = {}
    if raw.get("defaultProvider"):
        mapped["default_provider"] = raw["defaultProvider"]
    if raw.get("defaultModel"):
        mapped["default_model"] = raw["defaultModel"]
    if raw.get("defaultThinkingLevel"):
        mapped["default_thinking_level"] = raw["defaultThinkingLevel"]
    return mapped


def merge_config(base, patch):
    """Return a deep-copied plain dict merging ``patch`` onto ``base`` and validating policy."""
    merged = copy.deepcopy(base)
    if not patch:
        return merged

    for key, value in patch.items():
        if key in ("role_models", "role_reasoning_effort", "role_max_output_tokens") and isinstance(value, dict):
            existing = dict(merged.get(key) or {})
            existing.update(copy.deepcopy(value))
            merged[key] = existing
        else:
            merged[key] = copy.deepcopy(value)

    validate_config(merged)
    return merged


def validate_config(config):
    """Validate numeric invariants and model-serving policy across ``config``."""
    cap = int(config.get("per_agent_context_cap_tokens") or 0)
    if cap < 4096:
        raise ValueError("per_agent_context_cap_tokens must be at least 4096, got %r" % (cap,))

    ratio = float(config.get("soft_epoch_watermark_ratio") or 0.0)
    if ratio <= 0.10 or ratio >= 1.0:
        raise ValueError("soft_epoch_watermark_ratio must be in (0.10, 1.0), got %r" % (ratio,))

    hops = int(config.get("max_delegation_hops") or 0)
    if hops < 1 or hops > 6:
        raise ValueError("max_delegation_hops must be between 1 and 6, got %r" % (hops,))

    assert_policy_safe_provider(
        config.get("default_provider"),
        model_id=config.get("default_model"),
        config=config,
    )
    if config.get("embedding_provider") or config.get("embedding_model"):
        assert_policy_safe_provider(
            config.get("embedding_provider"),
            model_id=config.get("embedding_model"),
            config=config,
        )
    for role_spec in (config.get("role_models") or {}).values():
        if isinstance(role_spec, dict):
            assert_policy_safe_provider(
                role_spec.get("provider"),
                base_url=role_spec.get("base_url"),
                model_id=role_spec.get("model"),
                config=config,
            )


def load_config(cwd=None, overrides=None, env=None):
    """Load and validate the layered plain-dict configuration for ``cwd``."""
    home = hotfix_home(env=env)
    proj = project_hotfix_dir(cwd=cwd)
    legacy_proj = project_legacy_tfc_dir(cwd=cwd)

    home_settings_path = os.path.join(home, "settings.json")
    proj_settings_path = os.path.join(proj, "settings.json")
    legacy_settings = os.path.join(legacy_proj, "settings.json")

    config = copy.deepcopy(DEFAULT_CONFIG)
    for settings_path in (home_settings_path, proj_settings_path, legacy_settings):
        patch = _read_json_dict(settings_path)
        if settings_path == legacy_settings:
            patch = _translate_pi_settings(patch) if patch else patch
        if "default_thinking_level" in patch:
            config["thinking_explicit"] = True
        config = merge_config(config, patch)

    source_env = env if env is not None else os.environ
    env_patch = {}
    wall = source_env.get("HOTFIX_WALL_BUDGET_SEC") or source_env.get("TFC_WALL_BUDGET_SEC")
    if wall:
        try:
            env_patch["trial_wall_budget_seconds"] = max(30, int(float(wall)))
        except ValueError:
            pass
    tok = source_env.get("HOTFIX_TOKEN_BUDGET") or source_env.get("TFC_TOKEN_BUDGET")
    if tok:
        try:
            env_patch["trial_token_budget"] = max(20000, int(tok))
        except ValueError:
            pass
    if env_patch:
        config = merge_config(config, env_patch)

    if overrides:
        if "default_thinking_level" in overrides:
            config["thinking_explicit"] = True
        config = merge_config(config, overrides)
    return config


def save_user_settings(updates, home_dir=None, env=None, policy_config=None):
    """Merge ``updates`` into ``<HOTFIX_HOME>/settings.json`` and write it atomically.

    Validates any provider or model keys against the active model-serving policy before
    writing. Existing keys in ``settings.json`` that are not in ``updates`` are preserved.

    Returns:
        str: Absolute path of the updated settings file.
    """
    if not isinstance(updates, dict):
        raise ValueError("updates must be a dict")
    target_dir = home_dir or hotfix_home(env=env)
    path = os.path.join(target_dir, "settings.json")
    current = _read_json_dict(path)
    merged = dict(current)
    merged.update(updates)
    if "default_provider" in updates or "default_model" in updates:
        effective_policy = policy_config if policy_config is not None else merged
        assert_policy_safe_provider(
            updates.get("default_provider"),
            model_id=updates.get("default_model"),
            config=effective_policy,
        )
    os.makedirs(target_dir, exist_ok=True)
    tmp_path = path + ".tmp.%d" % os.getpid()
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(merged, handle, indent=2)
        handle.write("\n")
    os.replace(tmp_path, path)
    return path


def scaled_budgets(config):
    """Compute concrete token ceilings scaled coherently to ``per_agent_context_cap_tokens``.

    At the default ``50,000``-token ceiling, this returns the exact specification numbers:
      - ``cap``: 50,000
      - ``soft_watermark``: 40,000
      - ``reply_reserve``: 4,096
      - ``prompt_hard_cap``: 45,904
      - ``zone1_cap``: 3,200
      - ``zone2_cap``: 4,000
      - ``zone4_cap``: 1,200

    When a caller or benchmark configures a tighter ceiling (for example ``16,000`` or
    ``32,000`` tokens), fixed reservations scale down proportionally so Zone 1, Zone 2,
    Zone 4, and the reply reserve never starve Zone 3's active trajectory space.
    """
    cap = int(config["per_agent_context_cap_tokens"])
    scale = min(1.0, float(cap) / 50000.0)

    reply_reserve = min(int(config["reply_reserve_tokens"]), max(512, int(round(cap * 0.12))))
    if cap >= 50000:
        reply_reserve = int(config["reply_reserve_tokens"])

    zone1_cap = max(800, int(round(int(config["zone1_frozen_cap_tokens"]) * scale)))
    zone2_cap = max(800, int(round(int(config["zone2_contract_cap_tokens"]) * scale)))
    zone4_cap = max(300, int(round(int(config["zone4_tail_cap_tokens"]) * scale)))
    checkpoint_cap = max(500, int(round(int(config.get("epoch_checkpoint_cap_tokens", 1500)) * scale)))
    inline_obs_cap = max(250, int(round(int(config.get("inline_observation_cap_tokens", 1500)) * scale)))
    read_slice_inline_cap = max(400, int(round(int(config.get("read_slice_inline_cap_tokens", 2200)) * scale)))

    prompt_hard_cap = max(1024, cap - reply_reserve)
    soft_watermark = min(
        prompt_hard_cap,
        int(round(cap * float(config["soft_epoch_watermark_ratio"]))),
    )
    zone3_budget = max(512, prompt_hard_cap - zone1_cap - zone2_cap - zone4_cap)

    return {
        "cap": cap,
        "soft_watermark": soft_watermark,
        "reply_reserve": reply_reserve,
        "prompt_hard_cap": prompt_hard_cap,
        "zone1_cap": zone1_cap,
        "zone2_cap": zone2_cap,
        "zone3_budget": zone3_budget,
        "zone4_cap": zone4_cap,
        "checkpoint_cap": checkpoint_cap,
        "inline_obs_cap": inline_obs_cap,
        "read_slice_inline_cap": read_slice_inline_cap,
    }


def trial_tokens_used(config, own_total=0):
    """Return tokens spent by the whole trial so far, falling back to ``own_total``.

    Under V4c eval enforcement the strategist plants ``trial_token_ledger`` (a plain dict with a
    ``total`` key) in the config. Config copies are shallow, so every agent of the trial shares
    that one dict and adds to it. Without a ledger the caller's own per-agent total is returned.

    Examples::

        >>> trial_tokens_used({"trial_token_ledger": {"total": 900}}, own_total=100)
        900
        >>> trial_tokens_used({}, own_total=100)
        100
    """
    ledger = (config or {}).get("trial_token_ledger")
    if isinstance(ledger, dict):
        return max(int(ledger.get("total") or 0), int(own_total))
    return int(own_total)


def token_budget_exhausted(config):
    """Return True when an enforced trial has spent ``token_finish_ratio`` of its token budget."""
    if not eval_enforced(config):
        return False
    budget = config.get("trial_token_budget")
    ledger = config.get("trial_token_ledger")
    if not budget or float(budget) <= 0 or not isinstance(ledger, dict):
        return False
    limit = float(budget) * float(config.get("token_finish_ratio", 0.92))
    return trial_tokens_used(config) >= limit
