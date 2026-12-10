# Hotfix V5c (`hfx-v5c`) Master Plan

Status: Slice 7 primary-model certification complete for harness `hfx-v5c` on suite `SAGE-50-V1` / window `sage50_v2` / model `qwen/qwen4-35b-a3b` (AP 41.75, 17/50 strict pass, 50/50 artifacts). Base build: V5b (`0.7.0`). Active build: V5c (`0.8.0`, branch `v5c`). Predecessor plan: [HOTFIX_V5_MASTER_PLAN.md](HOTFIX_V5_MASTER_PLAN.md). Physics reference: [SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md). Recon standard: [FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md](FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md).

## 1. Bottom line

V5a scored Judge-mean AP 44.1 (`ap_score` 40.08) with 17 of 50 strict passes by running one builder per task. V5b kept that shape and added controls around the builder: a scout in front of it on large repositories, a shell recon governor, a draft gate, a critic that can execute one probe, and a prefix-stable prompt. On the repaired, single-build 50-task V5b cell (`sage50_v2_hfx-v5b_qwen4_35b_a3b`, after rerunning the 6 carried rows plus `sage_scicode_008`), V5b scored Judge-mean AP 45.1 (`ap_score` 39.86, Excellence 39.70 vs 37.61, Artifacts 49/50 vs 45/50) with 16 of 50 strict passes, lifting prompt cache hit rate from 63.5% to 81.7% and cutting spend from $0.91 to $0.68 ($0.042 per pass vs $0.053).

V5c should make three changes of substance and a set of repairs.

1. Treat tokens, not wall time, as the binding budget, and spend them on edits. In V5a, 19 of 50 trials ended at the build-stage token cap, and on repository tasks 41% of all tokens were spent before the first edit. A scout whose context is thrown away is the cheapest way to buy that share back, which makes delegation an economy measure and not only a quality one.
2. Make verification carry information. The V5a critic said "passed" on 14 trials that failed and 8 that passed, so its green light predicted a pass 36% of the time against a 34% base rate. The V5b critic is better only when it says "failed" (3 of 3 correct) and its repairs converted none of those three.
3. Freeze the build and close the sandbox. Neither V5a nor V5b was committed, the V5b cell was assembled across four launches while harness source was being edited, and one V5b trial downloaded the SciCode dataset into `/tmp` looking for its own tests.

The repairs are specific defects in V5b mechanisms, listed in section 3, each small.

What V5c should not do is add roles, add depth, or push parallel builders by default. The evidence does not ask for any of those.

## 2. Evidence base and its limits

| Source | Coverage | Used for |
|---|---|---|
| `sage50_v2_hfx-v5a_qwen4_35b_a3b` trial diagnostics and reports (`hfx-v5a.md`, `COMMAND_EFFICIENCY_AUDIT.md`, `DELEGATION_AND_DECOMPOSITION_AUDIT.md`) | 50 of 50 tasks, complete | Baseline behavior, token physics, failure taxonomy |
| `sage50_v2_hfx-v5b_qwen4_35b_a3b` repaired single-build cell (`results.jsonl`, `trial_diagnostics.jsonl`, `hfx-v5b.md`) | 50 of 50 tasks, complete (6 carried rows + `sage_scicode_008` rerun on final V5b build; 0 answer-key flags) | Full V5b readout: scout stages, pointer recall, pre-edit token share, critic behavior, and V5c baseline |
| V5b preflight console lines for `sage_swev_007` | 2 runs, traces not retained | Early repository-tier confirmation |
| V5b working tree and `tests/test_v5b_forensic_fixes.py` | Full | What V5b changed |

Two historical notes apply to everything below.

First, Slice 0 repaired `sage50_v2_hfx-v5b_qwen4_35b_a3b` on the untouched final V5b build (rerunning `sage_scicode_002`, `sage_scicode_004`, `sage_scicode_005`, `sage_scicode_006`, `sage_bcb_001`, `sage_bcb_009`, and `sage_scicode_008`) and completed the full 50-task readout. All previously unmeasured rows in section 3 and section 8 now carry exact 50-task measurements.

Second, V5a and V5b were not separated by version control prior to Slice 1. Slice 1 commits V5b cleanly as it ran and branches V5c from it, launching all V5c evaluations from an immutable Version Forge snapshot.

Two statements in the V5a audits were wrong and have been corrected in place. They said the recon governor and scout pre-localization existed in V5a and failed to fire. Both are V5b additions. The measured counts in those audits are unaffected.

