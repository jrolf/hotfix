"""V7E Lean Warm Spine: one warm builder owns the whole trial.

V7A runs a staged pipeline (scout, builder, critic, debugger) around every task. The
spine keeps the machinery but turns the ceremony off for the length of one build:

1. ``spine_overlay`` returns a copy of the config with the staged helpers disabled.
2. ``run_spine_build`` swaps that copy onto the gateway, runs one builder with a
   retained warm handle, then reuses ``run_verify_repair_rounds`` with no verifier
   role and no repair role. That call already means "Tier-1 check, one warm repair,
   rollback guard, no critic, no debugger".
3. The harness owns three floors the builder cannot talk its way past: an artifact
   floor notice (see ``MMUAgent``), a shell timeout clamp (see ``bash_scoped``), and
   one empty-diff re-entry before the build is given up as "no artifact".

The kill switch is ``harness_route``: ``"staged"`` restores V7A exactly, because every
spine hook starts with ``spine_enabled(config)``.

This module imports only the standard library at module level. ``roles.strategist``
imports it, so the strategist helpers it needs are imported inside the functions that
use them (a top-level import would be a cycle).
"""

import time

from hotfix_harness.config import DEFAULT_CONFIG

# The reminder the builder reads once it has spent most of its stage without writing a file.
# The artifact floor itself lives in ``MMUAgent._native_messages``; the text sits here so the
# overlay, the agent, and the tests all quote the same sentence.
SPINE_ARTIFACT_FLOOR_NOTICE = (
    "SPINE_ARTIFACT_FLOOR: about 70 percent of the time is gone and no file has changed. "
    "Write your best solution into the workspace now and refine it after."
)

# Tier labels a finished spine build can end on besides the ones ``run_verify_repair_rounds`` returns.
SPINE_NO_ARTIFACT_TIER = "spine_no_artifact"

# The V7E signature: event types a healthy spine trial must show in its headless JSONL
# stream. The route event opens the turn, the close event ends each build. A smoke check
# requires both and also requires that ``SPINE_FALLBACK_EVENT`` is absent, because a trial
# that silently ran the staged V7A pipeline cannot be scored as a V7E trial.
SPINE_ROUTE_EVENT = "hotfix_spine_route"
SPINE_CLOSE_EVENT = "hotfix_spine_close"
SPINE_FALLBACK_EVENT = "hotfix_spine_fallback"
SPINE_SIGNATURE_EVENTS = (SPINE_ROUTE_EVENT, SPINE_CLOSE_EVENT)

# Why a spine-requested turn ran the staged pipeline. These strings are the ``reason``
# field of ``hotfix_spine_fallback``.
SPINE_FALLBACK_UNKNOWN_ROUTE = "unknown_route"
SPINE_FALLBACK_NO_BUILDER = "no_builder_role"
SPINE_FALLBACK_INTERACTIVE_OFF = "interactive_builds_off"


def spine_enabled(config):
    """Return True when this config routes trials through the spine.

    ``harness_route`` defaults to ``"spine"`` in V7E. Any other value (``"staged"`` is the
    documented one) restores V7A behavior.

    Example::

        >>> spine_enabled({})
        True
        >>> spine_enabled({"harness_route": "staged"})
        False
    """
    route = (config or {}).get("harness_route") or "spine"
    return str(route) == "spine"


def spine_skip_reason(config, has_builder=True, interactive=False):
    """Return why a turn will not take the spine, or None when it will.

    This is the one place that decides the route, so the routing code and the telemetry
    cannot disagree. The return value has three kinds:

    - ``None``: the spine runs.
    - ``"staged"``: the kill switch is set on purpose. Not a fallback, so callers emit nothing.
    - any ``SPINE_FALLBACK_*`` string: the spine was wanted (the default route, or a
      misspelled route) and the staged V7A pipeline runs instead. Callers emit exactly one
      ``hotfix_spine_fallback`` with this string as the reason.

    A route string other than ``"spine"`` or ``"staged"`` is treated as a fallback, not as
    a kill switch, because a typo in ``harness_route`` must not silently produce V7A trials.

    Args:
        config: the session config dict.
        has_builder: True when the agent registry has a ``builder`` role.
        interactive: True for the delegate_task path, which also honors ``spine_interactive_builds``.

    Example::

        >>> spine_skip_reason({})
        >>> spine_skip_reason({"harness_route": "staged"})
        'staged'
        >>> spine_skip_reason({}, has_builder=False)
        'no_builder_role'
    """
    cfg = config or {}
    route = str(cfg.get("harness_route") or "spine")
    if route == "staged":
        return "staged"
    if route != "spine":
        return SPINE_FALLBACK_UNKNOWN_ROUTE
    if not has_builder:
        return SPINE_FALLBACK_NO_BUILDER
    if interactive and not cfg.get("spine_interactive_builds", True):
        return SPINE_FALLBACK_INTERACTIVE_OFF
    return None


