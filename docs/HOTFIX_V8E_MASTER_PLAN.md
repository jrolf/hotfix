# Hotfix V8E Master Plan: V8D With Its Clocks Fixed

Date: 2026-12-21. Status: built and frozen, not yet scored. Subject: `hfx-v8e`, a direct derivative of the frozen [`hfx-v8d`](../generations/hfx-v8d/GENERATION.json). The frozen folder is [`generations/hfx-v8e`](../generations/hfx-v8e/GENERATION.json), `source_hash` `eb20c21f8985199727511724dcb6224cafb48d4aeffde1b8504eb99e17606fa9`. V8D ranked first on design in the primary harness shortlist, and its potential was not yet realized. This document answers two questions: exactly why V8D underperforms its own design, and exactly what the next generation changes. Evidence comes from the four certified V8D cells on `SAGE-50-V1`, read trial by trial from `trial_diagnostics.jsonl`, and from the frozen V8D source.

## 1. Bottom line

V8D's architecture is sound and its calibration is not. The warm spine works: on Qwen 4, V8D spends less model time per trial than V7E does (40 s against 53 s). The time V8D loses is lost in three places that have nothing to do with the idea of a warm spine, and in two latches that measure the wrong thing.

| # | What is wrong in V8D | Evidence | V8E change | Expected effect on pooled TC |
|---|---|---|---|---:|
| 1 | A shell command that times out can hang the trial until the wall, because a child that left the process group keeps the output pipe open. | Reproduced from the frozen code: a 3 s timeout returned after 46.0 s. 14 of 200 trials ran to the wall with under 60 s of model time. | Shell calls always return within the timeout plus 3 s. | -17 s |
| 2 | The builder keeps working after its own check is green. The harness notices and only sends a note. | 91 trials, 8,746 s between the notice and the end of the build: 43.7 s per trial. | The note becomes a close. | -17 s (half the tail) |
| 3 | Shell timeouts ignore the budget. A model may ask for 600 s inside a 600 s trial and get it. | 215 shell calls asked for 300 s or more, in 64 trials. One `pytest -q` consumed about 420 s of a trial that never wrote a file. | Per-call ceiling is a share of the time left. | Not projected |
| 4 | Latch A calls five read-only turns a stall. That is the first 13 seconds of a fast model's work. | Fired on 75 of 104 repository trials. In 46 of 60 the builder was already on the file it later edited. The scout added a new location in 7. | A stall is breadth without dwell, after a time floor. | -6 s |
| 5 | Latch B calls any mention of a touched function an unupdated caller. | Fired on 75 percent of repository closes, median 22 "sites". Critic rejections led to 37 repairs and 4 passes. | Escalate only when a definition line changed or the diff is wide. | -11 s |

Applying those four measured corrections to the V8D trials as arithmetic, with AP and cost held fixed, moves pooled NSS from 17.13 to about 18.2 and the Qwen 4 cell from 21.38 to about 23.8, which is level with V7E's 23.56 at higher AP. That is a projection, not a result. It does not close the weak-model gap: the weak pair moves from 14.43 to about 15.1 against V7E's 17.92. Section 3.7 explains what I can and cannot attribute there, and section 4 carries two weaker-evidence changes aimed at it.

One correction to the shortlist. I proposed a `fast` posture cell as the experiment that would show whether V8D could reach V7E's speed. The trial data now predicts the answer: it would not, because `fast` removes the latches and the latches are the smaller part of the gap. On Qwen 4 small workspaces V8D spends 206 s per trial outside the model against V7E's 34 s, and neither latch runs there. V7E is fast mainly because it caps every shell command at 60 s. V8E takes that lesson without taking the cap.

## 2. What V8D intends, and what it does

The intent, from the [`config.py` comments](../generations/hfx-v8d/packages/hotfix-harness/src/hotfix_harness/config.py) and [`strategist.py`](../generations/hfx-v8d/packages/hotfix-harness/src/hotfix_harness/roles/strategist.py): every mutating turn starts on one warm builder, and the clean-room scout, critic, and debugger run only when a deterministic friction latch fires.