## 3. What V5b changed, and what the full 50-task readout shows

| V5b mechanism | Status on full 50-task cell | Detail |
|---|---|---|
| Prefix-immutable Zone 3, frozen Zone 2, sticky routing | Confirmed win | Cache hit rate across all 50 tasks rose from 63.5% to 81.7%, cutting cell spend from $0.91 to $0.68 ($0.042/pass vs $0.053/pass). |
| Output cap 10,240 and reasoning stripped from history | Confirmed win | Total tokens stayed flat (24.11M to 24.42M across 50 tasks) while shipping 49/50 artifacts (up from 45/50) and reducing cap-bound trials (>=850k tokens) from 19 to 16 (Docker 16 to 12). |
| Executable Completion Critic (`run_checks`, 2 turns) | Partly working, with defects | 50 probe calls across 50 tasks, 12 failed (location guesses like `cd /home/casey/projects/workspace`, `find ~ /workspace`, `cd /tmp; go build ./config/`, and temp-file mutation refusals in `/tmp`). First critic verdicts: 22 `passed`, 9 `failed`, 15 `partial` (12 lost verdicts with empty defects). Final green critic predicted a strict pass 34.6% of the time (9/26) against a 32.0% base rate. |
| Warm repair after a critic failure | Partial conversions | 13 repair stages triggered across 50 tasks, converting 3 into strict passes (23.1%), while `sage_bcb_010` regressed from 4/5 targets in V5a to 2/5. |
| Metadata probe refusal (`.hotfix`, `.tfc`, `.sage_baseline_tests.json`) | Works, still costs turns | Attempted 30 times across 50 tasks (down from 39 in V5a; 10 on Docker). Hiding the files from native search tools in V5c removes the lure. |
| Shell recon governor (`RECON_REDIRECT`) | Measured: cut `bash_scoped` share to 48.7%, blind spot remains | `bash_scoped` share fell from 70.4% to 48.7% (775/1,591 calls; 48.5% on Docker), with 122 failed/redirected shell recon calls, while 47 unscoped recursive shell greps (`2>/dev/null | head`) still bypassed the `>` check. |
| Scout pre-localization on workspaces over 25 tracked files | Measured: 22/26 Docker, strong when map completes, truncated at `max_iters=5` | Fired on all 22 SWE-bench tasks (skipped 4 Terminal-Bench tasks with `<=25` host mirror files and no skip event). Only 8/22 scouts emitted a structured map before hitting `max_iters=5`; on those 8 tasks, pointer recall on edited files was high and strict pass rate hit **62.5% (5/8)** at 574k mean tokens, versus **28.6% (4/14)** at 724k mean tokens when the scout hit its 5-iteration ceiling without emitting pointers. Builder `allowed_paths` remained `["**"]` on all 22. Single scout does not miss callers when it finishes; it needs a guaranteed final map synthesis turn rather than a multi-scout wave. |
| Executor draft gate (`DRAFT_GATE_LOCKED`) & pre-edit token share | Measured: Docker pre-edit token share cut from 41% to 22.2% | Pre-edit token share dropped to **19.3%** across all 50 tasks and **22.2%** on the 26 Docker tasks (down from 41% in V5a), shipping 49/50 artifacts. Exact `DRAFT_GATE_LOCKED` vs `RECON_REDIRECT` breakdown requires W8 error-code telemetry. |
| Turn count & parallel tool batching | Improved on Docker, still below target | 1,406 total turns (vs 1,300 in V5a, +50 critic probe turns). Multi-call tool turns rose from 8.3% to **15.9%** overall (208/1,309 tool turns) and **20.3%** on Docker (188/925). |

One preflight data point is encouraging and should not be over-read: `sage_swev_007` ended V5a at 856k tokens with zero edits, and passed twice under V5b, at 836k tokens and then at 329k tokens.

## 4. Findings carried into V5c

Each finding is numbered so that the workstreams in section 6 can cite it.

**F1. The build-stage token cap is the wall most hard trials hit.** 19 of 50 V5a trials ended above 850k of the 1M budget (16 of 26 Docker trials, 3 SciCode). Strict pass rate was 5 of 19 on those and 12 of 31 on the rest. Prompt size grows by roughly 700 tokens a turn and every turn resends the prefix, so the spend is driven by turn count times context size. Cached tokens count against this budget in full, so V5b's cache gains lower cost and latency and do not move this wall.

