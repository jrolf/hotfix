# Hotfix V7c (`HFX-V7C` / `hfx-v7c`) Master Plan: Scope Before Search and the Acceleration Check

Status: active engineering master plan (2026-12-15). Base: `HFX-V7A` (`hfx-v7a`, branch `v7a`, `0.14.0`). Target: **`HFX-V7C`** (slug `hfx-v7c`). The package version stays `0.14.0` on the `v7c` branch and is bumped when `v7c` merges into `develop`, because `develop` already carries `0.14.1`-`0.14.6`. V5 execution physics still bind: [HOTFIX_V5C_MASTER_PLAN.md](HOTFIX_V5C_MASTER_PLAN.md), [HOTFIX_V5D_MASTER_PLAN.md](HOTFIX_V5D_MASTER_PLAN.md), [SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md), and [HOTFIX_V7A_MASTER_PLAN.md](HOTFIX_V7A_MASTER_PLAN.md).

## 1. Mandate

V7c is a sibling of V7b, not its successor. Both fork from the V7A code. V7b refines the eval path (critic, output ceilings, shell-guard friction); V7c builds two judgments into the harness itself:

1. **Scope before search ("survey, prune, target").** Before an agent searches a large or unfamiliar tree, it should know the shape of that tree: which children are big, which are vendored clones, caches, or sync folders, and which the person asked it to stay out of. Then it should search narrowly. A person watching a good engineer sees `ls` of the top level, a glance at sizes, and a targeted `grep` inside the one folder that matters, never `grep -rn` from `$HOME`.
2. **The acceleration check.** At every planning point, the strategist and every specialist should ask whether a sharper specification, better delegation, or a decomposition into three to five non-overlapping pieces would let the work run faster in parallel.

The forensic basis is the V7A command and delegation audits (`V7A_COMMAND_AND_DELEGATION_ADOPTION.md` and `V7A_COMMAND_EFFICIENCY_VS_V5A.md` in the eval vault). Their governing lesson is **compile, do not exhort**: structure the harness owns (lane routing, a shell-less scout, native `grep`, refusal codes) was adopted on every model, while behavior that lived only in prompt guidance was mostly ignored by the pinned `qwen4-35b-a3b`:

- 219 of 254 `grep` calls were content mode; `fixed_strings` was set 0 times.
- `ast_search` was called 2 times and `repo_map` 0 times.
- Only 14% of turns batched more than one call.
- The builder searched again on 19 of 22 scouted tasks.
- 5 of 22 scout handoffs were the empty line `Completed scout task T1_scout.`
- The scout ran a median of about 12 calls.
- 89 `PROTECTED_TEST_DENIED` refusals, often followed by a retry of the same idea.
- The post-success probe loop on `sage_bcb_011` grew from 6 calls to 18.
- The Terminal-Bench scout was skipped as `container_small_workspace`; that tier scored 1 pass in 44 trials.
- The disjoint-cluster parallel builder route fired rarely in 550 trials and never converted into a pass.

So **every desired behavior gets a mechanism first; the prompt is the second layer.** Parallelism in particular becomes a harness decision.

### One behavior in both profiles

Eval and interactive sessions differ only in identity and persona. Every new V7c mechanism is profile-agnostic, and every new prompt sentence is identical in `strategist.md` (eval) and `strategist_interactive.md`. Existing V7A eval-only enforcement (the executor draft gate, the recon governor, call ceilings, and the stage clock) stays as it is; V7b Phase 1 showed those gates are load-bearing (turning them off dropped passes from 32 to 22). Section 5 lists every remaining profile difference.

## 2. Engineering Specification

All harness paths below are relative to `packages/hotfix-harness/src/hotfix_harness/`. Every threshold lives in `config.py` `DEFAULT_CONFIG` with a default; nothing machine-specific enters tracked files.

### Part A - Scope Before Search

#### A1 - Smart search defaults (`tools/search.py`)