| Mechanism | Intended behavior | Observed on 200 trials |
|---|---|---|
| Warm spine | One agent reads and writes. No cold start unless needed. | Works. Upfront overhead before the builder's first call fell from 14 to 59 s on V8B repository trials to 2 to 7 s. Qwen 4 model time per trial is 40 s, the lowest of the four generations I timed (V7E 53 s, V7C 69 s, V8B 81 s). |
| Latch A, localization stall | A scout only when the builder is lost in a large repository. | Fires on 72 percent of repository trials, 30 s into the build on average. It is a delayed ceremony, not an exception. |
| Latch B, blast radius | The critic only when a caller may have been missed. | Fires on 75 percent of repository closes and 26 percent of small-workspace closes. |
| Latch C, repair stall | A fresh debugger after one failed warm repair. | Fired in 2 trials. Tier-1 rarely fails, so this latch is nearly idle. It is not a problem and not a lever. |
| Behavioral bounce | One more warm pass when the builder never ran its change. | Fired on 21 of 181 closes. Working as designed. |
| Postures `fast`, `deep`, `auto` | A person's dial over escalation. | Never scored. Every eval trial ran `auto`. |
| Interactive envelope | Credentials, reach, trust, test edits. | Inherited from V8B. Never playtested. |

The result is a harness that behaves like V8B with the scout arriving late, plus V8B's shell behavior. Its scores say the same: pooled NSS 17.13, AP 33.28, TC 312.7 s, FC $0.0132, 46 of 200 passes. Highest AP and most passes of the 8-series, and third on NSS because it is the second slowest.

## 3. Deep dive: where V8D loses

### 3.1 Most of the time is not model time

Mean seconds per trial, split into time inside model calls and everything else (tools, waits, harness).

| Model | Tier | V8D TC | V8D model | V8D other | V7E TC | V7E model | V7E other |
|---|---|---:|---:|---:|---:|---:|---:|
| Qwen 4 | small workspace | 237.9 | 31.8 | 206.1 | 79.4 | 45.1 | 34.2 |
| Qwen 4 | repository | 243.2 | 47.6 | 195.6 | 252.6 | 60.8 | 191.8 |
| DeepSeek 1017 | small workspace | 348.7 | 118.5 | 230.2 | 283.1 | 139.8 | 143.4 |
| DeepSeek 1017 | repository | 372.9 | 230.2 | 142.7 | 469.3 | 261.8 | 207.5 |
| gpt-oss-120b | small workspace | 283.0 | 199.9 | 83.0 | 141.9 | 97.0 | 44.9 |
| gpt-oss-120b | repository | 450.7 | 314.8 | 136.0 | 355.7 | 218.2 | 137.6 |
| Nemotron | small workspace | 305.6 | 109.9 | 195.8 | 101.5 | 60.3 | 41.1 |
| Nemotron | repository | 254.2 | 84.5 | 169.7 | 158.7 | 63.8 | 94.9 |

Pooled, 54 percent of V8D's wall time is outside the model. On Qwen 4 small workspaces it is 87 percent, and the model itself is faster than under V7E. Any plan that tunes prompts, latches, or roles before it fixes what happens inside tool calls is working on the smaller half.

### 3.2 Finding 1: a timed-out shell command can swallow the trial

Three BigCodeBench tasks (`sage_bcb_002`, `sage_bcb_007`, `sage_bcb_012`) import Matplotlib. On nine of twelve V8D trials of those tasks the record is the same: a handful of tool calls, 2 to 20 seconds of model time, a shell result of `[Timed out after 120s]`, then nothing until the runner kills the agent near 600 s. The same three tasks took 44 s, 48 s, and 307 s under V7E on Qwen 4.

The mechanism, in order:

1. The first Matplotlib import in a trial rebuilds the font cache. On macOS that build runs `system_profiler -xml SPFontsDataType`, which re-launches itself in its own process group. Those processes were observed live while other eval campaigns were running. Under eight parallel workers the scan can exceed the 120 s timeout.
2. At the timeout, [`_execute_scrubbed_shell`](../generations/hfx-v8d/packages/hotfix-harness/src/hotfix_harness/tools/bash_scoped.py) sends `SIGKILL` to the shell's process group. The child that left the group survives and still holds the write end of the output pipe.
3. The reader thread is blocked in `proc.stdout.read`. The function joins it for 2 s, gives up, and then calls `proc.stdout.close()` in its `finally` block while that thread is still reading. The reproduction below shows the call returning only when the escaped child exits. I take the `close()` to be the blocking line and have not stepped through it in a debugger.
4. The kill itself is unguarded on the timeout path, so when the escaped child cannot be signalled the tool raises `[Errno 1] Operation not permitted` instead of returning a timeout. That string appears in 5 V8D tool results.
5. Because the font build was killed, the cache is never written, so the next attempt rebuilds it and times out again.

I reproduced step 3 against the frozen V8D code with no model involved: a command that starts a 45 s child in a new session and then sleeps, run with `timeout=3`, returned `[Timed out after 3s]` after 46.0 s.

Size of the effect: 14 V8D trials ran 570 s or longer with under 60 s of model time. Nine are the Matplotlib tasks. This defect is in every generation from V7A on (V7C has 6 such trials, V8A 16, V8B 9, V8C 13, V7E 2), so it has been inflating TC across the matrix, and the 8-series windows were hit hardest.

### 3.3 Finding 2: timeouts do not know the budget

`v8a_timeout` gives a pure read at most 30 s, gives a test run at least 120 s, and otherwise honors what the model asked for up to 600 s. The trial wall is 600 s. In V8D, 215 builder shell calls asked for 300 s or more, across 64 trials, and shell timeouts alone consumed 33.6 s per small-workspace trial and 22.8 s per repository trial.

The clearest case is `sage_swep_007` on gpt-oss-120b. The builder read its target file three times in five calls, Latch A fired, two scouts spent 76 s reading the same file, the builder read it nine more times, and then at about 175 s ran `pytest -q` with a requested timeout of 100,000. The whole suite ran until the trial was killed at 594 s. No file was written. The artifact floor fired at 594 s, because it can only speak between turns and the builder was inside one command for seven minutes.

V7H capped checks at 90 s and hurt fast models. V7E capped everything at 60 s and killed 97 commands, yet it is the fastest generation with no measurable quality cost on repositories. V8A removed the cap to stop false failures. All three are fixed numbers. The right quantity is a share of what is left.

### 3.4 Finding 3: the builder does not stop when it is done

V7C added a post-green fuse: after a passing check follows the last edit and the builder makes three more non-mutating calls, it is told once to write its summary. In V8D that notice fired in 91 trials. From the notice to the end of the build stage those trials spent a further 8,746 s, a mean of 96 s each and 43.7 s per trial across all 200. In 27 trials the tail exceeded two minutes.

`sage_swev_002` on Qwen 4 is the pattern at its plainest: one grep, one edit, a green check, the notice at about 100 s, then 479 s of full Django test-suite runs. It passed at 570 s. It was a pass at 100 s.

Replaying the fuse on the recorded tool calls, 55 of 80 trials made no further edit after the notice (17 of those passed and would have passed earlier), and 25 did edit again (5 passed). So the tail is mostly re-verification that changes nothing, and partly real continued work that a close must not cut off.

The tail is larger in V8D (43.7 s per trial) than in V8B (35.4 s) or V7C (26.5 s). The warm spine removed the critic that used to end the turn, and nothing replaced it as the thing that says "enough".

### 3.5 Finding 4: Latch A measures reading, not being lost

The latch fires when the builder has taken `v8d_scout_stall_turns` (5) consecutive read-only turns without an edit in a workspace over 25 files.