**F2. On repository tasks, two fifths of the budget is gone before the first edit.** Tokens before the first workspace edit: SWE-bench Verified 40%, SWE-bench Pro 44%, Terminal-Bench 40%, against 9% to 19% on the local tier. That is 7.66M of 18.50M Docker-tier tokens, about 295k per trial. The median repository trial takes 13 turns to reach its first edit.

**F3. The builder searches through the shell, serially and unscoped.** 70.4% of V5a tool calls were `bash_scoped`. There were 135 recursive greps, 27 of them scoped by file type, and zero uses of `ast_search`, `repo_map`, `rg`, `fd`, or `ast-grep`. 91.7% of tool turns carried one call. 314 commands opened with a no-op `cd` to the current directory, which also pushed the useful flags past the 180-character trace clip.

**F4. No trial has ever had a second agent do part of the work.** V5a: 50 builders at hop 1, zero `delegate_task` calls, zero scout, architect, debugger, or strategist stages, zero worktrees. V5b so far: the same. Every contract has `allowed_paths ["**"]`, no evidence pointers, and the same acceptance sentence. The cause is structural: the fast path bypasses the strategist, the builder prompt contains no delegation sentence, and `--bare` drops the skill text that has one.

**F5. One builder is correct for small workspaces.** BigCodeBench and LiveCodeBench reach their first edit by about the fourth call and finish in 4 to 15. Routing these through a scout would add a cold start and nothing else.

**F6. The critic's green light is uninformative, and its verdict was often lost.** In V5a, 12 of the 13 `length` finishes were the final turn of the trial at exactly 6,144 completion tokens on a prompt of 706 to 9,151 tokens. That is the fresh-context critic exhausting its output cap while reasoning, not a builder cut off in the middle of a patch (a builder at turn 40 has a prompt above 30k). Three of those were on trials that passed. The V5a report's bucket "Per-Turn Output / CoT Token-Cap Truncation, 10 tasks" is therefore mislabeled for 9 of its 10 tasks. Those are functional misses on token-capped trials whose critic produced no verdict.

**F7. Most failures ship a plausible artifact.** 28 of 33 V5a failures wrote code, and 17 completed cleanly and simply failed hidden tests, 11 of them with a partial target pass. The judge's notes on the near misses are spec-reading errors (epoch milliseconds read as seconds, NaN handling, an unrequested type filter). A probe written by the same context that wrote the code, or by a critic looking at the diff, tends to encode the same reading.

**F8. Repair reuses the context that failed.** Every repair in both runs is the same builder continued warm. The debugger contract in `run_verify_repair_rounds` has never executed.

**F9. The sandbox leaks in both directions.** V5b `sage_scicode_008` spent 22 commands on network requests, downloaded a 933 KB SciCode dataset to `/tmp`, and read the entry for its own problem. It still failed 0 of 6, so no score was earned from it, but the trial is not a clean measurement and `/tmp` is shared by concurrent trials. V5a `sage_swev_001` copied a patched module into site-packages. V5b `sage_bcb_010` ran `find /` for its task id and `pip show bigcode-bench`. Separately, 12 V5a `write` calls to `/tmp` were rejected, which pushed scratch work into heredocs.

**F10. Probes can kill the trial.** `sage_scicode_006` was killed at 4.6 GB in both runs and `sage_scicode_009` at 6.4 GB in V5b. The harness had no chance to react because the limit is enforced from outside.

**F11. The trial record cannot answer the questions this plan asks.** Actions are clipped to 180 characters, a `grep` call records its path and not its pattern, tool results are not stored, and routing decisions that resolve to "no" leave no event.

**F12. A cell is not tied to a build.** The harness runs from an editable install of the working tree. During the V5b cell, `llm_factory.py` and `mmu_agent.py` were modified between the third and fourth launch, and six rows from the third launch were kept by `--resume`.

## 5. Design principles

1. Spend tokens where the edit is. Anything that reads widely should run in a context that is discarded.
2. Route on the workspace, which the probe already measures, and never on phrases in the prompt.
3. A branch is taken or skipped on the record. Every routing decision emits an event with its reason.
4. The shell is for running things. Search and reading go through tools that scope and cap by construction.
5. Verification is written from the specification by something that has not seen the implementation.
6. Rewrite or redirect in the same turn where possible. A refusal costs a turn, and turns are the budget.
7. A scored cell names an immutable build.

## 6. Workstreams

### W0. Build identity and run integrity (F9, F12)

This comes first because every later measurement depends on it.

