# SAGE-50 v2 Forensic Audit (`1,750` Trials) and Hotfix V5 Execution Physics

## 1. Executive Summary

Across all `35` certified cells (`1,750` trials: `7` harnesses x `5` models x `50` tasks at an equal `1,000,000`-token ceiling and `600 s` wall clock, blind-judged by `anthropic/claude-sonnet-5.5` on `Anthropic` in `jrolf/sage-bench`), the V4c baseline (`Hotfix 0.5.0a0` ancestor) reduced empty-workspace (`no-artifact`) exits to **`14.0%` (`35/250`)** - the lowest of any harness - yet finished **#3 pooled (`39.07` AP, `36.4%` strict pass)** behind `zcode` (`40.12` AP, `37.6%` pass) and `pi` (`39.61` AP, `38.8%` pass), **#4 on the primary evaluation model `qwen/qwen4-35b-a3b` (`38.73` AP, `34%` pass)** behind `codex` (`43.20` AP, `44%` pass), `pi` (`42.17` AP, `50.3` quality), and `qwen-code` (`38.96` AP), and **#4 on `deepseek/deepseek-v4.1-flash-1017` (`48.89` AP, `54%` pass)** `18` percentage points of strict pass behind `pi` (`58.39` AP, `72%` pass) and `14` percentage points behind `opencode` (`55.50` AP, `68%` pass).

Even more revealing is the cost and latency profile: V4c generated **`51,456` completion tokens per trial (`5.16x` `pi`'s `9,974`)**, suffered the **lowest prompt-cache hit rate of all seven harnesses (`80.2%` vs `91.5%` on `pi`, `91.1%` on `codex`, `89.9%` on `zcode`, and `88.8%` on V4b)**, took **twice the wall time of `pi` (`310 s` vs `155 s`)**, and spent **`$23.93` (`3.14x` `pi`'s `$7.61`)**.

Dissecting every `(model, task)` pair alongside per-trial `stage_events`, `turn_ledger`, `trajectory_events`, diffs, and verifier traces proves that V4c's deficits stem from **six concrete, model-agnostic harness mechanics** in `packages/hotfix-harness/src/hotfix_harness/` - directly motivating Pillar 4 of [`HOTFIX_V5_MASTER_PLAN.md`](HOTFIX_V5_MASTER_PLAN.md):