def emit_spine_route(gateway, entry, profile=""):
    """Emit ``hotfix_spine_route``, the positive signature of a spine-routed turn.

    Fired once at the start of the turn (the caller owns the once-per-turn guard), before
    any model call, so a trial that ends early still shows which route it took. ``entry``
    says which door the turn came through: ``"eval_turn"`` or ``"delegate_task"``.
    """
    gateway._emit({
        "type": SPINE_ROUTE_EVENT,
        "route": "spine",
        "lane": "spine",
        "entry": entry,
        "profile": profile,
    })


def emit_spine_fallback(gateway, reason, entry, profile=""):
    """Emit ``hotfix_spine_fallback`` when a spine-requested turn runs the staged pipeline.

    The caller owns the once-per-turn guard. ``reason`` is one of the ``SPINE_FALLBACK_*``
    strings returned by ``spine_skip_reason``.
    """
    gateway._emit({
        "type": SPINE_FALLBACK_EVENT,
        "route": "staged",
        "reason": reason,
        "entry": entry,
        "profile": profile,
    })


def spine_overlay(config):
    """Return a spine copy of ``config`` with V7A's ceremony switched off.

    The copy is shallow on purpose (the same ``dict(config)`` pattern the acceptance
    author uses), so shared mutable objects such as the trial token ledger stay shared
    with the session. The one nested dict the overlay changes, ``role_max_output_tokens``,
    and the list ``hop_max_iterations`` are copied first, so the input is never mutated.

    ``hop_max_iterations[1]`` is the builder's tool-loop cap in ``execute_specialist_loop``
    (the per-call ``max_iterations_override`` can only lower it), so the spine iteration cap
    has to be written there to take effect.

    Example::

        >>> cfg = {"role_max_output_tokens": {"builder": 10240}, "max_verify_rounds": 2}
        >>> out = spine_overlay(cfg)
        >>> out["role_max_output_tokens"]["builder"], out["max_verify_rounds"], out["_spine_active"]
        (8192, 1, True)
        >>> cfg["role_max_output_tokens"]["builder"]
        10240
    """
    cfg = config or {}
    builder_tokens = int(cfg.get("spine_builder_max_output_tokens", DEFAULT_CONFIG["spine_builder_max_output_tokens"]))
    max_iters = int(cfg.get("spine_max_iterations", DEFAULT_CONFIG["spine_max_iterations"]))

    overlay = dict(cfg)

    # Ceremony off: no draft gate, no recon governor, no scout, no multi-contract lanes.
    overlay["enable_executor_draft_gate"] = False
    overlay["bash_recon_max_consecutive"] = 0
    overlay["enable_scout_prelocalization"] = False
    overlay["enable_lane_c_multi_contract"] = False

    # Verification is the Tier-1 check plus one warm repair. No critic, one round.
    overlay["use_completion_critic"] = False
    overlay["max_verify_rounds"] = 1
    overlay["builder_max_scout_delegations"] = 0
    overlay["builder_max_debugger_delegations"] = 0

    # The builder's output ceiling and the ceiling-retry cap move together.
    role_tokens = dict(cfg.get("role_max_output_tokens") or {})
    role_tokens["builder"] = builder_tokens
    overlay["role_max_output_tokens"] = role_tokens
    overlay["ceiling_retry_max_tokens"] = builder_tokens

    # The builder is a hop-1 specialist, so its loop cap is the second entry.
    hop_caps = list(cfg.get("hop_max_iterations") or DEFAULT_CONFIG["hop_max_iterations"])
    while len(hop_caps) < 2:
        hop_caps.append(max_iters)
    hop_caps[1] = max_iters
    overlay["hop_max_iterations"] = hop_caps

    # MMUAgent and bash_scoped read this flag to apply the artifact floor and the shell clamp.
    overlay["_spine_active"] = True
    return overlay