- It fired in 75 of 104 repository and container trials. It fired 13 s into the build on Qwen 4 and DeepSeek, 23 s on Nemotron, 68 s on gpt-oss.
- Successful repository work normally takes more than five reads. Calls before the first edit on passing repository trials: median 5 on Qwen 4, 7 on gpt-oss, 7.5 on Nemotron, 11.5 on DeepSeek. Failing trials: 8, 16, 16.5, 13. Turn count does not separate the two.
- In 60 fired trials that produced a file, the path the builder eventually edited had already appeared in its own first five calls in 46. The scout named a correct target the builder had not yet seen in 7.
- The scout blocks the builder while it runs: 52 s on average, 126 s on gpt-oss. The recon splitter turns it into 1.9 scouts per firing.
- Fired trials average 13.6 builder calls before the first edit, so after the map arrives at call 5 the builder still makes about eight more. Harder tasks fire more often, so this is not a clean comparison, and it is still not the picture of a map that ends a search.
- On the same tasks and models, fired trials score AP 29.8 at 327 s under V8D, 31.3 at 292 s under V8B with its upfront scout, and 28.5 at 312 s under V7E with no scout at all.

Per model the picture differs. On DeepSeek, fired trials score AP 53.5 against 46.4 under V8B and 41.2 under V7E, so a scout may help a slow, careful model. On gpt-oss, fired trials score 11.1 against 17.8 and 20.4, so it clearly hurts a weak one. Both are one cell of about 20 trials. I read them as "do not remove the scout, aim it".

### 3.6 Finding 5: Latch B measures mentions, not broken callers

The [call-site sweep](../generations/hfx-v8d/packages/hotfix-harness/src/hotfix_harness/roles/callsite_sweep.py) collects the names of every definition a diff touches, including the enclosing function named in each hunk header, and counts every other mention of those names as a site. A one-line fix inside `formfield_for_foreignkey` therefore makes every call to that function in Django a "breakage candidate", although its signature did not change. `v8d_critic_on_sweep_hits_only` then runs the critic whenever the count is above zero.

- Repository closes: the critic ran in 57 of 76, with a median of 22 sites. Small-workspace closes: 21 of 82.
- A close with the critic averages 66 s. Without it, 19 s.
- The critic is a good judge. When it approved (28 trials), 13 passed. When it did not approve and the trial went on to repair or exit (39 trials), 4 passed.
- The repair that follows a rejection does not convert. 37 repairs, 3 rollbacks, and none of the 12 trials that ended on a repaired tier passed.
- On small workspaces the critic ran 21 times, those closes averaged 92 s, and none of the 21 passed under V8D or under V8B.

So the critic tells us a patch is probably wrong and the harness then spends a minute failing to fix it. Re-running the rule on the recorded diffs with a narrower test (a definition line was removed or rewritten, or three or more code files changed) would have run the critic on 18 of 76 repository closes (24 percent) and 3 of 82 small-workspace closes (4 percent).

### 3.7 Finding 6: weak models, and what I cannot attribute

V8D ranks 10th and 11th of twelve on gpt-oss-120b and Nemotron. Three things are visible.

- **No artifact on repositories.** gpt-oss ends 10 of 26 repository trials with nothing written, Nemotron 5 of 26. V7C, with its upfront scout and evidence pointers, has 2 and 5. V7E has 7 and 4. The draft gate refused a read 50 times on gpt-oss, across 26 of its 50 trials.
- **Runaway single calls.** Model calls of 90 s or longer cost 15.4 s per trial on DeepSeek and 15.8 s on Nemotron. Individual trials show 125,000 to 131,000 output tokens in 12 or 13 turns. V7E, with its 8,192-token output cap, has none on those models.
- **Slower turns, and I cannot say why.** gpt-oss averages 6.5 to 8.2 s per model call under V8D and 4.4 to 5.4 s under V7E. Nemotron on small workspaces averages 5.7 s against 2.9 s, with 1,455 output tokens per call against 872. The V7E cells ran days earlier. This may be provider load in a different window, or it may be V7E's output cap shortening each call. The projection recovers only 0.65 NSS on the weak pair, so most of V7E's weak-model lead is in this unexplained part.

This is the main place the plan is uncertain. A same-window V7E control on a weak model is what would separate the window from the harness.