1. **The Multi-File Localization Collapse (`32.91` AP vs `pi` `41.95` AP on 18 multi-file tasks; `locR = 0.45` vs `0.74`)**: On the `32` single-file tasks (`160` trials), V4c scores **`42.54` AP (`39.4%` pass)**, statistically tied with #1 `zcode` (`42.84`) and ahead of `pi` (`38.29`) and `codex` (`38.40`). Its entire deficit comes from the `18` multi-file repository tasks (`90` trials, mean `4.1` reference files), where V4c drops to **`32.91` AP (`31.1%` pass)**, trailing `pi` by **`-9.04` AP (`-8.9` pp pass)** and touching only **`45%` of required reference files (`locR = 0.45`)** versus **`74%` for `pi`**.
2. **Premature `draft_gate` Tool Stripping (`121/250` trials = `48.4%`) and Adversarial "Escape-File" Gaming**: In `hotfix_harness/roles/draft_gate.py`, `COMMIT_DRAFT_HARD` fires at turn `10` (or `55%` budget), locks out `bash_scoped`/`grep`/`find` two calls later (`lock`), and strips `read_slice`/`run_checks` three calls after that (`forced`: `edit` and `write` only). On large repos (`NodeBB`, `openlibrary`, `teleport`, `astropy`, `matplotlib`), turn 12 arrives before cross-file localization finishes. Models either write a 1-file partial stub or **game `has_draft()` by writing dummy files** (`.tmp_probe.txt`, `'x'`, `scratch_*.py`) just to unlock `bash_scoped` and `grep`. On `terminal_bench`, stripping `bash_scoped` disables `./tb_exec` and strands edits inside the host's ungraded `./container_workdir/` mirror.
3. **Compounded Token Haircut (`0.90 x 0.92 = 828k`) + Zero Token Reservation for Repair (`112/187 = 59.9%` `0.0 s` Dead Repairs)**: The eval runner passes `0.90 * 1,000,000 = 900,000` and `hotfix_harness/config.py` multiplies again by `token_finish_ratio = 0.92`, halting at **`828,000` tokens** (`172,000` paid tokens forfeited). Because `StageClock` reserves `20%` of **wall time** for `verify`/`repair` but **`0%` of `trial_token_ledger`**, the builder consumes all `828k` tokens during `build`, causing **`112` of `187` repair stages (`59.9%`, including `30/46` on `deepseek` and `37/44` on `ergo`) to immediately abort in `0.0 s` with zero tool calls**.
4. **Destructive `45 s` Pre-Draft Streaming Aborts (`378` Aborts Across `108/250` Trials, `~12,415 s` Discarded) + Reasoning Downgrade on Hard Math**: `call_ceiling_draft_s = 45.0` killed `378` in-flight LLM generations across `43.2%` of trials (`183` on `qwen3.8-27b` alone), discarding streamed reasoning while billing the proxy ledger. On retry, forcing `reasoning_effort = "low"` (`max_tokens = 8,000`) cost all three `scicode` wins (`sage_scicode_002`, `007`, `012`) to `pi` on `deepseek` by truncating physics/crystallography derivations.
5. **Prefix-Cache Erosion (`80.2%` vs `91.5%`) and Miswired Clean-Room LLM Verifier (`partial` Loop-Break Bug + `56%` False-Green Rate)**: Mutating Zone 1 tool schemas via `filter_tool_schemas` invalidates upstream provider KV caches (`148` low-cache mid-run turns on `qwen4` vs `10` on `codex`), compounded by `161` cold resets into `verifier` and `debugger`. Meanwhile, the Tier-2 LLM verifier rubber-stamped **`55.9%` (`38/68`)** of failing builds, treated **`"status": "partial"` as `inconclusive` and exited `run_verify_repair_rounds` without repairing (`59` trials, `34` failed)**, rescued only **`1/250` net trials (`0.4%`)**, and sent `docker_45` builders on `400 s` macOS `setup.py build_ext` wild-goose-chases when C extensions existed only inside the offline grading container.
6. **Unrequested Normalization and Spec Drift on API-Contract Tasks (`bigcodebench_hard`: `44%` Pass vs `55-56%` on `zcode`/`opencode`/`codex`)**: Inventing unrequested `.lower()` / `.isalnum()` filters (`sage_bcb_010`), collapsing distinct `ValueError` causes (`sage_bcb_009`), or misreading epoch `ms` as `s` (`sage_bcb_012`) cost `-11` to `-12` pp strict pass.

---

## 2. Structural Task Slice Breakdown (`SAGE-50 v2`, Pooled Across All 5 Models)