- Commit V5b as it ran, then cut V5c from that commit. From V5c onward, an eval adapter id resolves to a frozen copy of the source, not the working tree. `ext/version_forge.py` already forks and tests a build under the user's Hotfix home; the adapter should launch that copy.
- The harness prints its version, source tree hash, and dirty flag in the first JSON event. `sage-bench` writes them to `run_manifest.json` and refuses `--resume` when the hash differs from the rows already on disk.
- Give each trial a private temp root and point `/tmp` writes at it. Accept `write` and `edit` under that root so scratch files stop going through heredocs, and exclude the root from the diff and from scratch-file hygiene checks.
- Network isolation is not built into the harness. By decision (section 10) it lives in the `sage-bench` trial runner, so every harness in the cohort is measured under the same rule and the model cannot script around a harness-side check. The harness's only part is the trace: W8 records network fetches so the runner's isolation can be confirmed from the trial record.
- Extend the host mutation refusal to cover writes into site-packages and `find /` style host scans by task id.
- Stop advertising the lure. The harness's own `ls`, `find`, `grep`, and `repo_map` omit `.hotfix`, `.tfc`, and the baseline-test manifest under eval enforcement, and the workspace orientation block says once that harness metadata is not part of the task.

Acceptance: a fault-injection test edits a source file mid-run and the resume is refused; metadata probe attempts in a full cell are near zero; once the runner isolation lands, a trial that attempts a network fetch gets a connection failure and the attempt is visible in the record.

### W1. Shape routing with visible decisions (F2, F4, F5)

Replace the phrase list in `classify_turn_routing` as the deciding input for mutating turns. The probe in `probe_workspace_environment` already returns the tracked file count.

```text
LANE A  direct builder          workspace at or under the file threshold (BigCodeBench, LiveCodeBench, SciCode)
LANE B  scout, then builder     workspace over the threshold (SWE-bench, most real repositories)
LANE C  scout, then plan        the scout map shows two or more disjoint target clusters
LANE T  container task          a task container wrapper is present (Terminal-Bench)
```

Lane B is V5b's pre-localization made the default spine for large workspaces, in every profile and not only under eval enforcement. Lane C is entered from evidence, the scout's map, and reuses `run_verified_multi_contract_workflow`. V5a data says it will be rare: five Docker tasks touched three or more files and most of those files were coupled (a changelog, a re-export). Lane T runs one bounded container readiness check before the builder starts, in place of the `sleep 5` polling loops seen in `sage_tbench_013`.

Every decision emits `hotfix_route_decision` with the lane, the tracked file count, and the reason. A skipped scout is an event, never silence.

### W2. The scout contract and what the builder receives (F1, F2, F4)

The scout stage exists in V5b. V5c changes what comes out of it.

- The scout returns a structured map: up to eight `path:start-end` spans, each tagged target, caller, export, config, or test, plus a one-line reason. Keep the existing regex extraction as the fallback.
- The builder contract is narrowed from that map. `allowed_paths` becomes the packages that contain the spans plus the trial scratch root. `evidence_pointers` carries the spans. `acceptance_checks` names the test file the scout found, or the reproduction from W5. `non_goals` states that files outside the lease are out of scope unless the builder returns an uncertainty.
- A lease that turns out too narrow must not strand the builder. An edit outside the lease returns a single instruction: delegate one scout with the new question, or finish and report the path in `uncertainties`. The strategist widens the lease once on a justified request.
- When the scout returns nothing usable, the builder starts with the V5b behavior and the event log says so.
- On workspaces with clear subsystem boundaries the strategist may issue two or three scouts in one wave. Start with one scout and add the wave only if the V5b readout shows a single scout missing callers.

The token case, stated as an upper bound: V5a spent about 295k tokens per Docker trial before the first edit, and the V5b scout is capped at 80k. If the scout replaces most of that phase, the builder recovers on the order of 200k tokens per trial, a fifth of the budget, before counting the smaller prompts on every later turn. The builder will still read, so the realized number will be lower, and W8 makes it measurable.

### W3. The shell is for execution (F3)

