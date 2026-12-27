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
from urllib.parse import urlparse
from hotfix_harness.relpath import normalize_rel_path


AI_SERVER_PORT = 8741
LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]")
BANNED_PROVIDER_WORDS = ("ollama", "llama.cpp", "llamacpp", "llama-server")

# Interactive OpenRouter starting model, and the model used when a config names
# OpenRouter and leaves the model id blank. DeepSeek V4.1 Flash is the row the
# catalog pins to DeepInfra FP8. A session whose person connected a different
# provider uses that provider's model; this id is only the OpenRouter default.
DEFAULT_OPENROUTER_MODEL = "deepseek/deepseek-v4.1-flash-1017"


DEFAULT_CONFIG = {
    # 1. Central Context Engineering and Token Ceilings (applies per-agent independently)
    "per_agent_context_cap_tokens": 128000,
    "soft_epoch_watermark_ratio": 0.85,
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
    # V7c C1: raised from 2500 so a full scout map (up to 8 spans) usually pre-reads whole.
    "zone2_evidence_cap_tokens": 3500,

    # 2. 70/30 Context Purity vs KV-Cache Governor
    "context_purity_weight": 0.70,
    "prompt_cache_weight": 0.30,
    "cache_read_price_ratio": 0.10,
    "cache_ttl_seconds": 300,
    "preserve_intra_turn_reasoning": True,
    "strip_historical_reasoning": True,
    "freeze_zone2_across_epochs": True,
    "enable_sticky_cache_routing": True,

    # 3. Delegation Tree and Concurrency Governance
    "force_strategist_delegation": True,
    "max_delegation_hops": 2,
    "max_delegation_depth": 2,
    "hop_max_iterations": [44, 44, 16, 8],
    "llm_call_timeout_seconds": 150,
    "stall_watchdog_seconds": 150,
    "parallel_read_max_workers": 8,
    "parallel_write_worktrees": True,
    "require_fresh_verifier_gate": True,
    "enable_fast_path": True,
    "tier1_max_mutated_files": 32,

    # 4. Retrieval and Vector Similarity (ThoughtFlow EMBED + NumPy)
    "enable_vector_index": True,
    "vector_top_k": 8,
    "vector_min_cosine": 0.32,
    "embedding_provider": None,
    "embedding_model": None,

    # 5. Model Selection and Per-Role Reasoning / Output Ceilings
    # OpenRouter is the shipped starting provider. The model id is
    # DEFAULT_OPENROUTER_MODEL (DeepSeek V4.1 Flash). Setup replaces both
    # fields with the provider and model the person actually connected.
    "default_provider": "openrouter",
    "default_model": DEFAULT_OPENROUTER_MODEL,
    "default_thinking_level": "off",
    # Full-screen interface color theme id (see hotfix_harness/conversation/themes.py); switched live with /theme.
    "theme": "slate-paper",
    # Which Hotfix build the global ``hotfix`` launcher starts: the built-in
    # ``hfx-v7c`` harness by default, or a build id such as ``hotfix-0.11.1``.
    # ``latest``, ``default``, ``hotfix``, ``hfx``, and ``hfx-v7c`` all resolve
    # to the built-in harness. Switched live with /harness.
    "default_harness": "hfx-v7a",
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
        "strategist": 32768,
        "scout": 4096,
        "researcher": 4096,
        "architect": 8192,
        "builder": 32768,
        "debugger": 32768,
        "verifier": 8192,
    },
    "mcp_direct_budget_tokens": 4000,

    # 6. V3 Extensibility, Copy-On-Import, and Sovereign Self-Evolution
    "bare": False,
    "zone2_rules_cap_tokens": 1800,
    "direct_tool_count_threshold": 8,
    "enable_self_evolution": True,

    # 7. V3a/V5 Phase-Budget Governor, Pacing Reminder, and Workspace Integrity
    "trial_wall_budget_seconds": None,
    "trial_token_budget": None,
    "first_draft_max_turns": 10,
    "first_draft_wall_ratio": 0.35,
    "hard_draft_max_turns": 14,
    "hard_draft_max_tokens": 240000,
    "hard_draft_token_ratio": 0.28,
    "hard_draft_wall_ratio": 0.50,
    "pacing_reminder_turns": 8,
    "pacing_reminder_budget_ratio": 0.20,
    # V7b keeps these V7a circuit breakers. The first certification slice turned them
    # off and Lane B builders spent the whole budget on read-only shell calls, then
    # exited with an empty diff (zero_diff 2/26 -> 13/26 on ergo-1.0, 2/24 -> 11/24
    # on deepseek-v4.1-flash). The soft pacing reminder did not replace the hard stop.
    "bash_recon_max_consecutive": 2,
    "enable_executor_draft_gate": True,
    "enable_scout_prelocalization": True,
    "scout_preloc_min_files": 25,
    "scout_preloc_max_iters": 6,
    "scout_preloc_max_wall_s": 60,
    "scout_preloc_wall_ratio": 0.12,
    "scout_preloc_max_tokens": 80000,
    "scout_preloc_token_ratio": 0.08,
    # V7c scope before search and closing discipline (docs/HOTFIX_V7C_MASTER_PLAN.md).
    # Every key below applies identically in eval and interactive sessions: V7c keeps the
    # two profiles apart only by identity and persona.
    #   find_wall_seconds / survey_wall_seconds: walls after which find and ls(survey=true)
    #     return the partial answer they have, labeled as partial.
    #   grep_broad_file_threshold: a content grep over a directory that matches more files
    #     than this answers with per-file counts first.
    #   survey_file_cap / survey_large_file_count: per-folder counting cap and the "large" tag.
    #   handoff_reask_max_iterations: turns granted to an empty scout handoff's single re-ask.
    #   scout_saturation_calls: calls without a new file path before a scout's close notice.
    #   post_green_fuse_calls: non-mutating calls after a green check before the close notice.
    #   scout_preloc_min_source_modules: Lane T scouts once a container holds this many
    #     source files, whatever git says about tracked files.
    #   recon_split_max_areas: most parallel area scouts one broad scout contract becomes.
    "find_wall_seconds": 10,
    "grep_broad_file_threshold": 20,
    "survey_wall_seconds": 6,
    "survey_file_cap": 20000,
    "survey_large_file_count": 5000,
    "handoff_reask_max_iterations": 2,
    "enable_search_memo": True,
    "scout_saturation_calls": 4,
    "post_green_fuse_calls": 3,
    "scout_preloc_min_source_modules": 3,
    "enable_recon_auto_split": True,
    "recon_split_max_areas": 4,
    "enable_architect_locked_parallel_builders": False,
    "builder_max_scout_delegations": 2,
    "builder_max_debugger_delegations": 1,
    "enable_lane_c_multi_contract": True,
    "enable_reproduce_first": True,
    "enable_acceptance_author": False,
    "enable_acceptance_author_eval": False,
    "disable_acceptance_author": False,
    "long_result_spill_chars": 8000,
    "shell_memory_watchdog_mb": 2800,
    "enable_scicode_substep_checkpoint": False,
    "stabilize_budget_ratio": 0.75,
    "hard_wrap_budget_ratio": 0.88,
    "hard_clamp_budget_ratio": 0.95,
    "runaway_cot_threshold_tokens": 9000,
    "protect_baseline_tests": True,
    "enforce_hard_path_lease": False,
    "shell_firehose_kill_mb": 16,
    "eval_preserve_git_diff": False,

    # 8. V3b/V3c Zero-Cold-Drop Warm Spine, Length Recovery & Warm Tier-1 Repair
    "deterministic_fast_path_verdict": True,
    "tier2_only_on_failure_or_multifile": True,
    "max_length_truncation_retries": 2,
    "warm_tier1_repair_max_iters": 6,

    # 9. V5 Dual-Axis Stage Clock, Stall Watchdog, Green Closure, and Completion Critic
    # Pre-stop verification and warm repair reserve 12% of both wall seconds and trial tokens
    # (14% under eval_enforcement so warm_repair retains ~90k-100k tokens after Critic).
    # It is a floor, not a cap: builder time or tokens left unused roll forward to verify and repair.
    "verifier_budget_share": 0.12,
    "eval_verifier_budget_share": 0.14,
    "use_completion_critic": True,
    "enable_executable_critic": True,
    # How many check -> repair rounds the verified workflow may run inside the turn budget.
    "max_verify_rounds": 2,
    # Minimum seconds required to start a verification or repair round.
    "min_verifier_seconds": 15,
    # Per-call stall watchdog ceiling = clamp(fraction * stage_remaining, floor, cap).
    "per_call_ceiling_enabled": True,
    # V4b: turn loop. "eval" (library default) is V4a/V5; the CLI, TUI, and RPC entry
    # points apply hotfix_harness.conversation.INTERACTIVE_CONFIG ("interactive": the Strategist owns
    # every reply and the per-call ceiling is off).
    "profile": "eval",
    # V4b: starting session mode (auto | agent | plan | ask); ask and plan are read-only on
    # every hop. Interactive entry points start in agent mode (INTERACTIVE_CONFIG).
    "session_mode": "auto",
    # V4b: treat policy "ask" rules as allow (interactive sessions are YOLO; nobody is
    # prompted mid-tool). Off for eval, where "ask" keeps refusing the tool.
    "policy_ask_as_allow": False,
    # V4b: character budget of the conversation brief attached to specialist contracts.
    "conversation_brief_chars": 4000,
    "call_ceiling_fraction": 0.75,
    "call_ceiling_draft_s": 75,
    "call_ceiling_working_s": 150,
    "call_ceiling_floor_s": 15,
    "max_ceiling_recoveries": 2,
    # V8A (see docs/HOTFIX_V8A_MASTER_PLAN.md). Each enable_ key is a kill switch; False restores
    # the V7C behavior of that one mechanism. Mechanisms hold in both profiles unless stated.
    # Guard repairs: one-shot lease widening, adaptive per-call ceiling, draft-gate lock cap,
    # intent-based shell caps, root-scan rewrite, site-packages reads allowed.
    "enable_v8a_guard_repairs": True,
    "v8a_ceiling_adaptive_factor": 2.0,
    "v8a_draft_gate_max_locks": 2,
    # Pure reads stop after this many seconds; tests and builds get at least 120s.
    "v8a_explore_timeout_s": 30,
    # Lane A warm spine (no cold critic) and its bounce reserve.
    "enable_v8a_lane_a_spine": True,
    "v8a_warm_floor_iters": 4,
    "v8a_warm_floor_tokens": 8000,
    # Lane B: advisory Scout lease, path-seeded Scout, call-site sweep.
    "enable_v8a_advisory_lease": True,
    "enable_v8a_path_seed": True,
    # Scout iteration cap when the task names existing files (default Scout cap is scout_preloc_max_iters).
    "v8a_path_seed_max_iters": 4,
    "enable_v8a_callsite_sweep": True,
    "v8a_sweep_wall_s": 10,
    "v8a_sweep_max_symbols": 8,
    "v8a_sweep_max_sites": 40,
    # Artifact floor and the empty-stop re-entry (max_no_draft_reentries) now apply to both profiles.
    "enable_v8a_artifact_floor": True,
    "v8a_artifact_floor_ratio": 0.70,
    # V8D adaptive spine (see the HFX-V8D generation notes). Every mutating turn starts on
    # the warm direct builder. Clean-room Scout, Critic, and Debugger run only when a
    # deterministic friction latch fires, or when the person selects the deep posture.
    # Each enable_ key is a kill switch; False restores the V8B Lane B ceremony.
    "enable_v8d_adaptive_spine": True,
    # auto: warm spine, escalate on friction. fast: never escalate. deep: upfront Scout
    # on a large workspace, and Debugger on the first Tier-1 failure.
    "escalation_posture": "auto",
    # Latch A: consecutive read-only builder turns with no edit, in a workspace larger
    # than scout_preloc_min_files, before one clean-room Scout injects an advisory map.
    "v8d_scout_stall_turns": 5,
    # Latch B: a diff that touches this many files is a wide blast radius.
    "v8d_blast_radius_files": 3,
    # Latch C: warm repair hops allowed before a fresh-context Debugger.
    "v8d_warm_repair_limit": 1,
    # When True, Latch B runs the Completion Critic only if the call-site sweep found
    # unupdated callers. When False, a wide blast radius also escalates to the Critic.
    "v8d_critic_on_sweep_hits_only": True,
    # V8E clocks and latches (see the V8E master plan). Each enable_ key is a kill switch.
    # False restores the V8D behavior of that one mechanism. The v8d_ keys above stay as
    # the fallback those switches restore.
    # C1: a timed-out shell call kills the whole process tree and returns within
    # v8e_shell_teardown_s. Off restores the V8D group-only kill.
    "enable_v8e_shell_reaper": True,
    "v8e_shell_teardown_s": 3,
    # C2: a shell command may use at most v8e_call_budget_share of the stage time left,
    # never less than the intent floor. Off restores the V8A intent caps.
    "enable_v8e_budget_ceiling": True,
    "v8e_call_budget_share": 0.35,
    "v8e_explore_floor_s": 30,
    "v8e_check_floor_s": 60,
    "v8e_other_floor_s": 45,
    # C3: after the post-green notice, two more non-mutating calls close the build.
    # An edit resets the count. Off leaves the notice as advice only.
    "enable_v8e_green_close": True,
    "v8e_green_close_extra_calls": 2,
    "v8e_post_green_check_cap_s": 60,
    # C4: Latch A fires only after 8 read-only turns, 15 percent of the stage, and no
    # file opened twice. Off restores the V8D five-turn rule.
    "enable_v8e_dwell_stall": True,
    "v8e_stall_min_readonly_turns": 8,
    "v8e_stall_min_stage_share": 0.15,
    "v8e_stall_scout_wall_s": 45,
    "v8e_stall_scout_max_iters": 4,
    # C5: the sweep searches definitions whose def line the diff removed or rewrote.
    # Off restores the V8D mention sweep and the hits-only critic rule.
    "enable_v8e_signature_sweep": True,
    "v8e_sweep_mode": "signature",
    # C6: at 40 percent of the stage with nothing written, one notice to write a draft.
    "enable_v8e_draft_nudge": True,
    "v8e_draft_nudge_share": 0.40,
    # C7: builder and debugger output is capped by what the model can finish in
    # 25 percent of the stage time left, once two calls have measured its rate.
    "enable_v8e_output_budget": True,
    "v8e_output_budget_share": 0.25,
    # V8F: translate inspection instead of refusing it, and keep delegation from blocking.
    # F5: map the recorded container working directory onto container_workdir/. Off restores V8E path refusal.
    "enable_v8f_container_alias": True,
    # F1: run a pure inspection shell command through native tools. Off restores RECON_REDIRECT.
    "enable_v8f_recon_translation": True,
    # F2: a definition-shaped grep returns the symbol span and body. Off restores hits-only grep.
    "enable_v8f_definition_search": True,
    "v8f_definition_max_lines": 120,
    # F3: put the workspace listing and named files in the builder objective. Off restores the V8E opener.
    "enable_v8f_workspace_primer": True,
    "v8f_primer_max_chars": 6000,
    "v8f_primer_file_max_chars": 4000,
    # F4: add test and container facts to the environment block. Off restores the V8E fact block.
    "enable_v8f_verification_brief": True,
    # F7: fill the scout map from successful read_slice ledger entries. Off restores verdict-and-prose only.
    "enable_v8f_ledger_handoff": True,
    # F6: run the stall scout on a worker thread. Off restores the blocking V8E scout.
    "enable_v8f_background_scout": True,
    # F10: a critic rejection with no path:line or command is advisory. Off restores the repair round.
    "enable_v8f_critic_evidence": True,
    # Slice D: a builder/debugger may hand off only after a passing executable check that
    # follows its last edit; otherwise it is nudged to write and run one (bounded retries).
    "require_green_closure": True,
    "max_green_closure_nudges": 2,
    # Slice E: V3a/V3c governors superseded by the Stage Clock and call ceilings. Off by
    # default; flip to True to restore V3c behavior for ablations.
    "enable_stabilize_verify": False,
    "enable_hard_wrap_up": False,
    "enable_runaway_cot_guard": False,
    # Benchmark enforcement umbrella (active only when True AND profile == "eval").
    "eval_enforcement": False,
    # NEO-01D land-write, ported onto neo-02. Off restores 01C finish behavior.
    "neo_land_write": True,
    # NEO-01F: on Terminal-Bench, sync container_workdir into the container and
    # run the visible check through ./tb_exec before done. Off restores 01C close.
    "neo_graded_sync": True,
    # NEO-03A convergence clock: budget lines the harness enforces. Off restores NEO-03.
    "neo_clock": True,

    "disallowed_local_backends": [],
    "allowed_local_ports": [],

    # V5 non-mutating pacing & re-entry bounds (Zone 1 tool schemas remain 100% byte-frozen).
    "max_no_draft_reentries": 1,
    # V5 stall retry parameters: bound step output tokens without downgrading math/algo reasoning.
    "ceiling_retry_max_tokens": 10240,
    "ceiling_retry_reasoning_effort": "low",
    "preserve_math_reasoning": True,
    # V5 unified 0.96 token finish ceiling across the shared trial_token_ledger.
    "token_finish_ratio": 0.96,
    # Verifier temp files (TMPDIR/GOTMPDIR) go to one per-workspace directory bounded by this quota.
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