- `find` gains `max_depth`. When `rg` is available it lists files with `rg --files` (which honors `.gitignore`, `.ignore`, and hidden-file rules) and filters by glob; otherwise a bounded `os.walk` does the same work. Both paths prune `SKIP_DIRS`, harness metadata, home-folder traps, and excluded paths (A4). Nested git repositories are pruned only when the search root is the home folder, where they are unrelated projects; inside a scoped workspace (for example a folder that holds several repos) they are the work itself and stay searchable, and the `ls` survey tags them so the agent can prune deliberately. Both stop at `find_wall_seconds` (default `10`) and return the partial list with a note that says so.
- `grep` sets `fixed_strings` automatically when the pattern contains no regex metacharacter. A pattern with no metacharacter matches exactly the same lines either way, so this is a pure speed and safety change with no behavior change.
- `grep` in `content` mode against a directory with no `file_glob` first runs a cheap count pass. When more than `grep_broad_file_threshold` files (default `20`) match, it returns the per-file and per-directory counts instead of a truncated wall of content lines, plus the exact narrowing call to make next.

#### A2 - Survey mode (`tools/search.py`, `ls`)

- `ls(path, depth=1, survey=false)`. With `survey=true`, each child directory reports its file count and total size, and is tagged `vendored clone` (contains its own `.git`), `dependency cache` (`node_modules`, `.venv`, `site-packages`, ...), `sync folder` (Dropbox, iCloud, OneDrive, Google Drive), or `large` (above `survey_large_file_count`). `depth=2` repeats the same summary one level down. The walk is bounded by `survey_wall_seconds` (default `6`) and a per-child file cap so a survey of `$HOME` returns in seconds.
- When `survey` is omitted, a scout or researcher listing the workspace root gets the survey anyway, because that first look is when scope matters (the first weak-model playtest showed a scout opening with a plain `ls`). An explicit `survey=false`, a subfolder, or a mutating role keeps the plain listing.

#### A3 - Results that teach

- When `find` or `grep` overflows its cap, it appends a per-directory distribution of the matches and the narrowing call to make next (`path=...`, `file_glob=...`, or `mode='count'`).

#### A4 - Enforced exclusions (`roles/contracts.py`, `tools/common.py`, `roles/gateway.py`)

- Task contracts accept an optional `exclude_paths` list. The gateway keeps a session-level exclusion set: every `exclude_paths` seen on any contract in the session joins it, and every later contract (and the Depth 0 tool context) inherits the whole set. Once the person says "stay out of X" and the strategist records it, no agent in the session can reach X.
- The harness also reads exclusions from the person's words, so it does not depend on the strategist remembering: at turn start, `exclusions_from_text` (`roles/strategist.py`) matches unambiguous stay-away phrasing ("stay out of X", "keep out of X", "don't look in X", "never search in X") and records each named folder that exists under the workspace. "Exclude", "ignore", "skip", and "avoid" are deliberately not matched, because task text uses them about outputs ("exclude tests from the coverage report"), and excluding a folder the builder needs would break the task.
- `resolve_workspace_path` gains an `exclude_paths` argument and raises `ToolError` with code `EXCLUDED_PATH` when the resolved target falls inside an excluded root. Read and search tools pass `runtime_ctx["exclude_paths"]`; the walkers in A1 and A2 prune excluded roots instead of failing; `bash_scoped` refuses a command that names an excluded path.

#### A5 - Prompt doctrine (secondary layer)

- `prompt/skills_builtin/filesystem-recon/SKILL.md` is rewritten as survey-prune-target, with an API-key hunt across a home folder as the worked example.

### Part B - The Acceleration Check

```python
# THE ACCELERATION CHECK
Define "acceleration check", given [work, elapsed_so_far]:
    Where work is the remaining task as the agent currently understands it.
    Ask whether a sharper specification would let a specialist work without exploring.
    Ask whether the work splits into three to five pieces with non-overlapping scope.
    For each candidate piece:
        Confirm it can run from a standalone contract with its own acceptance checks.
        Confirm its read area or write paths do not overlap any other piece.
    If at least two pieces are independent:
        Dispatch them together in one wave with expected durations.
        Tell the person the waves and the estimates in one line.
        Stop with a parallel-plan reason.
    If the work is one inseparable piece:
        Proceed serially and note why splitting would not help.
        Stop with a serial-by-necessity reason.
```

The harness carries it as well as the prompt:

