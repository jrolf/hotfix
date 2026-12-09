# Hotfix `0.5.0a0` (`V4c` Baseline) Eval-Enforcement Design

`Hotfix 0.5.0a0` inherits the `tf-coder-v4c` engine baseline: the full V4b conversational `SessionEngine` plus five benchmark-only enforcement slices gated behind `eval_enforcement` (`False` by default and pinned `False` in `INTERACTIVE_CONFIG` so interactive sessions in `Hotfix Coder` and `Hotfix Studio` stay purely conversational).

> **Evolution Note (2026-12-08)**: After certifying all 35 cells (`1,750` trials) of `SAGE-50 v2` at a `1M`-token ceiling, V4c cut empty-workspace (`no-artifact`) exits from `29.6%` (`tfc-v4b`) to `14.0%` (`+2.81` pooled AP over `tfc-v4b`), while exposing six coercive trade-offs that are superseded in [`HOTFIX_V5_MASTER_PLAN.md`](HOTFIX_V5_MASTER_PLAN.md) and [`SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md`](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md).

## Guardrail: `eval_enforcement`

- `DEFAULT_CONFIG["eval_enforcement"] = False` in `hotfix_harness/config.py`.
- `sage-bench` sets `eval_enforcement = True` only for headless benchmark runs (`hotfix-eval`).
- `INTERACTIVE_CONFIG` (`hotfix_harness/conversation/turns.py`) pins `eval_enforcement = False`, verified by `test_v4c_conversation_invariance.py`.

## The Five V4c Slices

| Slice | Module in `hotfix_harness/` | Mechanism | Certified `SAGE-50 v2` Outcome (`250` Trials) |
|---|---|---|---|
| **A: Draft Gate** | `roles/draft_gate.py`, `roles/phase_governor.py` | Escalates from `COMMIT_DRAFT_HARD` to tool-filtering (`lock` -> `forced`) until `has_draft()` becomes true | Cut pooled `no-artifact` rate to `14.0%` (best of 7 harnesses), but hurt multi-file `locR` (`0.45`) and Zone 1 KV cache (`80.2%`) -> replaced in V5 |
| **B: Ceiling Retry** | `llm_factory.py`, `roles/mmu_agent.py` | Retries `CallCeilingExceeded` (`45 s` draft cap) with `reasoning_effort = "low"` and `max_tokens = 8000` | Prevented hung single calls, but discarded `378` in-flight streams and truncated `scicode` math -> replaced in V5 with `150 s` stall guard + Turn-1 step sizing |
| **C: Eval Guidance** | `roles/eval_guidance.py` | Injects Contract Checkpoint on `builder` and Probe Requirements on `verifier` | Improved single-file contract completion (`42.5` AP on `32` single-file tasks), while cold multi-turn `verifier` still had `55.9%` false-pass -> replaced in V5 with 1-call fresh Completion Critic |
| **D: Token Clock** | `config.py`, `roles/stage_clock.py` | Shared `trial_token_ledger` halting calls at `token_finish_ratio` (`0.92`) before proxy HTTP 429 | Dropped 1M ceiling collisions from `73/250` (`v4b`) to `10/250`, but compounded `0.90 x 0.92 = 828k` haircut and left `0%` token share reserved for repair -> fixed in V5 (`0.96` ceiling + `12%` reserved repair tokens) |
| **E: Scoped Check Scratch** | `tools/bash_scoped.py` | Blocks unbounded repo-wide `go test ./...` in `run_checks` and bounds `TMPDIR`/`GOTMPDIR` to `verifier_scratch_quota_mb` (`512` MB) | Zero disk-full verifier failures across all `1,750` `SAGE-50 v2` trials -> retained in V5 |
