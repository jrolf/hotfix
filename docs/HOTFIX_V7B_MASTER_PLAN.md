# Hotfix V7b (`HFX-V7B` / `hfx-v7b`) Master Plan: Unblock Completion Critic, Raise Output Ceilings, and Cut Counterproductive Friction

Status: **parked as frozen folder `generations/hfx-v7b`, not in production** (2026-12-16). See [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md). V7B never passed S6 certification, so its harness changes were reverted from `develop` and the built-in harness runs certified `HFX-V7A`. V7B returns only as a separate, side-by-side generation once it beats V7A on `SAGE-50-V1` (see [Harness generations](README.md#harness-generations)). Original status: active engineering master plan (2026-12-11). Base: `HFX-V7A` (`hfx-v7a`, `0.14.0`). Target: **`HFX-V7B`** (slug `hfx-v7b`, `hotfix-harness` `0.15.0`, bumped only after S6 certification passes). V5 execution physics still bind: [HOTFIX_V5C_MASTER_PLAN.md](HOTFIX_V5C_MASTER_PLAN.md), [HOTFIX_V5D_MASTER_PLAN.md](HOTFIX_V5D_MASTER_PLAN.md), [HOTFIX_V5E_MASTER_PLAN.md](HOTFIX_V5E_MASTER_PLAN.md), and [SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md).

## 1. Mandate

Across the 5-model `SAGE-50-V1` cohort (`250` trials per harness), `hfx-v7a` ranks `#1` on `ergo-1.0` (`44.50` AP), `qwen3.8-27b` (`38.48` AP), and `inkling-2-mini` (`35.19` AP), and improves `swe_bench_verified` (`33/70`, `+6` over `hfx-v5c`, `+5` over `zcode`). At the same time, `hfx-v7a` drops to `#4` on `deepseek/deepseek-v4.1-flash-1017` (`18/50`, `42.32` AP vs `pi` `36/50` / `58.39` AP and `zcode` `30/50` / `53.93` AP).

A forensic re-audit of all `250` `hfx-v7a` trials and peer trajectories established two critical facts:

1. **Most of the `pi` and `zcode` lead on `bigcodebench_hard` and `scicode` is unsandboxed answer-key access, not harness quality.** Unsandboxed peers read host benchmark files (`evals/raw/bigcodebench/hard.jsonl`, `~/.sage_scratch/scicode_data/problems_test.jsonl`) and Hugging Face datasets (`pi` flagged on 12 `deepseek-v4.1-flash` trials, 5 `ergo-1.0`, 1 `qwen4-35b-a3b`, 1 `qwen3.8-27b`; `zcode` copied hidden doctests verbatim in 9 BCB trials with 17 near-verbatim canonical matches vs 0 in Hotfix). Excluding near-verbatim canonical BCB copies, BCB passes are `mini-swe-agent` `18`, `zcode` `14`, `hfx-v7a` `14`, `pi` `12`, `hfx-v5c` `12`. Therefore, Hotfix's host-scan guard must remain strict.
2. **Inside Hotfix itself, specific subtractive and targeted defects are leaving real passes on the table.** `completion_critic` truncates JSON at `max_tokens=2048` / `max_iterations=2`, discarding failing probe evidence on `11` of `52` inconclusive failed trials; `builder` / `debugger` hit `10,240`-token `finish_reason="length"` truncation loops on `SciCode`; the Lane A `deterministic_only` warm-repair bounce (`16/52` passes) wastes hops without a failing test; `DRAFT_GATE_LOCKED` (`192` rejections / `81` trials) and `RECON_REDIRECT` (`137` rejections / `56` trials) block deep multi-file reads; and `bash_scoped.py` produces ~35 false-positive refusals plus a Matplotlib font-cache lock hang (`sage_bcb_007`, `>300s`).

V7b is a small revision on the eval path that fixes the critic, output-ceiling, and shell-guard bottlenecks while protecting every V7a strength (`scout -> builder` SWE handoff, `debugger` rescues, `verifier_blocked`, strict host-scan isolation, and byte-frozen Zone 1 tool schemas). Phase 1 tested two further cuts, removing the Lane A bounce and turning off the draft and recon gates, and both cost passes. Those two stay as they were in V7a. Section 5 records the measurement.

## 2. Engineering Specification

All harness paths below are relative to `packages/hotfix-harness/src/hotfix_harness/`.

### S1 - Completion Critic: Finish the Verdict and Repair When the Probe Failed

- In `config.py`, raise `role_max_output_tokens["verifier"]` from `4096` to `8192`.
- In `roles/strategist.py`, raise `_critic_synthesis_params` default `max_tokens` and the `run_completion_critic` synthesis call from `2048` to `8192`, and raise `max_iterations` in `run_completion_critic` from `2 if can_exec_probe else 1` to `4 if can_exec_probe else 1`.
- Add `_probe_evidence_shows_failure(probe_evidence)` to detect `Traceback (most recent call last)` or `[exit_code=N]` (`N != 0` and `N != 124`). When `parsed` is missing or `inconclusive` is True, if `_probe_evidence_shows_failure` returns non-empty evidence, convert the verdict to `status: "failed"` (`inconclusive: False`, `has_behavioral_gap: True`) quoting the probe failure so `run_verify_repair_rounds` dispatches repair. When probe evidence is clean or absent, preserve `inconclusive` and exit cleanly.

### S2 - Output Ceilings for `builder` and `debugger`

- In `config.py` (`role_max_output_tokens`) and `prompt/agents_builtin/{builder,debugger}.md`, raise `builder` and `debugger` `max_output_tokens` from `10240` to `32768`.
- In `llm_factory.py` (`resolve_model_spec`), clamp `effective_max_tokens = min(role_cap, declared_max_tokens)` so role ceilings never exceed what a model declares.
- Keep `ceiling_retry_max_tokens` at `10240` for post-stall retries.

### S3 - Keep the Lane A Evidence Bounce

Phase 1 removed this bounce. On `qwen3.8-27b`, repair rounds fell from `13/17` to `0/17` because a round-1 critic pass at `deterministic_only` exited before the edge-case hop that had been turning shallow probes (`1/5`, `3/4`, `11/12`) into full passes. V7b restores it.

- In `roles/strategist.py` (`run_verify_repair_rounds`), keep the `lane` argument and the `lane_a_requires_behavioral_evidence` block. On Lane A, round 1, a critic pass whose ladder value is still `deterministic_only` (no behavioral probe and no targeted check) is downgraded and one warm-repair hop runs. Later rounds may accept that same ladder value. Lane B does not bounce.

### S4 - Keep the Two Tool-Blocking Gates On

Phase 1 turned both gates off. Lane B builders ignored the soft pacing reminder, spent the budget on read-only `bash_scoped` calls, and exited with an empty diff (`zero_diff` `2/26` to `13/26` on `ergo-1.0`, `2/24` to `11/24` on `deepseek-v4.1-flash`). V7b keeps the V7a circuit breakers.

- In `config.py`, `"enable_executor_draft_gate"` stays `True` and `"bash_recon_max_consecutive"` stays `2`. The one-shot Zone 4 pacing reminder stays active as an earlier nudge. It does not replace the hard stop.
- `roles/draft_gate.py` documents that the executor gate is on by default and that Zone 1 tool schemas stay byte-frozen.

### S5 - Shell Guard False Positives and Matplotlib Cache

- In `tools/bash_scoped.py` (`calibrate_bash_command`), test `_SHELL_MUTATE_HINT_RE` against `_NULL_REDIRECT_RE.sub("", cmd_str)` for the `site-packages` mutation check so `2>&1` / `> /dev/null` on read-only `python -c` commands are not refused.
- Add `_mask_own_paths(cmd_str, cwd, config)` to mask `abspath(cwd)`, `realpath(cwd)`, and `scratch_root` (with and without `/private`, longest first) with `.` before running `_HOST_BENCHMARK_SCAN_RE`, while keeping host-scan protection strict.
- In `_execute_scrubbed_shell`, when `scratch_dir` is set, default `MPLCONFIGDIR` to `<scratch_dir>/mplconfig` and `MPLBACKEND` to `Agg`, seeding `fontlist-*.json` from the user's home font cache in a `try/except OSError` block.

## 3. Slices and Gates

| Slice | Scope | Gate |
| --- | --- | --- |
| **S0** | Branch `v7b`, `HOTFIX_V7B_MASTER_PLAN.md`, docs index, `AGENTS.md`, and forensic corrections in `HFX_V7A_FORENSIC_DEEP_DIVE.md`. | Docs render, links resolve, no code changed. |
| **S1** | Critic `max_tokens=8192`, `max_iterations=4`, and failing-probe repair conversion (`tests/test_v7b_critic.py`). | Full harness + coder suites green. |
| **S2** | `builder`/`debugger` `32768` ceiling and `resolve_model_spec` clamp (`tests/test_v7b_ceilings.py`). | Full harness + coder suites green. |
| **S3** | Keep the Lane A `lane_a_requires_behavioral_evidence` bounce. Phase 1 removed it and `qwen3.8-27b` lost its edge-case repair hop. | Full harness + coder suites green. |
| **S4** | Keep `enable_executor_draft_gate=True` and `bash_recon_max_consecutive=2`. Phase 1 turned both off and Lane B exited with empty diffs. | Full harness + coder suites green. |
| **S5** | Null-redirect and own-workspace-path false-positive fixes + `MPLCONFIGDIR` (`tests/test_v7b_shell_guards.py`). | Full harness + coder suites green. |
| **S6** | Lock `hotfix-v7b`, wire `hfx-v7b` adapter, certify 5x50 `SAGE-50-V1` vs V7A, write `V7B_CERTIFICATION_READOUT.md`, and bump identity to `HFX-V7B` (`0.15.0`) only if hard, protection, and outcome gates pass. | `250/250` trials, `0` `memory_killed`, `0` answer-key flags, `>=52/110` SWE passes (no model `>-2` vs V7A), `>=79/250` total passes, `>=39.78` mean AP. |

## 4. Deferred, With Reasons

- Sandboxing `local_55` trials or relocating `evals/raw` in `sage-bench`: alters all published peer comparisons and requires a separate decision.
- Lane A adversarial self-test prompt: inspected BCB failures stem from underspecified task prompts, not missing self-tests.
- Harness-metadata refusals (`.hotfix/`, `.tfc/`, `.sage_baseline_tests.json`): legitimate isolation, ~1 turn cost.
- Zero-call `debugger` telemetry (`7` trials), full-budget `deepseek-v4.1-flash` SWE runs (`7` trials), and SciCode/LCB single-run noise vs `hfx-v5c`: revisit after S6 certification.
- Deleting `draft_gate` / `RECON_REDIRECT` code: deferred. Phase 1 showed those gates are the reason Lane B still writes a diff.

## 5. Phase 1 Correction

The first `hfx-v7b` certification slice was aborted after `91` overlapping `SAGE-50-V1` trials scored `22` passes against `32` for `hfx-v7a`. Two changes accounted for the gap, and both are reverted in this update. S1 (critic ceilings and failing-probe repair), S2 (`32768` builder and debugger ceilings clamped to the model's declared `maxTokens`), and S5 (null-redirect and own-workspace shell guards, plus a per-trial Matplotlib cache) stay. With S3 and S4 restored, `hfx-v7b` is strictly additive over `hfx-v7a` on the mechanisms Phase 1 actually measured. Certification has not been re-run.
