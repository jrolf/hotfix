# HFX-V7D Master Plan: Strategist-Led Eval, Fixed and Measured Fairly

HFX-V7D is a parked harness generation on branch `v7d`, cut from `v7c` (V7C rebased onto the 0.14.x line, identity commit `8ed3b96`). It fixes the defects the V7C SAGE-50 run exposed, routes every eval trial through the Strategist model with guardrails and a safety net, adds timing and delegation telemetry, and is measured in a paired three-arm run against V7A so host load cannot distort the result. Like V7B and V7C, it ships side by side only after it beats V7A on SAGE-50-V1; it never edits the shared built-in harness.

## How V7D is built and run (generation folders)

V7D follows the side-by-side generation model described under "Harness generations" in [README.md](README.md). The source of truth is branch `v7d`; nothing is merged into `develop`.

- The branch declares its own identity: `HARNESS_GENERATION = "HFX-V7D"` and `HARNESS_ID = "hfx-v7d"` in `hotfix_harness/__init__.py`, plus the identity references in `config.py`, `tools/introspect.py`, and the identity tests. Package version stays at the V7C base (`0.14.6`).
- Interactive use: `hotfix generation forge hfx-v7d --ref v7d`, then `hotfix generation test hfx-v7d`, then `hotfix --harness hfx-v7d`. The build lands in `<HOTFIX_HOME>/versions/hotfix-v7d`.
- Eval use: the same `forge_generation("hfx-v7d", "v7d", ...)` call with `home_dir` pointed at the eval forge home that sage-bench reads (`HOTFIX/cache/forged_harnesses`), run under the same interpreter that forged the frozen V7A build, so both arms launch from the same Python. sage-bench reuses an existing folder, so the `hfx-v7d` and `hfx-v7d-staged` adapters only name `forged_version="v7d"`.
- `test_modes.test_eval_profile_frame_is_byte_identical` is re-pinned on this branch after the Part B prompt change, so `generation test hfx-v7d` passes cleanly (the V7C branch still carries the unpinned hash).

## 1. What the V7C run actually showed

All numbers are from `evals/runs/sage50_v2_hfx-v7c_r1_qwen4_35b_a3b` against `evals/runs/sage50_v2_hfx-v7a_r1_qwen4_35b_a3b` in sage-bench (Qwen4, 50 tasks each).

- **The Strategist model never ran.** `run_turn` in `roles/strategist.py` sends every eval task down `_try_single_specialist_fast_path`, where `select_workspace_lane` picks the lane from file counts. Result: 0 wave plans, 0 `exclude_paths`, 1 `delegate_task` call (refused).
- **Agent time went up 31%** (221 s to 289 s per task). Model time fell 5%; tool and gate time rose from 60 s to 136 s.
- **Lane C deadlock, 2 trials scored zero** (`sage_swep_002`, `sage_swev_016`). The builder got `LEASE_DENIED` on the file it had to edit while `DRAFT_GATE_LOCKED` blocked everything else. `run_verified_multi_contract_workflow` returns silently when nothing was edited, and Lane C has no lease widening.
- **Split scouts hid caller files.** `_merge_area_outcomes` in `roles/gateway.py` keeps the first 8 spans in area order, so later areas are cut. Lane C fired 3 times in V7C and 0 times in V7A; `sage_swep_012` edited 4 of the 6 needed files.
- **Tier-1 timeouts counted as failed builds.** `run_tier1_deterministic_checks` swaps `python` for `sys.executable` and treats exit 124 as a defect. V7C had 4 such timeouts (V7A had 0, because its forge interpreter lacked `docutils` and failed fast). Repair time rose from 1,328 s to 3,033 s.
- **Unbounded shell calls.** `sage_scicode_006` lost 480 s to two calls that ran to their 180 s and 300 s timeouts; the model then tried `timeout 30 ...`, which does not exist on macOS.
- **Unfair timing comparison.** V7C ran at 13.1 concurrent trials on the host; V7A ran at 5.5. Eight V7C trials hit the 600 s cap against one for V7A.
- **Little surface for parallel builders.** 37 of 50 trials edit one file; about 10 edit two or more.
- **V6A is not the risk here.** V6A did not fail because the Strategist delegated freely. Its eval still used the fast path; it failed because its decision spine declined every delegation (F1 in [HOTFIX_V7A_MASTER_PLAN.md](HOTFIX_V7A_MASTER_PLAN.md)). The risk V7D must guard against is different: orchestration overhead and trials that end with no edit.

## 2. Design in one view

Three arms, one paired run:

- `hfx-v7a`: frozen baseline, unchanged.
- `hfx-v7d-staged`: V7D code with the fixed pipeline (isolates the effect of the Part A fixes).
- `hfx-v7d`: V7D code with `eval_strategist_led` on (the real test).