### 3.8 Smaller defects

- **Path seed names the task file.** `hotfix_v8a_path_seed` fired on 200 of 200 trials, and `TASK.md` was in every list. In 64 trials it was the only entry, and `tb_exec` was seeded on all 16 container tasks. In V8D the list is pasted into the builder's objective as "paths named in the task", and it caps the stall scout at 4 iterations.
- **The signature event is written at close.** `hotfix_v8d_adaptive_spine` is missing from 19 trials, all wall timeouts or memory kills. A generation's identity should not depend on finishing.
- **Tool calls carry no duration.** `_apply_closing_discipline` computes each call's elapsed time and discards it. Every timing claim in this section had to be inferred from stage events and the model ledger.

### 3.9 What is working and must not change

- The warm spine as the default on every lane, and the lower upfront overhead it bought.
- The V8A guard repairs. Refusals are 1.13 per trial against 3.15 on V7C.
- The Lane A ledger check and bounce.
- Latch C and the repair rollback guard.
- The posture dial and its slash commands.
- The whole interactive envelope from V8B.
- Strong-model quality: Qwen 4 AP 39.59 with 15 passes, DeepSeek AP 45.05 with 18 passes, strong-pair AP 42.32.

## 4. V8E design

One principle covers every change: **a clock in V8E is denominated in seconds of budget or in evidence from the turn, never in a fixed count.** Five turns, 120 seconds, and "any mention" are all fixed counts. They were each right for one model on one task.

```python
# V8E ADAPTIVE SPINE, ONE MUTATING TURN
Define "run v8e turn", given [task, workspace, posture]:
    Where posture is the person's effort setting: auto, fast, or deep.

    # Identity is recorded before any model call, so a trial that dies still says what it was.
    Record the V8E route event with the posture and the lane.
    If the posture is deep and the workspace is large:
        Run one scout and hand its map to the builder as advice.
    Start the warm builder on the task.

    While the builder is working:
        # Every command answers to the time that is left, so no single call can spend the turn.
        Give each shell command the smaller of what it asked for and its share of the remaining stage.
        If a command reaches its limit:
            Kill its whole process tree and return within three seconds.

        # A stall is a builder that keeps opening new places and settles on none.
        If the builder has not edited, has passed the stall time floor, and has opened no file twice:
            If the posture is auto and this latch has not fired:
                Run one short scout that is told what the builder has already read.
                Give the builder the map as advice.

        # Finished means a green check after the last edit and nothing changed since.
        If a check passed after the last edit and the builder was already told to summarize:
            If the builder makes two more calls without editing:
                Ask the builder for its summary with tools withheld.
                Stop the build stage with a green-close reason.

    Run the deterministic Tier-1 checks on the diff.
    If Tier-1 failed:
        Continue the warm builder once to repair.
        If the repair failed and the posture is not fast:
            Run a fresh debugger.
        Stop with the repair tier.

    If the builder never ran its change:
        Continue the warm builder once with a run-it instruction.

    # A second opinion is bought only when a caller can actually be broken.
    If the posture is not fast and the diff rewrote a definition line or touched three or more code files:
        Sweep for references to the rewritten definitions.
        If the sweep found references outside the diff or the diff is wide:
            Run the completion critic with those references.
            If the critic rejected the patch:
                Continue the warm builder once on the critic's finding.
    Stop with the tier the checks earned.
```

### C1. Shell calls always return (fixes Finding 1)

**Change.** In `_execute_scrubbed_shell`: read the pipe through its raw descriptor with a readiness wait, so nothing ever blocks on a reader that another thread holds. Record the command's descendant processes before the kill and signal each one, not only the group. Guard every kill. Bound the whole teardown at 3 s and return the output captured so far. Report how long teardown took in the tool event.

**Why I expect it to work.** The defect is deterministic and reproduced. The fixture already exists: the 3 s command that returned after 46 s must return in under 6 s.