- Fix the governor's blind spot. Before classification, strip stderr and null redirects (`2>/dev/null`, `2>&1`, `>/dev/null`) and treat trailing `head`, `tail`, `wc`, and `sort` stages as passive. Keep heredocs and real file redirects exempt.
- Strip a leading `cd` to the current working directory before execution and before trace recording.
- Rewrite, do not refuse, the common unscoped search. A simple recursive `grep` with no include filter is executed through the native search with default ignores and a match cap, and the result carries one line naming the scoped call that would have been better. Anything the parser does not recognize with certainty runs unchanged.
- Keep `RECON_REDIRECT` for streaks, and make its message name the exact tool calls for the files and patterns just requested.
- Put the builder's tool description where the model reads it: `bash_scoped` is for tests, scripts, and builds, and `grep`, `find`, `read_slice`, and `ast_search` run several at once in one turn.
- Redirect `sed -i` and `perl -i` on workspace files to `edit` (17 uses in V5a), with the same rewrite-first rule where the substitution is a plain literal.

### W4. Turn economy inside the builder (F1, F3)

- Remind once, at the first single-call read-only turn that follows another, that independent reads belong in one turn. One Zone 4 line, never repeated.
- Deduplicate reads. A `read_slice` of a span already in context returns a pointer to the earlier result instead of the content (35 paths were re-read in V5a, 60 extra reads).
- Review the draft gate thresholds after the V5b readout. With a scout in front, a builder that makes 14 read-only steps is off course, and the gate can be tighter on Lane B than on Lane A.

### W5. Verification that carries signal (F6, F7, F8)

Fix the V5b critic first, because these are defects and not design questions.

- State the workspace path and the working directory in the critic's prompt, and run `run_checks` there. Three wasted probes in 18 trials came from the critic guessing.
- Let the probe write into the trial scratch root. The mutation refusal should protect the workspace, which the tree snapshot already does.
- Guarantee a verdict. Reserve the final critic call for the JSON object alone with reasoning effort at its minimum, and treat a missing verdict as "inconclusive" in the events, never as "partial".
- Correct the report generator so a final-turn critic `length` finish is not classified as a builder truncation.

Then change who writes the check.

- On Lane B, reproduce before building. The scout's map names the relevant test. The first acceptance check is that the failing behavior is demonstrated, and the last is that it is gone. Where the host cannot run the project (V5b already probes this), skip with an event.
- On Lanes A and B, run an acceptance author in parallel with the builder. It is a read-only leaf at hop 1 that sees the task text and never the diff, and writes one executable probe file into the scratch root: the examples in the task, the boundary values the task names, and the exact types, keys, and messages the task specifies. When the builder finishes, the harness runs that file. A disagreement goes to the critic with both sides, and the critic decides which reading the task text supports.
- This is the one place V5c adds a concurrent agent by default, and it is unproven. It ships behind a flag and is kept only if it passes the A/B in section 9.

Change the repair path.

- Warm repair stays for failures the builder can see in its own output: syntax, import, a failing check it wrote.
- A behavioral failure found by the acceptance probe or the critic goes to a fresh debugger contract with the failing probe, its output, the mutated paths, and the diff. The code path exists in `run_verify_repair_rounds`.
- A repair that lowers the count of passing acceptance checks is rolled back to the pre-repair tree.

### W6. Delegation doctrine that survives `--bare` (F4)

- Add one rule to `prompt/roles/builder.md`, in the disposition and not only in a skill: when a question needs more than a handful of files to answer, delegate one scout with that question and continue with what it returns. Name the tool.
- Render the role's own builtin skill bullets in bare mode. `--bare` should drop user and project extras, not the role's operating notes.
- Keep the caps: depth 2, scout has no children, a builder may delegate only to scout and debugger. A builder does not copy itself. A second builder is created by the strategist or an architect, on disjoint paths, in Lane C.
- Count delegations per trial and cap them (two scouts and one debugger per builder is a reasonable start), so encouragement cannot become a loop.

### W7. Task-shape specifics (F1, F10)

- Memory guard for probes. Run `bash_scoped` and `run_checks` children under a memory watchdog below the trial limit, so an oversized allocation returns an error to the agent and the trial survives. The SAGE memory safeguards document records that `setrlimit` is unreliable on macOS, so this is a polling watchdog on the child process tree.
- SciCode checkpoints. SciCode is one file and a long derivation, with 3 of 10 V5a trials at the token cap. After a substep group is verified on disk, roll the builder's context forward to the file, the verified notes, and the remaining substeps. The MMU epoch mechanism already does a version of this at a watermark. Trigger it at verified substep boundaries. Treat this as an experiment with its own gate.
- Terminal-Bench is covered by Lane T in W1.

### W8. Observability (F11)