```python
# STRATEGIST-LED EVAL TURN (HFX-V7D)
Define "run_turn", given [user_prompt]:
    Where user_prompt is the SAGE task text, verbatim.
    # The Strategist decides the shape of the work; the harness keeps the safety physics.
    Probe the workspace shape and write it into the Strategist's context.
    Skip the single-specialist fast path, because strategist-led eval is on.
    Run the Strategist loop with a cap of eight iterations:
        For each delegation the Strategist sends:
            If any assignment names a mutating role:
                Run the batch through the verified workflow, with its wave plan.
            Otherwise:
                Dispatch the read-only batch in parallel.
    # A weak model may talk instead of delegating. The trial must still produce a patch.
    If no file changed and at least 120 seconds of wall budget remain:
        Record a strategist-fallback event with its reason.
        Run the fixed pipeline once on the same task.
    Emit the time ledger for the turn.
    Stop with a settled terminal reason.
```

## 3. Part 0 - Create V7D

Status: landed. Branch `v7d` cut from `v7c` at `8ed3b96`; identity set to `HFX-V7D` / `hfx-v7d`; identity tests updated.

## 4. Part A - Defect fixes (both V7D arms)

Status: landed (uncommitted). A1: MMUAgent counts LEASE_DENIED per path, emits hotfix_lease_denial_stop, and returns a blocked upward verdict after max_lease_denials_per_path. A2: run_verified_multi_contract_workflow runs one recovery builder via run_verified_build_workflow and emits hotfix_multi_contract_recovery when the wave edits nothing or any outcome carries lease_denied_paths. A3: _merge_area_outcomes round-robins spans (cap 12), sets recon_split, and _detect_disjoint_lane_c_clusters skips Lane C when that flag is set. A4: run_tier1_deterministic_checks treats exit 124 as inconclusive evidence with timed_out_checks; run_verify_repair_rounds records an inconclusive tier1 gate when every executable check timed out. A5: Tier-1 resolves python/python3 from the scrubbed PATH before falling back to sys.executable. A6: eval bash_scoped clamps to shell_max_timeout_seconds_eval with a narrow-command hint; _execute_scrubbed_shell installs a scratch timeout shim when the host lacks one.

## 5. Part B - Strategist-led eval (`hfx-v7d` arm)

Status: landed (uncommitted). B1: eval_strategist_led skips fast_path and tags execution_route hop0_eval_led via _strategist_led_eval in run_turn. B2: _build_zone2_strategist_context appends Workspace Shape from probe_workspace_environment and list_source_areas when the flag is on. B3: eval_enforced mutating delegations force verified_workflow in _delegate_task and _coalesce_strategist_delegate; waves flow through run_verified_multi_contract_workflow into dispatch_contracts. B4: strategist-led turns cap hop-0 iterations at eval_strategist_max_iterations. B5: zero-edit/no-dispatch turns emit hotfix_strategist_fallback and run _try_single_specialist_fast_path when trial wall remains. B6: verified runs record verifier_tier1 on the work graph for the completion gate; max_gate_retries is 1 under strategist-led. B7: eval strategist.md Dispatch card plus tests/test_modes.py frame digest re-pin. Guard: scouts-only verified batches skip multi-contract recovery. Tests in tests/test_v7d_strategist_led.py; playtest playtests/scenarios/v7d_strategist_led.json.

## 6. Part C - Telemetry

Status: landed (uncommitted). One `hotfix_time_ledger` event fires immediately before each eval `agent_settled` on skill_fork, fast_path, and hop0_eval_led routes; gathering is wrapped so failures still emit a partial ledger. `execution_route` copies `_last_execution_route` for the turn. `wall_s` is monotonic seconds since turn start (`_begin_eval_turn_telemetry`). `strategist_llm_s` sums hop-0 `MMUAgent.stats['llm_wall_s']` (per completed model call via `_MMUChatProxy.last_call_elapsed_s`) plus the wall time of `classify_turn_routing` as an upper bound when DECIDE runs outside the agent wrapper. `specialist_llm_s` sums `stats.llm_wall_s` across this turn's `completed_runs` slice. `tool_s_by_tool` merges per-run `tool_seconds` from specialists (Strategist hop-0 tools are excluded). `tier1_gate_s` accumulates on the gateway from `run_verify_repair_rounds` Tier-1 calls. `specialist_seconds_sum` sums each run's `duration_s` from `run_ephemeral_specialist`. `overlapped_specialist_seconds` and `max_concurrent_specialists` sweep run `[start_monotonic, end_monotonic]` intervals. `delegations_by_role` counts runs by role. `dispatch_batches`, `wave_count`, `recon_splits`, and `parallel_builder_batches` come from gateway per-turn counters reset at eval turn start. `fallback_used` mirrors `_turn_fallback_used` from Part B. Pure helper `roles/time_ledger.build_time_ledger`; tests in `tests/test_v7d_strategist_led.py`. Sage-bench adapter passthrough (C3) unchanged in this worktree slice.

## 7. Part D - Forge and sage-bench wiring

Status: pending. Forge into the eval forge home with V7A's interpreter, `hfx-v7d` and `hfx-v7d-staged` adapters, paired docket, `paired_cell_readout.py`.

## 8. Part E - Pilot gate

Status: pending. 8 tasks, 3 arms, 24 trials, with explicit go or no-go criteria.

## 9. Part F - Paired SAGE-50 run and readout

Status: pending. Paired three-arm SAGE-50 run on Qwen4, lane merge, certification, `V7D_CERTIFICATION_READOUT.md`.