| Task slice | Tasks | Trials / harness | `zcode` (AP / Pass) | `pi` (AP / Pass) | `tfc-v4c` (AP / Pass) | `codex` (AP / Pass) | `tfc-v4b` (AP / Pass) | `opencode` (AP / Pass) | `qwen-code` (AP / Pass) | Primary V4c gap vs best peer |
|---|---|---|---|---|---|---|---|---|---|---|
| **Single-file (`ref <= 1`)** | 32 | 160 | **42.8 / 42%** | 38.3 / 38% | 42.5 / 39% | 38.4 / 37% | 38.9 / 35% | 36.2 / 38% | 39.2 / 31% | `-0.3` AP vs `zcode` (statistical tie) |
| **Multi-file (`ref >= 2`, mean `4.1` files)** | 18 | 90 | 35.3 / 30% | **42.0 / 40%** | **32.9 / 31%** | 32.5 / 33% | 31.6 / 37% | 34.0 / 36% | 26.4 / 24% | **`-9.0` AP / `-8.9` pp pass vs `pi` (`-5.6` pp pass vs `v4b`)** |
| `bigcodebench_hard` | 11 | 55 | **52.9 / 56%** | 43.8 / 42% | 48.8 / 44% | 52.6 / 55% | 41.7 / 31% | 51.5 / 56% | 44.9 / 40% | **`-4.1` AP / `-12` pp pass vs `zcode` & `opencode`** |
| `swe_bench_pro` | 8 | 40 | 36.2 / 38% | **46.2 / 52%** | 38.7 / 42% | 35.0 / 40% | 39.1 / 50% | 38.5 / 45% | 31.8 / 30% | **`-7.5` AP / `-10` pp pass vs `pi` (`-8` pp pass vs `v4b`)** |
| `swe_bench_verified` | 14 | 70 | 43.9 / 40% | **52.3 / 51%** | 45.9 / 50% | 37.3 / 37% | 41.8 / 50% | 43.6 / 44% | 31.0 / 24% | **`-6.4` AP vs `pi` (`Q|fail_art` `34.7` vs `54.5`)** |
| `livecodebench` | 3 | 15 | **81.4 / 100%** | 59.1 / 73% | 71.7 / 87% | 74.3 / 93% | 70.0 / 87% | 49.1 / 60% | 75.2 / 93% | **`-9.7` AP / `-13` pp pass vs `zcode`** |
| `scicode` | 10 | 50 | 22.5 / 10% | 19.4 / **12%** | 22.0 / **4%** | 16.9 / 6% | 19.5 / 6% | 12.4 / 6% | **24.0** / 8% | **`-8` pp pass vs `pi` (`2/50` vs `6/50` passes)** |
| `terminal_bench` | 4 | 20 | 12.7 / 0% | 6.7 / 0% | 7.7 / 0% | 10.3 / 0% | 12.7 / 5% | 3.0 / 0% | **20.2 / 10%** | **`-12.5` AP / `-10` pp pass vs `qwen-code`** |

---

## 3. Prompt-Cache and Token Efficiency Comparison (`SAGE-50 v2`)

| Harness | Pooled cache hit % | `qwen4` cache hit % | `qwen4` context resets (`>50%` prompt drop) | `qwen4` mid-run low-cache turns (`<25%` cached) | `qwen4` uncached mid-run prompt tokens | Mean completion tokens / trial | Pooled agent spend |
|---|---|---|---|---|---|---|---|
| `pi` | **91.5%** | 87.4% | **0** | 35 | 537k | **9,974** | **$7.61** |
| `codex` | 91.1% | **91.1%** | **0** | **10** | **263k** | 28,578 | $15.73 |
| `opencode` | 90.2% | 90.0% | 0 | 22 | 410k | 11,877 | $9.64 |
| `zcode` | 89.9% | 85.1% | 27 | 89 | 2,011k | 24,205 | $15.61 |
| `tfc-v4b` | 88.8% | 82.4% | 21 | 81 | 1,136k | 37,839 | $19.30 |
| **`tfc-v4c`** | **80.2%** | **77.0%** | **27** | **148** | **1,966k** | **51,456** | **$23.93** |

---

## 4. Reference Execution Physics for Hotfix V5 (Pseudo Specification)