def spine_objective(user_task):
    """Return the spine builder's objective: the verbatim task, then a short working note.

    The note is under 120 words. It is guidance for one agent that owns the task, not a
    pipeline description, so it names no other role.
    """
    task_text = str(user_task or "").strip()
    how_to_work = (
        "One agent owns this task from start to finish. "
        "Read only what you need to start. "
        "Make your first edit early and refine it after. "
        "When a file will be large, write a short skeleton first and fill it in with edits. "
        "After your edits, run a real check: a test, a doctest, or an example from the task. "
        "Finish with a short summary of what you changed and what you checked."
    )
    return "## Task (verbatim)\n%s\n\n## How to work\n%s" % (task_text, how_to_work)


def _runtime_builder_for(original_builder, overlay):
    """Return the llm builder a spine run should use.

    ``make_runtime_llm_builder`` closes over the config it was created with, so the
    overlay's smaller builder output ceiling would never reach the model call. A builder
    made by that factory carries ``rebuild_for_config``, which makes the same kind of
    builder for the overlay. Any other builder (a test fake, a custom client) is kept.
    """
    rebuild = getattr(original_builder, "rebuild_for_config", None)
    if callable(rebuild):
        return rebuild(overlay)
    return original_builder


def _spine_close_event(gateway, task_id, tier, passed, mutated_paths, runs, started):
    """Emit ``hotfix_spine_close`` so telemetry shows how each spine build ended."""
    gateway._emit({
        "type": SPINE_CLOSE_EVENT,
        "task_id": task_id,
        "tier": tier,
        "passed": bool(passed),
        "mutated_files": len(mutated_paths or []),
        "runs": len(runs),
        "elapsed_s": round(time.monotonic() - started, 2),
    })


def run_spine_build(gateway, raw_contract, user_task="", turn_start_monotonic=None):
    """Run one spine build and return what the caller needs to reply and report.

    Control flow, in plain terms: swap the spine overlay onto the gateway; run one
    builder with a warm handle; if nothing changed, continue that warm builder once;
    if something changed, run ``run_verify_repair_rounds`` with no verifier and no
    repair role, which is the Tier-1 check plus one warm repair under the rollback guard;
    restore the original config on every exit path.

    Args:
        gateway: the ``AdmissionGateway`` (or a test double with the same methods).
        raw_contract: a builder contract dict. The role is forced to ``builder`` and
            the lease to the whole workspace, because the spine builder owns the task.
        user_task: the verbatim task text. Attached to the contract and used by Tier-1.
        turn_start_monotonic: when the turn started, for the stage clock.

    Returns:
        dict with ``runs`` (every run record), ``passed`` (True when the final check
        passed), ``tier`` (the ladder value), ``latest_prose`` (the builder's last
        words), ``mutated_paths``, and ``quarantined_text`` (the run verdicts, joined,
        for the Strategist to read).
    """
    original_config = gateway.config
    original_builder = getattr(gateway, "llm_builder", None)
    overlay = spine_overlay(original_config)

    gateway.config = overlay
    if original_builder is not None:
        gateway.llm_builder = _runtime_builder_for(original_builder, overlay)
    try:
        return _run_spine_build_swapped(gateway, overlay, raw_contract, user_task, turn_start_monotonic)
    finally:
        # Restore on every exit path so a spine run never leaks its overlay into the next turn.
        gateway.config = original_config
        if original_builder is not None:
            gateway.llm_builder = original_builder