- **B1 - Split mixed waves** (`roles/gateway.py` `dispatch_contracts`). Today a batch that mixes read-only and mutating contracts runs entirely in sequence. V7c keeps the batch order but runs each contiguous run of read-only contracts as one parallel sub-wave, and each mutating contract alone at its position. A verifier listed after a builder still runs after it.
- **B2 - Auto-split broad recon** (`roles/gateway.py`, `roles/strategist.py`). A single scout contract with no evidence pointers whose objective names two or more distinct top-level source areas (from the `repo_map` clusters) is split into one area scout per named area, run in parallel, and merged into one envelope. A scout whose objective names one area or none is left alone, so single-target SWE localization is unchanged.
- **B3 - A structured `waves` field** on both `delegate_task` tools. `waves` is a list of task-id lists. The dispatcher runs the waves in order (each wave through the B1 splitter) and stamps every contract in wave `k` with `depends_on` naming the task ids of the earlier waves. Because ordering alone carries no information, each later contract also receives the earlier waves' evidence pointers (merged into `evidence_pointers`, capped at 8, so the specialist loop pre-reads them) and a short labeled summary of each earlier result appended to its objective. Contracts not named in any wave run in a final wave. When several `delegate_task` calls coalesce in one turn, their wave plans merge by position. The B2 split also applies to the Lane B pre-localization scout, which goes through the same `_run_one` path.
- **B4 - Missed-parallelism note** (`roles/mmu_agent.py`). When an agent issues two consecutive `delegate_task` turns that each dispatch exactly one read-only contract, it receives one Zone 4 note stating what the serial order cost in seconds.
- **B5 - Structural sizing** (`roles/strategist.py`). Lane T scout routing also counts non-test source modules in the workspace (including `container_workdir/`, skipping test files and dependency caches, bounded at 50). A container with more tracked files than `scout_preloc_min_files`, or with at least `scout_preloc_min_source_modules` source modules (default `3`), gets the scout. `hotfix_route_decision` records `source_module_count`.
- **Prompt layer.** The acceleration check above is added in identical wording to `strategist.md`, `strategist_interactive.md`, and the shared specialist prompts (`scout`, `researcher`, `architect`, `builder`, `debugger`).

### Part C - Stop Paying for Work That Produces Nothing

- **C1 - Handoffs that stick** (`roles/gateway.py`, `roles/specialists.py`).
  - A scout whose verdict carries no spans, no evidence, and only a generic summary gets one cheap warm re-ask (`handoff_reask_max_iterations`, default `2`) asking for the JSON map from what it already read. The event `hotfix_handoff_reask` records it.
  - The cited spans are already pre-read into the consumer's first message by `_hydrate_evidence_pointers`. V7c raises that budget (`zone2_evidence_cap_tokens`, `2500` to `3500`) and labels the block as already read, with the instruction to edit inside the spans rather than search for them again.
- **C2 - Per-turn search memo** (`roles/mmu_agent.py`). A turn-scoped memo shared by every agent of the turn answers an exact repeat of a `grep`, `find`, `ls`, `ast_search`, `repo_map`, or `read_slice` call instantly, prefixed with who ran it first. Any edit or write clears the memo, so a stale answer is never served. The event `hotfix_search_memo_hit` records each hit.
- **C3 - Stop rules** (`roles/mmu_agent.py`).
  - Scout saturation: after `scout_saturation_calls` (default `4`) consecutive calls that surfaced no new file path, a scout or researcher receives one close notice telling it to return its map now.
  - Post-green fuse: once a passing executable check follows the last edit, a builder or debugger that makes `post_green_fuse_calls` (default `3`) further non-mutating calls receives one notice telling it to write its final summary.
- **C4 - Refuse with a replacement** (`roles/mmu_agent.py`, `tools/bash_scoped.py`).
  - Every refusal names the exact alternative. `PROTECTED_TEST_DENIED` names the scratch-copy route; `LEASE_DENIED` names the widening route.
  - The same refusal code on the same target twice in one agent escalates with a closed-route notice and a `hotfix_refusal_repeat` event.
  - The audited false positive is fixed: a command that names the agent's own workspace by absolute path is masked to `.` before the host-benchmark scan, so listing your own folder is never treated as a scan of the host.

### Part D - Parallel Builders, Tempered by the Evidence