- Record, per tool call, the full argument set that determines behavior (pattern, path, mode for `grep`; the command without the `cd` prefix), the first 200 characters of the result, and an error code such as `RECON_REDIRECT`, `DRAFT_GATE_LOCKED`, or `LEASE_DENIED`.
- Raise the trajectory cap above 80 events or store counts per tool beyond it.
- Emit route decisions, scout skip reasons, lease widenings, repair rollbacks, and acceptance probe results as stage events.
- Add the measures in section 8 to the generated harness report so the next audit is a table and not a forensic exercise.

## 7. Turn flow

```python
# HOTFIX V5C MUTATING TURN ON A FROZEN BUILD

# Routing happens before any model call, from facts the probe already measures.
Probe the workspace for its tracked file count, its container wrapper, and whether the host can run its tests.
Choose a lane from those facts.
Record the lane and the reason as a route decision event.

If the lane is the container lane:
    Run one bounded readiness check of the task container.
    If the container is not ready:
        Stop with a container-unavailable terminal reason.

If the lane is the direct lane:
    Write a builder contract over the whole workspace.
Otherwise:
    # The scout reads widely in a context that is discarded afterward.
    Dispatch one scout with a capped token and wall allowance.
    If the scout returns a usable map:
        Write a builder contract whose lease, evidence, and acceptance checks come from the map.
        If the map shows two or more disjoint clusters of targets:
            Hand the map to the multi-contract workflow and stop with a planned-workflow terminal reason.
    Otherwise:
        Record that the scout returned nothing usable.
        Write a builder contract over the whole workspace.

# Two agents that must not see each other's work run side by side.
Start the builder on its contract.
If the acceptance author is enabled:
    Start the acceptance author with the task text only.
Wait for the builder to finish or reach its stage budget.

If no workspace file changed:
    Re-enter the builder once with the completion notice.
    If still nothing changed:
        Stop with a zero-artifact terminal reason.

Verify the result:
    Run the deterministic checks.
    Run the acceptance probe if one was written.
    Ask the critic for a verdict, giving it the task, the diff, and every check result.

If the verdict is green:
    Stop with a verified terminal reason.

# Repair is chosen by what kind of failure it is.
While repair rounds and budget remain:
    Snapshot the workspace tree.
    If the failure is visible in the builder's own check output:
        Continue the warm builder with the failure.
    Otherwise:
        Dispatch a fresh debugger with the failing probe, the diff, and the mutated paths.
    Verify the result again.
    If fewer acceptance checks pass than before the repair:
        Restore the snapshot.
        Stop with a repair-rolled-back terminal reason.
    If the verdict is green:
        Stop with a verified-after-repair terminal reason.

Stop with an unverified-artifact terminal reason.
```

```text
ROUTE -> DIRECT | SCOUT | CONTAINER
SCOUT -> BUILD | PLAN
BUILD -> VERIFY | REENTER
VERIFY -> DONE | REPAIR
REPAIR -> VERIFY | ROLLBACK
```

## 8. Measures and gates

The mechanism gates are checkable from the trial record once W8 lands. The outcome line is a hypothesis, not a promise. Each gate that depends on the unfinished V5b cell is marked.

| Measure | V5a (50 tasks) | V5b (50 tasks, repaired) | V5c gate |
|---|---|---|---|
| Scout stage on workspaces over the threshold | 0 of 26 | 22 of 26 (8/22 emitted map; 4 `tbench` skipped silently) | at least 24 of 26 (all 22 SWE + Lane T readiness on 4 `tbench`), the rest with a logged reason |
| Builder contracts with evidence pointers and a narrowed lease, Lane B | 0 | 0 narrowed leases (8/22 had pointers, all `allowed_paths=["**"]`) | at least 90% |
| Token share before first edit, Docker tier | 41% | 22.2% (19.3% all 50) | at most 20% |
| Trials ending at the build-stage token cap | 19 | 16 of 50 (12 Docker, 4 SciCode) | at most 10 of 50 |
| `bash_scoped` share of tool calls | 70.4% | 48.7% (775 of 1,591) | at most 35% |
| Unscoped recursive shell greps executed as written | 108 | 47 | 0 |
| Tool turns with more than one call | 8.3% | 15.9% (20.3% Docker) | at least 25% |
| Critic verdicts lost to truncation or parse failure | 12 or more | 12 | 0 |
| Critic probes failing on workspace location or temp-file refusal | not applicable | 12 of 50 probe calls failed (at least 6 location/temp-refusal) | 0 |
| Strict pass rate given a green verification | 36% (base 34%) | 34.6% (9/26; base 32.0%) | at least 20 points above base |
| Repairs that lowered target passes | unknown | at least 1 (`sage_bcb_010`) | 0 kept |
| Metadata probes attempted, and network fetches that succeeded | 39 and 3 | 30 metadata probes; 0 answer-key flags after repair (10 network attempts) | under 5, and 0 (enforced by the `sage-bench` runner) |
| Trials killed by the external memory limit | 1 | 2 (`sage_scicode_006`, `sage_scicode_009`) | 0 |
| Prompt cache hit rate | 63.5% | 81.7% | at least 85% |
| AP and strict pass | Judge AP 44.1 (`ap_score` 40.08) and 17 of 50 | Judge AP 45.1 (`ap_score` 39.86) and 16 of 50 | **Met on primary-model cell**: `hfx-v5c` AP 41.75 and 17/50 strict pass (above V5a 40.08 / V5b 39.73; pass matches V5a). Peer rank #3 behind `codex` and `pi`. |