def is_writable_workspace(cwd=None):
    """Return True when ``cwd`` is a directory Hotfix can create state inside.

    Hotfix keeps a small amount of project-scoped state (traces, plans, a work graph)
    in ``<cwd>/.hotfix``. That is fine in a checkout and impossible at ``/``, in
    ``/System``, or in any other read-only or missing directory. A person may start
    the terminal anywhere on the machine, so this check decides whether the real
    workspace gets its own state or the session falls back to a scratch directory.

    The check walks up to the nearest existing ancestor, because a path can be
    writable even when the final directory does not exist yet.
    """
    target = os.path.abspath(str(cwd or os.getcwd()))
    probe = target
    while probe and probe != os.path.dirname(probe):
        if os.path.isdir(probe):
            return os.access(probe, os.W_OK)
        probe = os.path.dirname(probe)
    return os.access(probe or os.sep, os.W_OK)


def unavailable_workspace_dir(cwd=None):
    """Return a deterministic scratch directory for a workspace that cannot hold state.

    The name is derived from the path so two read-only locations do not share one
    scratch folder: the filesystem root becomes ``_root``, and anything else becomes
    ``_scratch_<short hash>`` with the last path component kept for legibility. This
    is what makes ``hotfix`` work from ``/`` and from a read-only mount instead of
    failing on the first directory creation.
    """
    import hashlib

    base = os.path.abspath(str(cwd or os.getcwd()))
    if base == os.sep:
        name = "_root"
    else:
        leaf = os.path.basename(base.rstrip(os.sep)) or "workspace"
        leaf = "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in leaf)[:32]
        digest = hashlib.sha256(base.encode("utf-8", errors="replace")).hexdigest()[:8]
        name = "_scratch_%s_%s" % (leaf, digest)
    return os.path.join(hotfix_home(), "workspaces", name)