Architect-locked parallel builders stay an experiment behind `enable_architect_locked_parallel_builders` (default `False`). When on, Lane C runs one architect pass that locks the shared interfaces, attaches those decisions as `locked_contracts` to every cluster contract, and dispatches the clusters as `worktree_parallel`. If the architect returns no lock, Lane C falls back to the V7A sequential order. Every Lane C run emits `hotfix_lane_c_complete` with its concurrency, cluster count, wall seconds, and whether every run succeeded, which is the evidence the promotion decision needs; the lock itself emits `hotfix_architect_lock`. It is promoted only on a measured wall-time win with no loss of passes. The acceleration opportunity V7c pursues by default is in recon, research, and verification.

### Measurement

`hotfix_adoption_metrics` is emitted once per agent at close with: parallelism ratio (multi-call turns over tool turns), duplicate-search count (memo hits), search calls, empty-handoff flag, refusals and refusal retries, broad-search count (counts-first fallbacks and overflows), and calls before first edit. `roles/adoption.py` `summarize_adoption_metrics(events)` folds any event list into one row per model with the six rates (duplicate-search and broad-search rates over grep and find calls, refusal-retry rate over tagged refusals, empty-handoff rate over runs, median calls before first edit). The playtest fact sheet prints one sentence per model from it, and the certification readout uses the same function on the trial event logs. The playtest scenarios (`packages/hotfix-coder/playtests/scenarios/v7c_*.json`, host worlds so they run the working-tree harness) are multi-area research (a scout wave of three or more), a scoped key hunt with exclusions (survey first, no excluded path touched, under 60 s), and a scouted fix (the first builder action is an edit or a read of a pre-read span).

### Playtest results (S7)

Batches `v7c_weak` (`qwen/qwen4-35b-a3b`, the pinned eval model) and `v7c_strong` (`deepseek/deepseek-v4.1-flash-1017`, the repo's default live playtest model) ran the three host scenarios with a scripted person. Debriefs are under `HOTFIX/playtest-vault/debriefs/v7c_weak/` and `v7c_strong/`; raw events under `HOTFIX/cache/playtests/`.

| Scenario | Weak model | Strong model |
| --- | --- | --- |
| Multi-area research | Pass: one `delegate_task` with three parallel scouts, each opening with `ls(survey=true)`; 19 s; memo hits on repeated greps. | Answered in 9 s from eight Depth 0 `read_slice` calls in one turn, with no scout wave. Fast and correct, but not the wave the scenario names. |
| Scoped key hunt | Exclusion recorded from the person's words at turn start; `private/` never touched; 24 s. The scout opened with a plain `ls`, not a survey (fixed afterwards: a read-only role's root `ls` now surveys by default). | Pass: survey first, exclusion recorded from words and contract, `private/` never touched, 31 s. Exposed glob spellings in `exclude_paths` (`private/**`, `*.pyc`), now normalized. |
| Scouted fix | Pass: tests green in 45 s; the builder's first read was answered by the memo from the Strategist's pre-read, then it edited. | First run died at 2.6 s on a stray `web_search` that opened the missing-key modal. Rerun passed: the builder's four opening reads were all memo hits, then the edit; the post-green fuse fired. |

Two findings sit outside V7c's scope and are recorded for the next version rather than fixed here: (1) the V7A verify pipeline ran an acceptance check written as prose ("python -m unittest ... passes with all tests green") as a shell command, failed, and spent most of the strong rerun's 116 s in debugger repairs; (2) in the weak scouted fix the acceptance author re-read all seven fixture files with no memo hits, after the Strategist and builder had read them; whether the clean-room acceptance and critic stages should see the turn memo is an open question.

### Merge into develop and the Neo V7 port

The merge into `develop` (branch `v7c-into-develop`) resolved toward `develop` wherever V7B and V7C fixed the same thing: V7B's `_mask_own_paths` replaces the V7C copy of the own-workspace mask, `EXTERNAL_READ_PREFIXES` (which adds `@studio`) replaces the hardcoded prefix tuples in the V7C search code, and the V7C skill text lives in `develop`'s renamed `filesystem-recon` folder. Additive changes were kept side by side: live steering's `running_runs` and the V7C session exclusions both initialize in `AdmissionGateway.__init__`, and the empty-handoff re-ask runs after the running-run cleanup.