def _run_spine_build_swapped(gateway, overlay, raw_contract, user_task, turn_start_monotonic):
    """Do the work of ``run_spine_build`` while the overlay is already on the gateway."""
    from hotfix_harness.graph.undo import snapshot_tree
    from hotfix_harness.roles.contracts import validate_task_contract
    from hotfix_harness.roles.eval_guidance import with_contract_checkpoint
    from hotfix_harness.roles.stage_clock import remaining_after, stage_deadline, stage_token_cap
    from hotfix_harness.roles.strategist import (
        _collect_mutated_paths,
        plan_turn_stages,
        run_verify_repair_rounds,
        with_verbatim_task,
    )

    started = time.monotonic()

    # The spine builder owns the whole task: force the role and widen the lease.
    contract = dict(raw_contract)
    contract["role"] = "builder"
    contract["allowed_paths"] = ["**"]
    build_contract = validate_task_contract(
        with_contract_checkpoint(with_verbatim_task(contract, user_task), overlay)
    )
    task_id = build_contract["task_id"]

    base_tree = snapshot_tree(gateway.cwd)
    registry = getattr(gateway, "agent_registry", None)
    plan = plan_turn_stages(
        overlay,
        agent_registry=registry,
        verifier_role="verifier",
        start_monotonic=turn_start_monotonic,
    )

    build_out = gateway.run_ephemeral_specialist(
        build_contract,
        parent_hop=0,
        parent_role="strategist",
        parent_task_id=task_id,
        retain_warm_handle=True,
        deadline_monotonic=stage_deadline(plan, "build"),
        token_limit=stage_token_cap(plan, "build"),
        stage="build",
        max_iterations_override=int(overlay["spine_max_iterations"]),
    )
    warm_handle = build_out.pop("_warm_handle", None)
    runs = [build_out]
    latest_prose = build_out.get("prose_reply") or ""
    mutated = _collect_mutated_paths(gateway.cwd, build_out.get("mutated_paths") or [], base_tree)

    # Empty-diff re-entry: a builder that stopped without writing anything gets one nudge.
    # Time is measured against the whole turn, not the build stage, because with no
    # artifact there is nothing for the verify reserve to verify.
    min_s = float(overlay.get("min_verifier_seconds", 15))
    time_left = remaining_after(plan)
    has_time = time_left is None or time_left >= min_s
    if not mutated and warm_handle is not None and has_time:
        reentry_out = gateway.continue_warm_specialist(
            warm_handle,
            "No file has changed in the workspace. Write the minimal solution into the workspace now, "
            "then run one check that shows it works, then give your final summary.",
            max_extra_iters=int(overlay.get("spine_empty_diff_reentry_iters", 4)),
            deadline_monotonic=plan.get("end"),
            token_limit=stage_token_cap(plan, "verify"),
            stage="repair",
        )
        if reentry_out is not None:
            runs.append(reentry_out)
            latest_prose = reentry_out.get("prose_reply") or latest_prose
            reentry_paths = list(reentry_out.get("mutated_paths") or [])
            mutated = _collect_mutated_paths(gateway.cwd, reentry_paths, base_tree)

    if not mutated:
        _spine_close_event(gateway, task_id, SPINE_NO_ARTIFACT_TIER, False, [], runs, started)
        return {
            "runs": runs,
            "passed": False,
            "tier": SPINE_NO_ARTIFACT_TIER,
            "latest_prose": latest_prose,
            "mutated_paths": [],
            "quarantined_text": _join_quarantined(runs),
        }

    # No verifier role and no repair role: Tier-1, one warm repair under the rollback
    # guard, and no critic or debugger. ``max_verify_rounds`` is 1 in the overlay.
    result = run_verify_repair_rounds(
        gateway,
        build_contract,
        mutated_paths=mutated,
        plan=plan,
        user_task=user_task,
        warm_handle=warm_handle,
        verifier_role=None,
        repair_role=None,
        has_role=getattr(registry, "has", None),
        base_tree=base_tree,
        lane="spine",
    )
    runs.extend(result["runs"])
    tier = result["tier"]

    # A warm repair that leaves Tier-1 green ends on "repaired_tier1", which the loop does
    # not mark as passed; for the spine that is a pass.
    passed = bool(result["passed"]) or tier == "repaired_tier1"
    _spine_close_event(gateway, task_id, tier, passed, result["mutated_paths"], runs, started)
    return {
        "runs": runs,
        "passed": passed,
        "tier": tier,
        "latest_prose": result["latest_prose"] or latest_prose,
        "mutated_paths": result["mutated_paths"],
        "quarantined_text": _join_quarantined(runs),
    }


def _join_quarantined(runs):
    """Join the non-empty quarantined verdict texts of ``runs`` into one reply block."""
    texts = []
    for run in runs:
        text = str((run or {}).get("quarantined_text") or "").strip()
        if text:
            texts.append(text)
    return "\n\n".join(texts)
