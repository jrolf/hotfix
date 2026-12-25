"""Non-mutating build pacing helpers for Hotfix (replacing coercive V4c schema hiding).

Forensic audit of SAGE-50 v2 (1,750 trials) proved that V4c's coercive ``filter_tool_schemas``
(``lock`` and ``forced`` modes) invalidated upstream provider KV caches mid-run (dropping
prompt cache hit rate to 77.0% on qwen4-35b-a3b), cut multi-file localization recall to 0.45,
disabled ``./tb_exec`` on ``terminal_bench``, and caused adversarial dummy-file gaming.

The executor-level ``check_executor_draft_gate`` stays on by default
(``enable_executor_draft_gate`` is ``True``). V7b tried turning it off. Lane B builders
then ignored the soft reminder, never edited a file, and the trial graded an empty diff.
Zone 1 tool schemas stay byte-frozen either way: the gate rejects a tool call inside
``MMUAgent._prepare_tool_execution`` and unlocks the moment the first real edit lands.
The one-shot Zone 4 pacing reminder (``should_emit_pacing_reminder``) still fires earlier,
as a nudge, and does not replace the hard stop:
  - When a builder executes ``pacing_reminder_turns`` consecutive read-only turns with zero
    edits and over ``pacing_reminder_budget_ratio`` of the stage/trial budget is spent, a
    concise one-shot Zone 4 pacing reminder is appended without removing or mutating schemas.
  - If an enforced eval builder stops with zero workspace edits while budget remains,
    ``NO_DRAFT_REENTRY_NOTICE`` re-enters once inside the warm prefix with all tools intact.
"""

from hotfix_harness.config import eval_enforced

PACED_ROLES = ("builder",)

DRAFT_GATE_ALLOWED_TOOLS = frozenset({
    "edit",
    "write",
    "write_contract",
    "ask_user",
    "introspect_self",
    "lookup_trace",
})

PACING_REMINDER_NOTICE = (
    "Pacing Check: you have run extended read-only exploration with zero edits on disk. "
    "Keep all discovery and verification tools available, converge on the target files now, "
    "write your concrete implementation with edit or write, and verify it."
)

BATCHING_REMINDER_NOTICE = (
    "Batching Tip: emit independent read_slice, grep, find, and ast_search calls together in a "
    "single turn (up to 8 run concurrently) to save turns and prompt tokens."
)

NO_DRAFT_REENTRY_NOTICE = (
    "Completion Check: you stopped without modifying any workspace file. If the task requires "
    "a code or file change, apply your concrete implementation now with edit or write and run "
    "a quick verification check."
)

# V8A artifact floor: the one-shot notice a builder reads once most of its stage is gone and
# nothing is on disk. It is conditional on purpose: an interactive question that needs no edit
# must be allowed to end without inventing one.
ARTIFACT_FLOOR_NOTICE = (
    "ARTIFACT_FLOOR: most of the time for this stage is gone and no file has changed. "
    "If the task needs a change, write your best solution into the workspace now and refine it "
    "after. If it needs no change, say so plainly and stop."
)

DRAFT_GATE_LOCKED_TEMPLATE = (
    "Error [DRAFT_GATE_LOCKED]: Pre-draft exploration budget reached (%d read-only steps / %dk tokens) "
    "with zero workspace edits. Write your best concrete implementation now using edit or write; "
    "full read and test tools unlock immediately once your first edit is on disk."
)


def schema_tool_name(schema):
    """Return the tool name of one OpenAI-style tool schema (nested ``function`` or flat)."""
    if not isinstance(schema, dict):
        return ""
    function = schema.get("function")
    if isinstance(function, dict) and function.get("name"):
        return str(function["name"])
    return str(schema.get("name") or "")


def should_emit_pacing_reminder(
    config,
    role_name,
    has_draft,
    consecutive_readonly_steps,
    pressure,
    already_emitted=False,
    already_reminded=False,
):
    """Return True once when an enforced eval builder should receive a Zone 4 pacing reminder.

    Never strips or mutates tool schemas. Fires at most once per run when ``eval_enforced(config)``
    is True, ``role_name`` is a builder, no file has been written yet, at least
    ``pacing_reminder_turns`` (default 14) consecutive read-only turns have elapsed, and budget
    ``pressure`` exceeds ``pacing_reminder_budget_ratio`` (default 0.45).
    """
    if already_emitted or already_reminded or has_draft or role_name not in PACED_ROLES:
        return False
    cfg = config or {}
    if not eval_enforced(cfg):
        return False
    min_turns = int(cfg.get("pacing_reminder_turns", 14))
    min_pressure = float(cfg.get("pacing_reminder_budget_ratio", 0.45))
    return int(consecutive_readonly_steps or 0) >= min_turns and float(pressure or 0.0) >= min_pressure