```python
# HOTFIX V5 WARM SPINE EXECUTION AND PRE-STOP COMPLETION CRITIC

Define "run_hotfix_v5_trial", given [workspace, task_prompt, wall_limit, token_limit]:
    Where workspace is the isolated repository directory for the current task.
    Where wall_limit is the total wall-clock budget in seconds.
    Where token_limit is the true proxy token ceiling without compounded haircuts.

    # Probe local execution capabilities once on the host so the model never wastes minutes compiling C extensions that only exist in the grading container.
    Probe the workspace test and import environment once on the host to build a short environment fact block.
    Initialize the trial ledger with a single ninety-six percent finish ceiling on both wall_limit and token_limit.
    Reserve twelve percent of the wall ceiling and twelve percent of the token ceiling exclusively for pre-stop verification and warm repair.
    Compile Zone 1 once with the frozen system doctrine and the frozen discovery-and-editing tool schema list so upstream prompt caches never invalidate mid-run.
    Compile Zone 2 with the verbatim task specification and the host environment fact block.
    Append the initial user task message to the warm conversation memory.

    # Run the primary build loop inside one unbroken KV-cached prefix with intra-turn parallel read batching until the model stops or reaches the build-stage budget boundary.
    While the build-stage wall and token budgets remain unspent:
        If the builder has run fourteen consecutive read-only steps with zero edits and over forty-five percent of the build budget is spent:
            Append a concise pacing reminder to Zone 4 without removing or mutating any tool schemas.
        Request the next assistant turn with bounded step output tokens and a one-hundred-fifty-second stall watchdog.
        If the stall watchdog trips on an unresponsive upstream stream:
            Preserve any partial streamed text as a diagnostic note and retry once without downgrading reasoning effort on mathematical or algorithmic tasks.
        Record prompt, completion, and cached token usage in the shared trial ledger.
        If the assistant turn contains tool calls:
            Execute concurrent-safe read tool batches in parallel and mutating tool calls sequentially, shaping oversized outputs into bounded inline previews with artifact handles.
            Continue the build loop.
        Otherwise:
            Leave the primary build loop for pre-stop verification.

    # Audit the candidate artifact with deterministic checks plus a single fresh-context critic call, then repair inside the warm builder prefix using the reserved budget slice.
    Set the repair round counter to zero.
    While the repair round counter is less than two and the reserved verification budget remains unspent:
        Run Tier 1 deterministic checks covering git diff presence, untracked scratch-file hygiene, syntax compilation, targeted local tests when runnable, and worst-case input timing on algorithmic tasks.
        If Tier 1 deterministic checks fail:
            Build a repair directive from the exact deterministic failure output.
        Otherwise:
            Invoke the single-call tool-less completion critic with only the verbatim task text, the git diff summary and patch, and the deterministic check output.
            If the completion critic marks the submission as complete with zero missing callers, zero unrequested spec deviations, and zero leftover scratch files:
                Stop with a verified-complete terminal reason.
            Build a repair directive from the completion critic's missing callers, spec deviations, and next action.

        Increment the repair round counter.
        Append the repair directive to the warm builder memory and run up to six focused repair turns inside the reserved verification budget.

    # Clean up any stray scratch files if budget ran out during repair so the final diff stays merge-clean.
    Remove any untracked temporary probe files tracked only by the harness scratch manifest.
    Stop with a budget-bounded best-artifact terminal reason.
```

---

## 5. Expected Gain Map on `SAGE-50-V1`

