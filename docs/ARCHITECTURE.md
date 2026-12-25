# Hotfix V4a Design

This document records what V4a changes relative to `tf-coder-v3c` (commit `6d408c2`), why each change exists, and how to switch each one off for an ablation. For the next-generation V5 synthesis built on top of V4a-V4c, see [`HOTFIX_V5_MASTER_PLAN.md`](HOTFIX_V5_MASTER_PLAN.md).

## Problem in One Paragraph

On SAGE-50 with `qwen/qwen3.8-27b`, tfc-v3c lost mostly to three mechanisms, not to model weakness. First, single model calls ran unbounded (some over 200s of reasoning), so trials ended with no artifact on disk. Second, the builder over-crafted: it added validation, raises, and options the task never asked for, and the task's own tests failed on that extra behavior. Third, verification did not close: the agent often handed off without a passing check after its last edit, and a verifier verdict could not drive a targeted repair. V4a attacks those three mechanisms directly and keeps everything else.

## Fixed Decisions

- Topology stays: strategist, gateway, and clean-room specialists (builder, verifier, debugger).
- The verifier reserves 20% of the cooperative budget (`0.2 x 570s = 114s` under HARNESS). The reservation is a floor, not a cap: the builder can never eat into it, and builder time left unused rolls forward. Each verifier pass is still a fixed 114s slot; the rolled-forward time funds warm repair, the debugger, and a second 114s verifier pass. In the first live smoke (`sage_poly_003`) the builder finished in 32s, the verifier used 14s of its 114s, and about 400s stayed available for repair.
- Every evaluation uses the 600s wall. HARNESS gives tfc `trial_wall_budget_seconds = 570` (wall minus 30s) and a hard trial deadline of wall minus 10s.
- The old v3 governors (STABILIZE_VERIFY, HARD_WRAP_UP, the Runaway-CoT guard) stay in the code but are off by default, so V4a's mechanisms are measured without them.

## Mechanisms

### Slice A: Stage Clock