def check_executor_draft_gate(
    config,
    role_name,
    has_draft,
    consecutive_readonly_steps,
    own_tokens,
    stage_token_limit,
    tool_name,
    is_mutating_shell=False,
    has_evidence_pointers=False,
    prior_locks=0,
    runtime_ctx=None,
):
    """Return a ``DRAFT_GATE_LOCKED`` error string when pre-draft read exploration exceeds cap, else ``''``.

    Crucially, Zone 1 tool schemas remain 100% byte-frozen so upstream KV caches are never
    invalidated. Interception occurs strictly inside ``MMUAgent._prepare_tool_execution`` and
    automatically unlocks all read and verification tools the instant ``has_draft`` becomes True.
    When ``has_evidence_pointers`` is True (Lane B builder preceded by a completed Scout map),
    tighter pre-draft limits apply (`hard_draft_lane_b_max_turns`, default 8, and
    `hard_draft_lane_b_token_ratio`, default 0.18).

    V8A: ``prior_locks`` is how many times this specialist was already locked. Once it reaches
    ``v8a_draft_gate_max_locks`` (default 2) the gate stops locking, because a third lock on a
    specialist that has ignored two is a stall, not a nudge (a V7 SAGE-50 trial lost 14 turns this way).
    Set ``enable_v8a_guard_repairs`` to False for the V7C unlimited behavior.
    """
    if has_draft or role_name not in PACED_ROLES:
        return ""
    cfg = config or {}
    if not eval_enforced(cfg):
        return ""
    if str(cfg.get("session_mode") or "auto") in ("plan", "ask"):
        return ""
    if not bool(cfg.get("enable_executor_draft_gate", True)):
        return ""
    if bool(cfg.get("enable_v8a_guard_repairs", True)):
        if int(prior_locks or 0) >= int(cfg.get("v8a_draft_gate_max_locks", 2)):
            # V8C records that the gate has stopped locking, so a later reader can see the stall.
            if isinstance(runtime_ctx, dict):
                runtime_ctx["draft_gate_exhausted"] = True
            return ""

    t_name = str(tool_name or "").strip()
    if t_name in DRAFT_GATE_ALLOWED_TOOLS:
        return ""
    if t_name == "bash_scoped" and is_mutating_shell:
        return ""

    steps = int(consecutive_readonly_steps or 0)
    tokens = int(own_tokens or 0)
    if has_evidence_pointers:
        max_steps = int(cfg.get("hard_draft_lane_b_max_turns", 8))
        abs_tok_cap = int(cfg.get("hard_draft_lane_b_max_tokens", 160000))
        ratio_cap = float(cfg.get("hard_draft_lane_b_token_ratio", 0.18))
    else:
        max_steps = int(cfg.get("hard_draft_max_turns", 14))
        abs_tok_cap = int(cfg.get("hard_draft_max_tokens", 240000))
        ratio_cap = float(cfg.get("hard_draft_token_ratio", 0.28))

    eff_tok_cap = abs_tok_cap
    if stage_token_limit is not None and int(stage_token_limit) > 0:
        eff_tok_cap = min(abs_tok_cap, max(40000, int(ratio_cap * float(stage_token_limit))))

    if steps < max_steps and tokens < eff_tok_cap:
        return ""

    return DRAFT_GATE_LOCKED_TEMPLATE % (steps, max(1, tokens // 1000))


def v8a_floors_enabled(config):
    """Return True when V8A floors apply: kill switch on and the session can write.

    Unlike the V7C draft gate, the floors are not eval-only. They hold in the interactive
    profile too, because a builder that burns its stage without touching a file fails a
    real user just as it fails a benchmark. Plan and ask sessions are read-only, so a
    missing edit there is correct and never triggers a floor.
    """
    cfg = config or {}
    if not bool(cfg.get("enable_v8a_artifact_floor", True)):
        return False
    return str(cfg.get("session_mode") or "auto") not in ("plan", "ask")


def artifact_floor_due(config, role_name, has_draft, elapsed_fraction, already_emitted=False):
    """Return True once when a builder passed ``v8a_artifact_floor_ratio`` of its stage with no file written.

    ``elapsed_fraction`` is the share of the stage already used, or ``None`` when the stage has
    no deadline (no floor can be computed, so none fires). Examples: with the default ratio
    0.70, ``artifact_floor_due({}, "builder", False, 0.72)`` is True; the same call with
    ``has_draft=True``, ``already_emitted=True``, a debugger role, or fraction 0.5 is False.
    """
    if already_emitted or has_draft or role_name not in PACED_ROLES or elapsed_fraction is None:
        return False
    if not v8a_floors_enabled(config):
        return False
    ratio = float((config or {}).get("v8a_artifact_floor_ratio", 0.70))
    return ratio > 0.0 and float(elapsed_fraction) >= ratio