def project_hotfix_dir(cwd=None):
    """Return the project-scoped durable state directory for ``cwd``.

    For an ordinary writable workspace that is ``<cwd>/.hotfix``. Two cases move it
    under ``<HOTFIX_HOME>/workspaces/`` instead, because the session has to work and
    the alternative is a crash or a corrupt read:

    - The home directory itself, because ``<home>/.hotfix`` is the Hotfix home: the
      same path would make user configuration read back as untrusted project
      configuration, and a work graph would land at a home root the Version Forge
      treats as protected.
    - Any directory that cannot hold state, such as ``/`` or a read-only mount. A
      person may start the terminal anywhere, so the state has to move rather than
      the session fail.

    The directory is not created here; the callers that write into it already create
    their own folders.
    """
    base = os.path.abspath(cwd or os.getcwd())
    if is_unscoped_home_cwd(base):
        return os.path.join(hotfix_home(), "workspaces", "_home_scratch")
    if not is_writable_workspace(base):
        return unavailable_workspace_dir(base)
    return os.path.join(base, ".hotfix")


def is_unscoped_home_cwd(cwd=None):
    """Return True when ``cwd`` is the user's home directory itself.

    A launch from the home folder is a person looking around rather than naming a project.
    Callers use this to keep such a session quiet and safe: no project-trust prompt, no
    project extension scan, no dot-entry tree listing, and a welcome card that says how to
    name a folder rather than printing the home path back as if it were a repository.
    """
    target = os.path.abspath(str(cwd or os.getcwd()))
    home = os.path.abspath(os.path.expanduser("~"))
    return os.path.realpath(target) == os.path.realpath(home)