**Expected impact.** The 9 Matplotlib trials stop at their real cost. Replacing their TC with V7E's on the same task and model removes 3,504 s, which is 17.5 s of pooled TC and 36 s of small-workspace TC. NSS about +0.34 pooled, +0.9 on Qwen 4.

**Secondary, in `sage-bench`, not in the harness.** Give each trial a warm Matplotlib font cache that matches the trial interpreter, so the scan never runs. The harness already copies `fontlist-*.json` into the scratch `MPLCONFIGDIR`, and the trials show the rebuild happening anyway, so the copied files do not match what the trial interpreter wants. This is an eval-environment fix and belongs with the verifier toolchain hardening.

**Risk.** Low. Kill switch `enable_v8e_shell_reaper`.

### C2. Budget-aware shell ceiling (fixes Finding 2)

**Change.** Replace the fixed rules in `v8a_timeout` with one formula, applied when a stage deadline exists:

```text
ceiling = smaller of (seconds requested) and (tool maximum) and (larger of (intent floor) and (share of seconds left in the stage))
intent floor = 30 for a pure read + 60 for a check + 45 for anything else
share = 0.35
```

A command that hits the ceiling gets a result that says how long it ran, how much of the stage is left, and to run the one test file or test name that covers the change. With no stage deadline, which is the normal interactive case, today's V8A rules apply unchanged, because a person can cancel.

**Why I expect it to work.** V7E's flat 60 s cap is the closest existing evidence: it killed 97 commands and V7E still matched the field on repository passes (28 against 28 to 31) while being the fastest generation. A share is strictly more permissive early in a turn, when there are 170 s or more available for a check, and only tightens as the budget runs down, which is when a full-suite run can no longer pay for itself.

**Expected impact.** Not included in the projection, because tool calls carry no duration today. The visible cases (`sage_swep_007` on gpt-oss, `sage_swev_001` on Nemotron, and the three Qwen 4 SWE-bench passes that finished at 570 s or later) suggest a further 5 to 15 s of pooled TC. It is also what makes the artifact floor able to fire, since no command can outlast it.

**Risk.** Medium. A slow test run that the change actually needs, late in a turn, gets cut. The V7H lesson is that a fixed 90 s cap on checks hurt Qwen 4. The floor of 60 s and the share rule are the mitigation, and an ablation measures it. Kill switch `enable_v8e_budget_ceiling`.

### C3. Green close (fixes Finding 3)

**Change.** Keep the existing notice at three non-mutating calls after a green check. Add the fuse the name promises: if the builder makes `v8e_green_close_extra_calls` (2) more calls without editing, the harness ends the build stage and asks for the summary with tools withheld. Any edit resets everything, so real continued work is never cut. After the first green, a check command's ceiling is 60 s.

**Why I expect it to work.** 55 of 80 replayed trials made no edit after the notice. Those are pure tail, and 17 of them were passes that would simply have finished sooner. The 25 that edited again are untouched by this rule until they go green and idle again.

**Expected impact.** The projection takes half of each trial's tail beyond 30 s: 3,624 s identified across 44 trials, which is 17 s of pooled TC and 37 s on DeepSeek. NSS about +0.35 pooled, +0.75 on DeepSeek, +0.6 on Qwen 4. The full tail is 43.7 s per trial, so this is the conservative half.

**Risk.** Medium. A builder whose "green" was a weak check (a script that exits 0 without testing the change) is closed on it. The Lane A ledger test already distinguishes a behavioral run from a compile check, and the same test gates this fuse. Kill switch `enable_v8e_green_close`.

### C4. Latch A measures being lost (fixes Finding 4)

**Change.** The latch fires once, in `auto`, when all of these hold: no edit yet; the workspace is large; at least `v8e_stall_min_readonly_turns` (8) read-only turns; at least `v8e_stall_min_stage_share` (0.15) of the build stage has elapsed; and no file has been opened twice. The last condition is the substance: a builder that returns to a file is studying its target, and a builder that keeps opening new ones is searching.

The scout it starts is smaller and better informed: one scout (the recon splitter is off for this call), at most 4 iterations, at most 45 s, and its objective lists the files the builder has already read and asks only for what is missing, which is callers, exports, and tests.