The run-to-run spread is not known. The 18 shared tasks produced the same four passes in both builds, which suggests the local tier is stable, and says nothing about Docker. Run the V5c cell twice and report both. At V5a prices a full cell is about one dollar.

All cells follow the SAGE protocol: `SAGE-50-V1` only, `qwen/qwen4-35b-a3b` pinned to `primeintellect/fp8` with fallbacks off, `anthropic/claude-sonnet-5.5` as judge, a one-task preflight, `--resume` on every launch, and the host worker ceilings from the memory safeguards document. The retired development slice is not used.

## 9. Implementation sequence

| Slice | Contents | Modules | Done when |
|---|---|---|---|
| 0. V5b readout | First rerun the six rows carried across the source edit and `sage_scicode_008` on the final V5b build, replacing those rows, so the cell is one build and has no tainted trial. Then, on the finished cell: scout stage count and skip causes, pointer quality against the files finally edited, governor and gate hits if recoverable, token share before first edit, cap-bound trials, critic table. Update section 3 and any gate marked pending. | none (analysis) | The three "unmeasured" rows in section 3 have numbers. |
| 1. Identity and sandbox (W0, W8) | Commit V5b. Frozen-build launch, manifest hash, resume guard, per-trial scratch root, host-mutation policy, hidden metadata, richer trace records and stage events. | `ext/version_forge.py`, `tools/bash_scoped.py`, `tools/common.py`, `tools/search.py`, `config.py`; in `sage-bench`: `harness_runner/adapters.py`, `scripts/run_sage_eval.py`, `scripts/generate_harness_reports.py` | Fault-injection tests pass. Runner-level network isolation is specified and implemented in `sage-bench` in the same slice, with a note listing which already-scored cells contain successful fetches. A five-task smoke shows the new fields. |
| 2. Critic repairs (W5, first half) | Workspace path in the critic prompt, scratch writes allowed, guaranteed verdict, report bucket corrected. | `roles/strategist.py`, `tools/bash_scoped.py` | Unit tests for each defect. Local-tier rerun shows zero location failures and zero lost verdicts. |
| 3. Shell and turn economy (W3, W4) | Governor normalization, `cd` strip, grep rewrite, in-place edit redirect, read dedup, batching reminder. | `tools/bash_scoped.py`, `tools/read_slice.py`, `roles/mmu_agent.py`, `prompt/roles/builder.md` | Replay of the V5a command corpus: the governor classifies the 305 previously missed search commands, and no executable command is misclassified. |
| 4. Routing and scout contract (W1, W2, W6) | Lanes, route events, structured scout map, narrowed lease with one widening, builder delegation rule, role skill bullets in bare mode, delegation caps. | `roles/strategist.py`, `roles/gateway.py`, `roles/contracts.py`, `prompt/roles/*.md`, `prompt/skills.py` | Scripted-model tests for each lane and for lease denial. Docker-tier run meets the first four gates. |
| 5. Independent verification (W5, second half) | Reproduce-first on Lane B, acceptance author behind a flag, failure-typed repair, repair rollback. | `roles/strategist.py`, `prompt/agents_builtin/`, `config.py` | A/B on the 24 local tasks, flag on and off, two runs each. Keep the author only if strict passes or target-test totals improve beyond the spread and median tokens rise by less than 25%. |
| 6. Task-shape work (W7) | Probe memory watchdog, SciCode checkpoint experiment. | `tools/bash_scoped.py`, `mmu/epoch.py`, `roles/mmu_agent.py` | Zero external memory kills. The SciCode checkpoint is kept only if cap-bound SciCode trials fall without losing `sage_scicode_007`. |
| 7. Certification | Full `hfx-v5c` cell twice, then the five-model cells. | `sage-bench` adapter registration | Section 8 table filled in. |

