# Hotfix V5d (`hfx-v5d`) Master Plan

Status: engineering implementation of Cursor seams on the V5c spine (2026-12-09). Base build: V5c (`0.8.0`, branch `v5c`). Active build: V5d (`0.9.0`, branch `v5d`, adapter `hfx-v5d`). Predecessor: [HOTFIX_V5C_MASTER_PLAN.md](HOTFIX_V5C_MASTER_PLAN.md). Comparative analysis: the research note `v5c-vs-cursor-harness-analysis.md` under the HOTFIX research tree.

## 1. Goal

V5d makes the harness more coherent and more usable outside a short scored trial. SAGE remains a measurement surface. It is not the sole objective. Longer-horizon work should be able to continue from written handoffs instead of from a single overloaded context.

## 2. Design stance

Keep the V5c physics: lanes A/B/C/T, scout-fronted Lane B, narrowed leases, shell rewrite, failure-typed repair, frozen builds, scratch roots, and the memory watchdog. Keep depth 2. Do not add default roles or default parallel builders.

Add Cursor's seams: a mandatory rich stage handoff, a verification evidence ladder that includes `verifier_blocked`, a `verify_recipe` inherited by the critic and the debugger, the acceptance author on outside eval and A/B-gated under SAGE, long tool results already spilled to artifacts with a `read_slice` pointer, and an append-only session handoff ledger.

Refuse flat lock coordination, an overloaded continuous executor, unlimited planner depth, swarm fan-out, accepting a steady error rate inside scored cells, and role-specific candidate models inside a pinned SAGE cell.

## 3. Workstreams

W1. Rich handoffs on scout, builder, debugger, critic, and acceptance author. Fields: `status`, `what_changed_or_found`, `evidence`, `verification_level`, `notes_concerns_deviations`, `brief_feedback`, `suggested_follow_ups`. Persist each one and paste the prior handoff into the next contract.

W2. Evidence ladder: `behavior_verified`, `targeted_test_verified`, `deterministic_only`, `verifier_blocked`, `verifier_failed`, `inconclusive`. `verifier_blocked` does not enter warm repair as if the patch failed.

W3. Synthetic failure handoffs when a stage ends without a parseable verdict.

W4. `acceptance_author_enabled`: on outside eval unless `disable_acceptance_author` is set; off under `eval_enforcement` unless `enable_acceptance_author` or `enable_acceptance_author_eval` is true.

W5. Long observations already spill through the MMU shaper to Plane B with a `read_slice` invitation. When a trial has a scratch root and a tool result exceeds `long_result_spill_chars` (default 8000), `finalize_tool_output` also writes the full text under `spills/` and appends a pointer. `spill_long_text` is the helper.

W6. Session ledger at the trial scratch root (or `.hotfix/handoffs` when no scratch root exists). Interactive profiles rewrite `.hotfix/scratchpad.md` from the latest handoffs instead of appending forever.

W7. Builder, debugger, and strategist dispositions state numeric delegation caps: prefer 0 extra scouts inside a valid lease, at most 2 scouts and 1 debugger per builder. Those lines live in the role disposition, so `--bare` still shows them.

W8. Measurement: unit tests, adapter registration for `hfx-v5d`, a host playtest scenario `longer_horizon`, and a certification note. A full SAGE-50 cell is not launched from this implementation pass because it requires a live model server and an explicit eval run. The readout is [V5D_CERTIFICATION_READOUT.md](V5D_CERTIFICATION_READOUT.md).

## 4. Gates

| Measure | V5d gate |
| --- | --- |
| Stage handoff present after a specialist verdict | required fields populated by the harness even when the model omits them |
| Critic records `verification_level` | one of the six ladder values |
| `verifier_blocked` | does not start warm repair |
| Acceptance author under eval enforcement with the flag unset | off |
| Acceptance author outside eval | on |
| Pre-edit token share | must not regress past the V5c Docker gate of 20% when a cell is run |
| AP / strict pass | reported, not the ship gate |

## 5. Non-goals

Beating V5c AP. Recursive planners. Default worktree swarms. Mid-eval model routing. Shared mutable coordination files between siblings.