The Neo V7 port adds one harness event pair and three bridge mappings:

- `hotfix_parallel_open {group, count, task_ids, parent_run_id}` and `hotfix_parallel_close {group}` bracket every segment the gateway really runs in parallel (the read-only fanout and worktree builders). Interfaces draw parallel groups from these alone.
- `hotfix_wave_start` renders as a `Wave N of M` notice.
- The per-lane V7C events (memo hit, handoff re-ask, scout saturation, post-green fuse, repeated refusal) render as lane steps.

Expected wave durations are not shown: nothing in the harness estimates a wave's duration yet, and a guessed number would break the same truthfulness the group labels now keep.

## 3. Slices and Gates

| Slice | Scope | Gate |
| --- | --- | --- |
| **S0** | Branch `v7c` from `v7a`, worktree folder, `HFX-V7C` identity, this plan, docs index, time-discipline doc sections. | Harness suite at the V7A baseline (two known `rich`-import failures). |
| **S1** | A1-A3 search defaults, survey mode, teaching overflow (`tests/test_v7c_search.py`). | Full harness suite green apart from the baseline. |
| **S2** | C1 handoffs, C2 memo, C3 stop rules (`tests/test_v7c_closing.py`). | Same. |
| **S3** | C4 refusals with replacements and the own-path mask (`tests/test_v7c_refusals.py`). | Same. |
| **S4** | B1 split waves, B2 recon auto-split, B3 `waves`, B4 note, B5 sizing (`tests/test_v7c_parallelism.py`). | Same. |
| **S5** | A5 and the acceleration-check prompt text in both profiles. | Prompt-parity test: the acceleration block is byte-identical across both strategist prompts. |
| **S6** | A4 exclusions (`tests/test_v7c_exclusions.py`). | Same. |
| **S7** | Adoption metrics and the three playtests. | Playtests pass on the weakest certified model and a strong one. |
| **S8** | Forge `hotfix-v7c`, `hfx-v7c` adapter in sage-bench, certification against `hfx-v7a` on `SAGE-50-V1` under the eval protocol, `V7C_CERTIFICATION_READOUT.md`. | No SWE regression per model against V7A, total passes at or above V7A, lower median wall time per trial. |
| **S9** | Part D experiment behind its flag. | Default off; flag-on unit test. |
| **S10** | PR `v7c` into `develop`; reconcile with V7B and `0.14.1`-`0.14.6`; port Neo V7 UI items. | Both suites green on the merge branch. |

## 4. Physics That Still Bind

- Zone 1 tool schemas stay byte-frozen within a run. New tool parameters change the schema between versions, never within a run.
- The executor draft gate and the recon governor stay on.
- V5c W-principle: rewrite or redirect in the same turn where possible, because a refusal costs a turn. C4 extends it.
- No default parallel builders. Delegation depth stays capped at 2.
- Lanes A, B, C, and T keep their meaning; B5 only changes how Lane T decides whether to scout.

## 5. Divergence Inventory (eval vs interactive)

| Difference | Where | Justified? |
| --- | --- | --- |
| Identity and persona (`strategist.md` vs `strategist_interactive.md` framing) | prompts | Yes - the intended difference. |
| Executor draft gate, recon governor, call ceilings, stage clock | `eval_enforced(config)` | Yes - load-bearing under budget (V7b Phase 1). |
| Shared trial token ledger | `strategist.py` | Yes - eval budgets are per trial. |
| Depth 0 direct tools (`read_slice`, `web_search`, `web_fetch`, `mcp_call`) | interactive strategist | Open - candidate to unify in a later version. |
| One-time batching reminder | `mmu_agent.py` (eval or flag) | Open - candidate to unify. |
| Scratchpad rewrite after a turn | `strategist.py` (non-eval) | Yes - eval trials are single-shot. |

Every V7c mechanism in section 2 is absent from this table by design.

## 6. Deferred

- Unifying the Depth 0 direct tools and the batching reminder across profiles.
- Seeding the search memo from scout spans (a builder `grep` that lands inside a pre-read span answered as "already located"). C1's pre-read covers the main case; seeding needs result-level containment that is not yet safe.
- Reconciling V7B and V7C on `develop`, decided at the S10 merge.