### Implementation status (Dec 9 2026)

| Slice | Status | Notes |
|---|---|---|
| 0 | Done | V5b cell repaired and readout written into sections 3 and 8. |
| 1 | Done | Branch `v5c`, version `0.8.0`, frozen-build forge + resume source-hash guard, per-trial scratch root, Darwin loopback-only isolation in `sage-bench`, full tool-arg / `result_prefix` / `error_code` telemetry. |
| 2 | Done | Critic workspace/`$TMPDIR` injection, scratch writes in `run_checks`, guaranteed JSON verdict (`inconclusive` fallback), report length-bucket fix. Spot-check: `0` location/temp failures and `0` lost verdicts on `v5c_slice2_local24`. |
| 3 | Done | Recon governor normalization, no-op `cd` strip, unscoped recursive shell `grep` rewrite, in-place `sed`/`perl` redirect to `edit`, `read_slice` dedup, one-time batching reminder, tighter Lane B draft gate. |
| 4 | Done | Lanes A/B/C/T with route/readiness events, structured Scout map + JSON synthesis turn, narrowed package leases with one widening, builder Delegation Rule 12, bare-mode skill bullets, per-builder delegation caps. Spot-check on `v5c_slice4_docker26`: `19/20` (`95%`) Lane B narrowed leases; Docker pre-edit token share `17.8%`. |
| 5 | Done | Lane B reproduce-first, dormant acceptance author behind `enable_acceptance_author=False`, failure-typed repair (warm builder vs fresh debugger), repair rollback on lowered passes. Debugger also receives `write` so full-file repairs are possible. |
| 6 | Done | Child process-group memory watchdog (`shell_memory_watchdog_mb=2800`, `Error [MEMORY_WATCHDOG]`, exit `137`). SciCode verified-substep epoch checkpoint behind `enable_scicode_substep_checkpoint=False` (opt-in A/B; default preserves prefix cache). Per-session `TokenCalibrator` so interactive Zone 1 freeze is not poisoned by concurrent eval EMA updates. |
| 7 | Done (primary model only) | Frozen `hfx-v5c` build certified on `SAGE-50-V1` / `sage50_v2` / `qwen/qwen4-35b-a3b`: AP 41.75, 17/50 pass, 50/50 artifacts, $0.669. R2 and five-model cells deferred by request. Comparison: eval-vault cell reports `PRIMARY_MODEL_COMPARISON.md`. |

Slices 1 to 6 are complete in code and unit tests. Slice 7 is the only remaining work.

Each slice adds a test file in the pattern of `tests/test_v5b_forensic_fixes.py` and keeps the package rules: `hotfix_harness` imports only the standard library, `thoughtflow`, and `numpy`, and no tracked file carries machine paths, hostnames, or personal backend bans.

## 10. Decisions (settled Dec 9)

1. **The V5b cell is repaired, not rerun in full.** The six rows carried by `--resume` across the source edit and `sage_scicode_008` are rerun on the final V5b build and replace the existing rows. The cell is cited as the V5c baseline only after that.
2. **Network isolation lives in the `sage-bench` trial runner only.** There is no harness-side egress guard. The rule then applies equally to every harness, at the cost that cells scored before the change ran without it. The runner change ships with a list of past cells whose trial records show a successful fetch, so comparisons against them carry that note.
3. **Unscoped shell searches are rewritten, then redirected.** A simple recursive `grep` is executed through the scoped native search with a one-line notice, which costs no turn. The streak redirect, with its blind spot fixed, stays behind it for everything the rewrite does not recognize.

## 11. What V5c leaves alone

- The three-level depth cap and the role set. No evidence asks for more of either.
- The fast path for small workspaces. It is the right decomposition for 24 of 50 tasks.
- Parallel worktree builders as a default. The suite's multi-file changes are mostly coupled. Lane C exists for the cases a scout map proves disjoint.
- Byte-frozen tool schemas and the V5b prefix rules. Every control in this plan acts at execution time or in Zone 4.
- Model-level fixes. Seventeen V5a failures are plausible code that misread a specification. Independent verification is the harness's best lever on those, and some of them will remain the model's.