**Why I expect it to work.** Replayed on V8D's recorded builder calls for the 88 large-repository trials, the current rule fires on 79 and the new rule fires on 24 (3 on Qwen 4, 8 on DeepSeek, 6 on gpt-oss, 7 on Nemotron). The trials it drops are the ones where the builder was already on target, which is where the scout was measured to add nothing.

**Expected impact.** The new rule would skip the scout in 47 trials that spent 2,443 s on it. The projection never takes a trial below its own model time, and scout time is mostly model time, so it credits only about half of that: 6.5 s pooled, 12 s on repositories. NSS about +0.14 pooled, and likely more. The cost figure falls too, which the projection does not count.

**What would falsify it.** DeepSeek's fired trials were its best (AP 53.5). If the V8E DeepSeek repository AP falls by more than 3 against a same-window V8D control, the scout was helping there and the dwell rule is too strict for slow, careful models. The fallback is to keep the dwell rule and drop the time floor.

**Risk.** Medium. Kill switch `enable_v8e_dwell_stall`, off restores V8D's five-turn rule.

### C5. Latch B measures a breakable caller (fixes Finding 5)

**Change.** The sweep gains a mode, `v8e_sweep_mode: "signature"`. In that mode the symbols it searches for are definitions whose `def`, `class`, `function`, `func`, or `fn` line was removed or rewritten by the diff. Enclosing names from hunk headers and newly added definitions are not symbols: nothing can be calling the old shape of either. The critic runs when that sweep finds a reference outside the diff, or when the diff touches `v8d_blast_radius_files` (3) or more code files. The old mode stays available as `"mention"`.

**Why I expect it to work.** Re-run on V8D's recorded diffs, the rule fires on 18 of 76 repository closes and 3 of 82 small-workspace closes, down from 57 and 21. The measured return on what it removes is small: across all 78 critic runs, rejections produced 37 repairs and at most 4 passes.

**Expected impact.** The new rule would skip the critic and its repair in 56 closes that spent 3,626 s on them. Under the same floor the projection credits 11 s pooled, 14 s on repositories, and 8 s on small workspaces. NSS about +0.26 pooled, +0.6 on Qwen 4.

**Risk.** Medium, and bounded. The most this can cost is the 4 passes that followed a critic rejection, minus those whose diffs the new rule still catches. Kill switch `enable_v8e_signature_sweep`.

### C6. Draft nudge at 40 percent (aimed at Finding 6, weaker evidence)

**Change.** If 40 percent of the build stage has elapsed with no edit, the builder gets one notice that names the file it has opened most often and tells it to write a first version there now and refine after. The existing artifact floor at 70 percent stays.

**Why.** Weak models end up to 10 of 26 repository trials with nothing written, and in the traced cases they were sitting on the right file. V7E's builder note ("make your first edit early and refine it after") and V7E's lower no-artifact count on gpt-oss point the same way.

**Expected impact.** Unknown. A no-artifact trial scores AP 0, and any artifact scores at least its quality share, so converting 5 of the 15 weak-model repository blanks at a typical AP of 20 would add about 1.0 AP to the weak pair. Kill switch `enable_v8e_draft_nudge`.

### C7. Budget-aware output ceiling (aimed at Finding 6, weaker evidence)

**Change.** The per-call output ceiling for the builder and debugger becomes the smaller of the role cap (32,768) and what the model can produce in 25 percent of the remaining stage at the tokens-per-second rate measured on its earlier calls in this turn. A call cut by this ceiling uses the existing ceiling-retry path with a "skeleton first, then fill in with edits" instruction.

**Why.** Calls of 90 s or longer cost 15 s per trial on DeepSeek and Nemotron, and single trials burn over 100,000 output tokens. V7E's flat 8,192 cap prevents this and is also the cap V7B was written to remove because it truncated large files the model was writing correctly. A rate-based ceiling leaves a fast model its full 32,768.

**Expected impact.** Up to 15 s per trial on two of four models, about 8 s pooled, if retries do not eat it. Kill switch `enable_v8e_output_budget`.