`hotfix_harness/roles/stage_clock.py` turns the turn budget into named stages with hard deadlines. Reserved shares (from `verifier_budget_share` or an agent's `budget_share` frontmatter) come off first; flexible stages split the rest. A stage's deadline is the earlier of its own allotment and the turn end minus every later stage's reservation, which is what makes the reservation a floor rather than a cap.

```python
# STAGE CLOCK DEADLINE
Define "stage_deadline", given plan, name, now:
    Where plan is the stage plan built at the start of the turn.
    If the plan has no end time:
        Return no deadline, because the turn is unbounded.
    Find the named stage and add its seconds to the current time.
    Add up the seconds reserved by every stage that comes after it.
    Subtract that reservation from the turn end.
    Return whichever of the two times is earlier.
```

The strategist plans `build` (80%) and `verify` (20%) at the start of each turn, runs the builder with the build deadline, and runs the verifier with the verify deadline. The gateway emits `tfc_stage_start` and `tfc_stage_end` for every specialist (`seconds_used`, `overrun_s`, `status`, `mutated_paths`). Builder and debugger contracts now start with `## Task (verbatim)` followed by the strategist's plan, so the specialist sees the user's exact wording instead of a paraphrase. The v3c rule that skipped verification when under 90s remained is gone; the reservation replaces it.

### Slice B: Per-Call Ceiling

Every model call made under a stage gets a ceiling, enforced in `ResilientTimeoutLLM` (`hotfix_harness/llm_factory.py`).

```python
# PER-CALL CEILING POLICY
Define "per_call_ceiling", given remaining_s, has_draft, policy:
    Where remaining_s is the time left in the current stage, if known.
    Where has_draft is whether the agent has already written a file.
    Pick the working cap if a draft exists, and the draft cap otherwise.
    If the stage time left is unknown:
        Return the larger of the floor and the cap.
    Take one third of the stage time left.
    Return the larger of the floor and the smaller of that third and the cap.
```

When a call exceeds its ceiling the wrapper abandons it without retry and raises `CallCeilingExceeded`. The agent records a `tfc_call_abort` event and re-enters with a "Time Check:" notice telling it to write its current best version to disk now (or, for read-only roles, to state its conclusion now). It does this at most `max_ceiling_recoveries` times, and only while the stage still has time. No call ever starts after the stage deadline; that path raises `StageDeadlineReached`.

#### Escalation After Consecutive Aborts (Dev-Slice Finding)

The first dev-slice run exposed a flaw in a flat cap. On `sage_scicode_001` the builder's first draft needed more than 45s of reasoning, so all four attempts (the first call plus three recoveries) were aborted at exactly 45s. The builder handed off nothing while 268s of build time remained. The cap now grows one step per consecutive ceiling abort (45s, 90s, 135s before a draft; 90s, 180s after), still bounded by a third of the stage time left, and resets to the base cap after any completed call. The first attempt stays short; a genuinely hard first draft gets room to finish. Ceiling aborts hit 10 of the 31 local dev trials (builders, verifiers, and debuggers), so those 10 trials were rerun with escalation before computing the Phase 3 gates.

#### Stream-Cancel Spike (2026-12-03)

Before building the ceiling, a spike tested whether cancelling a streaming request actually stops generation upstream. Through TelemetryProxy on the pinned `qwen/qwen3.8-27b` provider, a cancelled stream kept generating for about 80s and roughly 6,000 completion tokens, the provider reported it as not cancelled, and it was billed in full. Cancellation therefore buys nothing on cost.

Decision: keep the non-streaming request and abandon it from a thread timeout. The agent gets its time back immediately; the orphaned request finishes upstream and is billed. We accept that cost as a known trade-off, because the alternative (letting the agent wait) is what produced the no-artifact trials.

The spike also exposed a HARNESS telemetry hole: when a client disconnects mid-stream, the proxy records zero turns for that request, because usage only arrives in the final chunk. Any harness that disconnects streams is undercounted. V4a never streams, so its numbers are accurate, but the hole is recorded here for the HARNESS owners and is not fixed in this work.

### Slice C: Contract-Literal Doctrine

The live builder prompt is `hotfix_harness/prompt/roles/builder.md` plus the seed skill `hotfix_harness/prompt/skills_builtin/builder/SKILL.md`. V4a rewrote the role prompt around a Contract-Literal Doctrine: implement exactly the names, signatures, formats, and messages the task states; use the plainest idiom; craft applies to structure and clarity, never behavior; and the workspace is the only source of truth (read before you change, never claim what you did not observe).

Dead-prompt finding: the v3c "Pre-Exit Craft Audit" lived in `hotfix_harness/prompt/agents_builtin/builder.md`. Built-in agent bodies only apply to custom agents or to built-in roles with no roles file, so that audit never reached the model. "Removing the Craft Audit" therefore changed no live text; the live over-crafting pressure came from the v3c role prompt's "generous docstrings and comments" rule, which the doctrine replaces. The built-in body is now a one-line pointer to the live files, and `hotfix_harness/prompt/agents_builtin/README.md` documents the rule.

### Slice D: Green Closure and the Verifier Verdict

A builder or debugger that edited files may not hand off until a passing executable check (exit code 0) follows its last edit. If it tries, the agent re-enters with a "Handoff Check:" notice, at most `max_green_closure_nudges` times.

Inherited bug fixed on the way: long shell outputs are wrapped as `<offloaded_observation>` with line numbers, so the v3c check `startswith("[exit_code=")` read long failing runs as passing. `_tool_exit_code` now finds the exit code anywhere in the first 600 characters.

The verifier now ends with `{"passed": true|false, "reason": "...", "next_action": "..."}`. A failed verdict drives repair directly: the warm builder gets "Verification failed: <reason>. Next action: <next_action>", and the debugger runs if warm repair is unavailable or Tier-1 checks still fail. A verifier that produces no verdict is treated as inconclusive, never as passed.

```python
# VERIFY AND REPAIR ROUNDS
Define "run_verify_repair_rounds", given gateway, build_contract, mutated_paths, plan:
    For each round up to the configured maximum:
        Run the fast Tier-1 checks on the changed files.
        If Tier-1 fails:
            Treat that failure as the verdict.
        Otherwise, if less than the minimum verifier time remains:
            Stop with a time-guarded result, because a rushed verifier is worse than none.
        Otherwise:
            Run the verifier until the verify deadline and read its verdict.
            If the verdict is inconclusive:
                Stop with an inconclusive result.
            If the verdict passed:
                Stop with a passed result.
        If this was the last round:
            Recheck Tier-1 and stop with a repaired-or-unverified result.
        Hand the reason and next action to the warm builder for repair.
        If warm repair was unavailable or Tier-1 still fails:
            Hand the verbatim task, the failure, and the next action to the debugger.
    Stop with a failed result naming the last tier that failed.
```

### Slice E: Old Governors Off

`enable_stabilize_verify`, `enable_hard_wrap_up`, and `enable_runaway_cot_guard` default to `False`. The COMMIT_DRAFT cue stays on. The inherited tests that exercise those governors turn the flags on explicitly.

## Configuration Keys

All keys live in `DEFAULT_CONFIG` section 9 of `hotfix_harness/config.py` and can be overridden by `<TFC_HOME>/settings.json`.

| Key | Default | Meaning |
|---|---|---|
| `verifier_budget_share` | 0.20 | Verifier reservation (floor) |
| `max_verify_rounds` | 2 | Verify-repair rounds per turn |
| `min_verifier_seconds` | 30 | Skip the verifier below this |
| `per_call_ceiling_enabled` | True | Slice B master switch |
| `call_ceiling_fraction` | 0.75 | Share of stage time per call, used only while the stage still has more time than the call cap |
| `call_ceiling_draft_s` | 75 | Floor before first write. Scales up to 3x observed call latency on a slower model |
| `call_ceiling_working_s` | 150 | Floor after first write. Scales up to 4x observed call latency on a slower model |
| `call_ceiling_floor_s` | 15 | Minimum ceiling |
| `max_ceiling_recoveries` | 3 | Write-now re-entries |
| `require_green_closure` | True | Slice D handoff rule |
| `max_green_closure_nudges` | 2 | Handoff Check re-entries |
| `enable_stabilize_verify` | False | Legacy governor |
| `enable_hard_wrap_up` | False | Legacy governor |
| `enable_runaway_cot_guard` | False | Legacy governor |

## Telemetry

V4a emits `tfc_stage_start`, `tfc_stage_end`, `tfc_call_abort`, and `tfc_verifier_gate`, and adds `role`, `agent_id`, `call_elapsed_s`, `call_ceiling_s`, and `has_draft` to every `tfc_mmu_telemetry` event. HARNESS keeps these as `stage_events` in each trial's `trial_diagnostics.jsonl` record (`_extract_tfc_stage_events` in `HARNESS/evals/harness_runner/sdk_runners.py`), and `HARNESS/evals/scripts/analyze_tfc_v4a.py` reads them for the Phase 3 mechanism gates.

## Ablations

HARNESS gives every trial a fresh temporary `TFC_HOME`, so ablations use an overlay directory that the adapter copies into it when `SAGE_TFC_HOME_OVERLAY` is set. The overlays and the exact command live in [`ablations/README.md`](../ablations/README.md): `no_call_ceiling/` turns Slice B off and `no_contract_doctrine/` turns Slice C off. The builder seed skill cannot be overlaid, so the Slice C ablation keeps its one-clause "plainest code" residue.

## Lean Review of Slices A and B (2026-12-03)

A read-only lean review found `stage_clock.py` and the ceiling helpers lean and flagged integration gaps, which were fixed: the call timeout is now clipped to the active (stage or trial) deadline, so the 15s ceiling floor can no longer carry a call past a stage deadline; multi-turn fast-path builders get the `## Task (verbatim)` block ahead of the conversation context; the Mode B verified workflow honors the team's `verifier_role` / `repair_role` routing; and `verifier_budget_share` from config is validated like agent frontmatter.

Deliberately left as is: the stage-deadline refusal exists both in the MMU chat proxy and in `ResilientTimeoutLLM` (the proxy covers LLMs without `bind_stage`, the wrapper covers direct callers); the ceiling-recovery loop does not reuse `_reenter` (reusing it would nest recovery loops); repair deadlines are computed inline in `run_verify_repair_rounds` rather than as a named stage; and each re-entry path keeps its own bounded budget. Revisit these only if Phase 3 telemetry shows a problem.

## Interactive Modes

Interactive sessions use the seven-mode catalog in `packages/hotfix-harness/src/hotfix_harness/conversation/modes.py` (`coder`, `thinker`, `planner`, `inventor`, `explorer`, `executor`, `breaker`) and per-mode prompt cards under `packages/hotfix-harness/src/hotfix_harness/prompt/modes/`. See [MODES.md](MODES.md).

## Tests

`tests/test_v4a_stage_clock.py`, `tests/test_v4a_call_ceiling.py`, `tests/test_v4a_green_closure.py`, and `tests/test_v4a_verifier_verdict.py` cover the slices; see [`packages/hotfix-harness/tests/README.md`](../packages/hotfix-harness/tests/README.md). Run the suite with `python -m unittest discover -s tests -p 'test_*.py'` from `packages/hotfix-harness`. The governing rule for what may enter that suite is [`TESTING.md`](TESTING.md).