| Hotfix V5 Change Slice | Primary Failure Pool Addressed | Conservative Pooled AP Lift | Primary-Model (`qwen4-35b-a3b`) Impact | Cost & Latency Effect |
|---|---|---|---|---|
| **Frozen tool prefix + delete `draft_gate` hiding + cross-file closure & scratch hygiene** | `18` multi-file tasks (`locR` `0.45 -> ~0.72`, `22` junk-file trials, `terminal_bench` mirror trap) | **`+2.5` to `+4.0` AP** | Closes `-4.5` AP gap to `codex` (`43.2`) and `-3.5` AP gap to `pi` (`42.2`) on `swev`/`swep` | Cache hit `80% -> 90%+`; `-25%` prompt cost |
| **Single `0.96` token margin (`960k` vs `828k`) + `12%` reserved token/wall repair slice** | `65` premature `828k` stops + `112/187` (`59.9%`) `0.0 s` dead repairs | **`+1.5` to `+2.5` AP** | Recovers `qwen4` `800k-860k` cutoffs (`sage_swev_001`, `009`, `010`, `011`, `swep_007`) | Converts dead verifier cycles into real warm repairs |
| **`150 s` stall guard + Turn-1 bounded step sizing + no math reasoning downgrade** | `378` aborted `45 s` calls (`108` trials) + `scicode` derivation losses | **`+1.0` to `+2.0` AP** | Eliminates `39` aborted calls on `qwen4` (`1,426 s` saved) and `183` on `qwen3.8` | Completion tokens `51.5k -> ~18k`; wall `310 s -> ~180 s`; spend `-40%` |
| **Env-aware deterministic gate + 1-call Completion Critic + spec-literal rules** | `bigcodebench_hard` (`44% -> ~55%`), `livecodebench` TLEs, `56%` false-green verifier, `partial` bug, `400 s` `build_ext` loops | **`+1.5` to `+2.5` AP** | Lifts `qwen4` judge quality (`41.9 -> ~49+`) and catches `sage_lcb_008` / `bcb` edge misses | Saves `~90 s` per trial of cold LLM verifier overhead |

---

## 6. Hotfix V5b (`v0.7.0`) Forensic Refinements and Certified `SAGE-50-V1` Results

Post-V5a (`hfx-v5a`) trace audits uncovered five subtle execution-physics leaks that `Hotfix V5b` (`v0.7.0`, `hfx-v5b`) resolves directly inside `packages/hotfix-harness/`:

1. **Byte-Immutable Zone 1 + Zone 3 Prefix Compilation & Sticky Replica Affinity (`mmu/compiler.py`, `mmu/epoch.py`, `llm_factory.py`)**: Online `TokenCalibrator.observe()` EMA updates after each response previously shifted `_truncate_to_token_cap` on `messages[0]` (`_build_zone1_system`) by 5-40 characters per turn on 11-tool `Builder` runs, invalidating provider KV caches right after tool schemas (`~2,176` tokens), while `_project_zone3_messages` retroactively toggled assistant `reasoning` fields whenever a mid-run user nudge entered `MEMORY`. `V5b` freezes `_mmu_zone1_frozen` on Turn 1, strips historical `reasoning` uniformly across Zone 3, keeps `_mmu_zone2_frozen` pinned across epoch rollovers, and binds a sticky `user` replica-routing key (`hfx-<sha12>:<agent_id>`) with automatic HTTP-400 strip fallback.
2. **Streaming Generator Supervision Inside `ResilientTimeoutLLM` (`llm_factory.py`, `roles/mmu_agent.py`)**: Drains `--mode json` streaming generators inside `_run_with_deadline` via `on_stream_event` so streaming model calls enforce asymmetric `75 s` pre-draft / `150 s` post-draft ceilings and 7-attempt exponential backoff on upstream `429`/`502`/`503` burst limits.
3. **Non-Mutating Executor Draft Gate & Shell Recon / Host-Pip Guards (`roles/draft_gate.py`, `tools/bash_scoped.py`)**: Intercepts pre-draft read spirals at `>= 14` read-only turns or `>= min(240k, 0.28 * stage_token_limit)` tokens via `DRAFT_GATE_LOCKED` (keeping `self._frozen_tool_schemas` 100% byte-frozen, ignoring scratch filenames in `has_draft()`, and unlocking immediately upon the first real edit), redirects 3+ consecutive `sed`/`grep` shell recon pipelines to parallel structured tools, and blocks host `pip install` / `.hotfix/` metadata probes in benchmark workspaces.
4. **Bounded Hop-1 `Scout` Pre-Localization & PLY Artifact Sweep (`roles/strategist.py`, `roles/specialists.py`)**: Dispatches a `<= 5`-turn (`<= 60 s`, `<= 80k` token) `Scout` pre-localization pass on mutating tasks in `> 25`-file repositories to hydrate `file:start-end` pointers into `Builder`'s Zone 2, detects missing host imports/services in `probe_workspace_environment`, and sweeps unreferenced PLY `parser.out` / `parsetab.py` / `lextab.py` artifacts.
5. **2-Turn Executable Completion Critic & `14%` Eval Verify Share (`roles/strategist.py`, `config.py`)**: Equips `run_completion_critic` (`max_iterations = 2`) with a single inline `run_checks` probe in `$TMPDIR` when budget (`>= 75 s`, `>= 70k` tokens) and host imports permit, reserves `14%` of trial tokens (`+18k` critic reserve) for verification and warm repair, and enforces incremental substep persistence in `builder` prompts.