project_tfc_dir = project_hotfix_dir


def project_legacy_tfc_dir(cwd=None):
    """Return legacy ``<cwd>/.tfc`` when the workspace can hold it, else the current state dir.

    The legacy mirror exists for backward-compatible overrides. In a workspace that
    cannot hold state (``/``, a read-only mount) there is nowhere to put it, so this
    returns the same scratch directory ``project_hotfix_dir`` chose rather than a path
    that would fail to create.
    """
    base = os.path.abspath(cwd or os.getcwd())
    if not is_writable_workspace(base) or is_unscoped_home_cwd(base):
        return project_hotfix_dir(base)
    return os.path.join(base, ".tfc")


def is_project_meta_path(rel):
    """Return True when ``rel`` is Hotfix/TFC durable state (not user source)."""
    clean = normalize_rel_path(rel)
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
    """Return the canonical id a harness name refers to.

    Generations come back as absolute generation ids (``hfx-v7a``), so the
    answer is the same whichever generation is asking. The words that mean
    "the default" (``""``, ``latest``, ``default``, ``hotfix``, ``hfx``), which
    earlier releases wrote into ``settings.json``, all come back as the default
    generation. Locally forged builds keep their folder id and legacy builds
    get the ``tfc-`` prefix.

    Example::

        >>> normalize_harness_id("HFX-V7B")
        'hfx-v7b'
        >>> normalize_harness_id("latest")
        'hfx-v7a'
        >>> normalize_harness_id("hotfix-0.6.1-exp")
        'hotfix-0.6.1-exp'
        >>> normalize_harness_id("V4c")
        'tfc-v4c'
    """
    from hotfix_harness.generations import normalize_generation_id

    text = str(name or "").strip().lower()
    generation_id = normalize_generation_id(text)
    if generation_id:
        return generation_id
    if text.startswith("hotfix-"):
        return text
    for prefix in ("tf-coder-", "tfc-"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return "tfc-" + text


def list_tfc_harnesses(projects_dir=None, active_root=None, home_dir=None):
    """List every harness a session can switch to: generations, forged experiments, and legacy builds."""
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

    # Generations first (the default leads), then locally forged experiments
    # that are not a generation's folder, then legacy builds. A generation's
    # folder is reached through its generation row, so it is not listed twice.
    from hotfix_harness.ext.version_forge import list_forged_versions
    from hotfix_harness.generations import generation_folder_id, list_generations

    merged = list_generations(home_dir=home_dir)
    taken = {generation_folder_id(row["id"]) for row in merged}
    for forged in list_forged_versions(home_dir=home_dir, active_root=active_root):
        if forged["id"] not in taken:
            merged.append(forged)
    return merged + discovered


def is_local_host(hostname):
    """Return True when ``hostname`` resolves to the local machine."""
    if not hostname:
        return False
    lowered = hostname.lower()
    if lowered in LOCAL_HOSTS:
        return True
    return lowered.endswith(".local")


# Catalog provider ids that always mean a server on this machine or the local network.
KNOWN_LOCAL_PROVIDERS = ("ai-server-01", "vllm", "sglang", "llamacpp", "ollama")


def is_local_provider(provider_id, base_url=""):
    """Return True when ``provider_id`` or ``base_url`` targets a local or LAN OpenAI-compatible server.

    Lives here (beside ``is_local_host``) so both the catalog listing in ``llm_factory`` and
    the connection helpers in ``onboarding`` share one definition of "local".

    Example::

        >>> is_local_provider("vllm"), is_local_provider("custom", "http://127.0.0.1:8741/v1")
        (True, True)
        >>> is_local_provider("openrouter", "https://openrouter.ai/api/v1")
        False
    """
    prov = str(provider_id or "").strip().lower()
    if prov in KNOWN_LOCAL_PROVIDERS:
        return True
    if not base_url:
        return False
    parsed = urlparse(str(base_url))
    if is_local_host(parsed.hostname):
        return True
    host = str(parsed.hostname or "").lower()
    if host.endswith(".ts.net") or host.startswith("192.168.") or host.startswith("10."):
        return True
    return False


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


def token_budget_exhausted(config, stage_token_limit=None):
    """Return True when an enforced trial has reached its stage token limit or ``token_finish_ratio`` ceiling."""
    if not eval_enforced(config):
        return False
    ledger = (config or {}).get("trial_token_ledger")
    if not isinstance(ledger, dict):
        return False
    used = trial_tokens_used(config)
    if stage_token_limit is not None and float(stage_token_limit) > 0:
        if used >= float(stage_token_limit):
            return True
    budget = (config or {}).get("trial_token_budget")
    if not budget or float(budget) <= 0:
        return False
    limit = float(budget) * float(config.get("token_finish_ratio", 0.96))
    return used >= limit


# The choice a person picks on an ``ask_user`` card to allow new files directly in
# their home folder. The prompt offers it, the engine records the consent, and the
# write guard reads that consent, so all three share this one spelling.
HOME_FOLDER_CHOICE = "Here in my home folder"


def is_unscoped_workspace(cwd=None):
    """Return True when ``cwd`` is not a place the person chose for new files.

    That is the home folder, the filesystem root, or a directory Hotfix cannot write
    into. A session there is looking around, so it should not drop loose files.

    Example:
        >>> is_unscoped_workspace("/")
        True
    """
    target = os.path.abspath(str(cwd or os.getcwd()))
    if is_unscoped_home_cwd(target) or os.path.realpath(target) == os.sep:
        return True
    return not is_writable_workspace(target)


project_tfc_dir = project_hotfix_dir