### C8. Small repairs

- `task_named_paths` excludes the task statement file and harness shims (`TASK.md`, `tb_exec`), with a fixture that fails if either is returned. Inherited from V8A and never fixed.
- The identity event moves to the start of the turn, as V7E does it, with a second event at close carrying the tier and latches. `check-rows` then holds on timed-out trials.
- Every tool event carries `elapsed_s`. The builder's close metrics carry `first_edit_at_s`. Each latch event carries the evidence it fired on.

### C9. Envelope completion (interactive only, validated by playtest)

These are the leftovers recorded against V8B, which V8D inherited. They do not touch the eval profile, so they cannot confound the SAGE comparison, and a primary agent needs them closed.

- Capability approval that depends on a phrase match (`_HUMAN_APPROVAL_RE`).
- The hardcoded provider word list in `importer.py`.
- Credential scrubbing on skill bang commands, hooks, and Tier-1 checks in the interactive profile.
- The whole-tree restore in `run_checks`.
- The YOLO disclosure that is written and not wired.

## 5. Configuration: V8D to V8E

| Key | V8D | V8E | Change |
|---|---|---|---|
| `enable_v8d_adaptive_spine` | `True` | `True` | Kept. Off still restores V8B's ceremony. |
| `escalation_posture` | `auto` | `auto` | Kept. |
| `v8d_scout_stall_turns` | 5 | retired | Replaced by the three keys below. |
| `enable_v8e_dwell_stall` | - | `True` | C4 kill switch. |
| `v8e_stall_min_readonly_turns` | - | 8 | C4. |
| `v8e_stall_min_stage_share` | - | 0.15 | C4. |
| `v8e_stall_scout_wall_s` / `v8e_stall_scout_max_iters` | the whole build stage / 6 | 45 / 4 | C4. Recon split off for this call. |
| `v8d_critic_on_sweep_hits_only` | `True` | retired | Replaced by the sweep mode. |
| `enable_v8e_signature_sweep` / `v8e_sweep_mode` | - | `True` / `signature` | C5. |
| `v8d_blast_radius_files` | 3 (inert while hits-only is on) | 3 (active) | C5. |
| `v8d_warm_repair_limit` | 1 | 1 | Kept. |
| `enable_v8e_shell_reaper` / `v8e_shell_teardown_s` | - | `True` / 3 | C1. |
| `enable_v8e_budget_ceiling` / `v8e_call_budget_share` | - | `True` / 0.35 | C2. |
| `v8e_check_floor_s` | 120 (as a minimum) | 60 | C2. |
| `enable_v8e_green_close` / `v8e_green_close_extra_calls` | - | `True` / 2 | C3. |
| `post_green_fuse_calls` | 3 | 3 | Kept. |
| `enable_v8e_draft_nudge` / `v8e_draft_nudge_share` | - | `True` / 0.40 | C6. |
| `enable_v8e_output_budget` / `v8e_output_budget_share` | - | `True` / 0.25 | C7. |
| Signature events | `hotfix_v8d_adaptive_spine` | `hotfix_v8e_route`, `hotfix_v8e_adaptive_spine` | C8. |

Every `enable_v8e_*` key is a kill switch, and all of them off is V8D's behavior apart from C8. That property is what makes the generation testable one piece at a time.

## 7. What V8E deliberately does not do

- **No new roles, lanes, or prompts.** Every change is a clock or a predicate on machinery that exists.
- **No flat caps.** Not V7E's 60 s shell cap, not its 8,192-token output cap, not V7H's 90 s check cap. Each is a fixed count that was right for one model.
- **No removal of the draft gate or recon governor.** V7E turns both off. V7A's history says turning them off on a repository builder produced empty diffs on two models. The gate locked a read 67 times in V8D and that is worth an ablation, not a deletion.
- **No change to the eval profile's safety posture**, and none to the interactive envelope beyond finishing what V8B started.
- **No edit to the frozen V8D folder.** V8E is built beside it.