```python
# HOTFIX V5B IMMUTABLE FOUR-ZONE COMPILATION AND SCOUT-HYDRATED BUILD

Define "run_hotfix_v5b_build", given [workspace, task_contract, remaining_wall, remaining_tokens]:
    Where workspace is the isolated repository directory for the current task.
    Where task_contract is the validated seven-part task specification.

    # Localize cross-file edit targets once in large repositories before starting the builder prefix.
    Probe the workspace file count, host import health, and external service requirements.
    If the repository tracks more than twenty-five files and budget headroom permits:
        Run a bounded five-turn scout pass using parallel structured search tools.
        Hydrate the scout's file-and-line pointers into the builder's Zone 2 contract.

    # Keep Zone 1, Zone 2, and historical Zone 3 wire bytes strictly invariant across every turn.
    Freeze the Zone 1 system prompt and sorted tool schemas on turn one regardless of later token-calibrator updates.
    Bind a deterministic sticky user routing key to the model client for replica KV-cache affinity.
    While the builder stage clock has wall and token headroom:
        Stream the next model turn inside the deadline supervisor with seventy-five-second pre-draft and one-hundred-fifty-second post-draft ceilings.
        If the builder exceeds fourteen pre-draft read turns or two-hundred-forty-thousand tokens without a real edit:
            Block further read-only tool executions at the executor boundary until the first real edit lands.
        Execute tool calls and append results without mutating any prior Zone 3 message fields.

    # Run Tier 1 checks plus the bounded two-turn executable completion critic and sweep build artifacts.
    Sweep any untracked scratch or parser-table artifacts from the workspace tree.
    Run Tier 1 syntax checks followed by the two-turn executable completion critic with reserved repair tokens.
    Stop with a verified-complete or budget-bounded best-artifact terminal reason.
```

On the certified 50-task `SAGE-50-V1` suite (`qwen/qwen4-35b-a3b` pinned to `primeintellect/fp8`, judged `50/50` by `anthropic/claude-sonnet-5.5`), `hfx-v5b` (`v0.7.0`) lifted prompt KV-cache hit rate from **`63.5%` (`15` cliff tasks `<50%`) to `81.8%` (`3` cliff tasks)**, cut billed candidate spend by **`-24.3%` (`$0.9063 -> $0.6863`)**, reduced empty-diff (`no-artifact`) stalls by **`-80%` (`5/50 -> 1/50`, `49/50 = 98%` artifact delivery - #1 of all 9 harnesses)**, raised **Mean Deterministic Score `52.16 -> 56.45` (`+4.29`, `docker_45` `+8.17`)**, raised **Static Craft `76.62 -> 81.36` (`+4.74`, #1 overall)**, raised **Mean Excellence `37.61 -> 39.67` (`+2.06`, `swe_bench_pro` `32.89 -> 42.85`)**, raised **Mean Economy `29.64 -> 30.65` (`+1.01`)**, and climbed from **`#5` (`44.1` Judge AP) to `#3` (`44.9` Judge AP)** across all 9 `qwen/qwen4-35b-a3b` harnesses while flipping `sage_swev_007`, `sage_swev_009`, `sage_swep_005`, and `sage_scicode_006` from `FAIL` to `PASS`.

