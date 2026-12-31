# `neo/` - the NEO-06 kernel (NEO-05 with a parameter surface, plus branch hooks)

NEO-06 keeps the NEO-05 surface and adds two session hooks. `plays/branch.py` may start a second attempt when doubt crosses the profile threshold. `plays/reconcile.py` keeps the primary when the attempts agree, and otherwise asks a blind referee. The kernel itself still does not import `plays/`.

The whole harness in one sentence: an owner agent runs one loop with seven tools (shown `delegate` first in interactive mode, and in the NEO-03A order in eval); slow commands and clones become jobs; finished jobs come back as notices at step boundaries; and a deterministic status render answers "what is it doing" without a model call.

NEO-03 is NEO-02 with three surface repairs and no new mechanism: `search` without a pattern lists files, a pattern that is not a valid regular expression is matched as plain text, and a stray file no longer satisfies the rule that a single-file eval turn has to change `solution.py`. The first of each kind in a turn emits `hotfix_neo_surface_repair`.

NEO-02 is the promoted base. It starts from NEO-01C warm-spine clones and ports two paid 01 seams: NEO-01D land-write (`neo_land_write`) and NEO-01F graded-tree delivery (`neo_graded_sync`).

```text
Harness = Agent Loop + Job Table + Notice Queue + Status Render
Agent   = Frozen Prefix + Capabilities + Message List
Job     = Identity + Owner + Live Facts + Receipt
```

## Files

| File | Owns |
| --- | --- |
| `agent.py` | The one loop (owner and clones), the model call adapter, notice delivery, the delegation gate, clone receipts, the land-write gate, and the graded-tree finish gate |
| `jobs.py` | `JobTable`: shell jobs in their own process groups, agent jobs in threads, the supervisor and its kill reasons, notices |
| `tools.py` | The seven kernel tools, their schemas, the names each frame shows the model, and dispatch for extra tools |
| `context.py` | The frozen system prefix, token estimate, and old-tool-result elision at the context cap |
| `policy.py` | `EVAL_POLICY` and `INTERACTIVE_POLICY` (the only profile branch), path confinement, child env, baseline test protection, the `land_write` switch, the frame, the clone rule, and the four NEO-04B switches |
| `session.py` | `NeoSession`, the surface the conversation engine drives |
| `workspace_cache.py` | Async breadth-first map of the working folder. A turn never waits for it. Files of 10 MB or more are recorded with their size and not read. The walk stops at 10,000 cached bodies or 240 MB. |
| `status.py` | The `/status` render and the footer summary |
| `events.py` | Event record shapes shared with the TUI and the SAGE adapter |
| `graded.py` | Terminal-Bench detection, mirror sync through `./tb_exec`, visible check, and the `hotfix_neo_graded_sync` event |
| `clock.py` | The convergence clock: write deadline, idle stop, cap stop, and the `hotfix_neo_clock` record |
| `prompt_classic.md` | The NEO-03A system prompt, shown to eval sessions |
| `prompt_delegate_first.md` | The NEO-04A system prompt, shown to interactive sessions |

## The loop

```python
# THE NEO AGENT LOOP
Define "run_agent", given [agent, rt, max_steps]:
    Build a fresh model client for this agent and bind it to the agent's cancel signal.
    Repeat:
        If the agent was cancelled, stop with a cancelled reason.
        If the wall or token budget is spent, stop with a budget reason.
        If the step limit is reached, stop with a step-limit reason.
        # Notices are the only way background work re-enters the conversation.
        Deliver finished jobs, clone receipts, warnings, and steering as one notice message.
        Elide old tool results if the context is past 80% of its cap.
        Call the model once, streaming text to the client.
        If the model asked for tools:
            Before the first change of the turn, ask the session for a checkpoint.
            Run them, in parallel when they are all reads, and append their results.
            If a tool is waiting for the person's answer, stop with a suspended reason.
            Continue with the next step.
        If a clone receipt is unread, continue so it gets read.
        If clones are still running and may not outlive the reply:
            Wait for a receipt or steering, then continue.
        If this is the first attempt to finish and the finish check has a note:
            Append the note and continue.
        Stop with a done reason and the model's last text as the reply.
```

## Clones and the reply

In an interactive session the owner may reply while clones keep working. The reply names them, and `NeoSession` calls `on_background_done` once they finish and no turn is running. In eval and in headless runs (`one_shot`) the loop collects every receipt before it replies. `abort` and `close` stop all clones.

## The extras seam

`neo/` is only the loop, jobs, notices, and clones. Added tools, prefix text, slash expansion, checkpoints, masking, and answers to pending questions come in through the `extras` dict described in the `NeoSession` docstring. Eval sessions get no interactive extras.

## Physics

- A shell command is never killed for being slow. After its foreground wait (default 20 s, at most 120 s) it keeps running as a job and its owner gets a notice when it finishes.
- A job dies only for a reason a person would accept: memory cap of its process group, firehose output cap, owner cancelled, session closed, or (eval only) the 600 s job cap.
- Land-write is on by default (`neo_land_write`). After the owner reads a named source file, further search is refused until that file is written or skipped. An empty eval `done` is refused once. A token-budget death keeps the last non-empty diff. Turn the switch off to restore 01C search and finish behavior.
- The convergence clock is on by default (`neo_clock`). On the owner only, and measured on the larger of the wall and token share: no file changed by 35% earns a notice and six more steps, then `clock_no_write`; no change for 10% earns a notice and for 15% stops with `clock_idle`; 50% earns a notice and 60% stops with `clock_cap`. A clock stop keeps the last non-empty diff and stops clones. In a contained workspace only the cap applies, because edits inside the container are invisible to the host. Shell edits count, through `git status`. Turn the switch off to restore NEO-03.
- Graded-tree delivery is on by default (`neo_graded_sync`). On a Terminal-Bench workspace, a mirror edit refuses `done` once, then the harness syncs `container_workdir` into the container through `./tb_exec` and runs the visible check. Turn the switch off to restore 01C close behavior.
- Clones are full agents when `neo_force_clones` is on (the NEO-02 default, inherited from NEO-01C): same prompt, `delegate`/`shell`/`job`/`file_read`/`file_search`/`file_edit`/`file_write`, and a step budget equal to the owner's remaining steps. The only change from NEO-01B is context: at spawn the harness deep-copies the parent messages, copies the parent `files_read` and `files_changed` ledger, then appends the slice brief. A depth-1 clone that starts a grandchild forks its own spine the same way. Depth 0 is the owner, depth 1 is a clone that may delegate, depth 2 is the leaf and cannot delegate. The receipt lists `files_changed` as well as `files_read`. The signature event `hotfix_neo_delegate` records `source` (`harness` or `owner`), `capability` `full`, `context` `warm_spine`, `depth` 1 or 2, and `forked_messages`. After the owner reads `TASK.md` on a multi-file repo workspace, the harness starts auto-clone when the task names two or more unwritten source files, or the owner opened two or more source files with an empty diff, or the owner spent about 14 exploration steps with no source write. The owner keeps one slice and keeps working. Single-file local tasks (`solution.py` plus `TASK.md`) run at an agent headcount of one. The harness still decides whether a clone may start: no empty brief, no duplicate, at most 3 at once (1 on a local model), 6 per request, and none past 75% of the wall budget. Eval jail, the baseline-test freeze, and the parallel cap stay in force. Turn `neo_force_clones` off to restore neo-01a read-only depth-1 clones with the 12-step cap. A named cloud provider keeps the cap of 3 even when SAGE points `base_url` at the loopback TelemetryProxy; hostname alone is not treated as a local model.
- Any stop other than `done` appends `Stopped before finishing (...)` to the reply, including when earlier prose is already present. A timed-out model call is retried once if the trial wall still has room; a second timeout stops with `model_error`.
- The kernel imports nothing else from `hotfix_harness`. `session_factory.build_session` injects the model builder, pricing, redaction, and mode cards.
- Eval confines file tools and shell paths to the workspace plus a private `TMPDIR`. Any absolute shell path outside that sandbox is refused, including `/opt` and `/private`. Unquoted `..` and home `~` shell paths are refused when they leave that sandbox. A `..` inside a quoted string or heredoc is Python source, not a parent walk. After `cd lib`, a later `../calc.py` is resolved from `lib`. Host-walk patterns inside a heredoc are ignored. Quoted Python source may still contain `...`, array slices such as `[a/2,a/2,0]`, and math tokens such as `/dk` or `bandwidth ~ 6`. Eval `HOME` is the private `TMPDIR` when that directory does not contain the workspace. Answer-key fragments such as `.scicode_ref` are refused, and so are leftover temp names such as `sci_code-test.arrow.pkl`. Eval shell also refuses `find /`, `os.walk(`, and `os.sep`. On macOS, eval shell jobs run under `sandbox-exec` unless SAGE already applied the outer trial sandbox, so a script cannot open a host path that never appeared in the command string. The command-string scanner stays on under that outer jail, so `find /` is still refused. A bare `~` inside a heredoc body is not treated as a home path. The Darwin `xcrun_db` cache stays writable so `git` and `/usr/bin/python3` can run. System binaries under `/usr/bin`, `/bin`, and Homebrew stay allowed, and so do `/dev/null`, `/dev/stdin`, `/dev/stdout`, and `/dev/stderr`. The baseline manifest is frozen. Search skips `.git`. Shell runs with `pipefail`. Eval refuses `rm solution.py` and leaves other filenames alone.

## The two frames

NEO-04A sent one prompt and one tool list to both profiles, so its interactive redesign also changed what a scored eval session saw, and SAGE-50 fell. NEO-04B splits the request into a frame chosen by profile in `policy.py`:

- **Eval** uses the `classic` frame: the NEO-03A prompt, the tool names `read`, `search`, `edit`, `write`, `shell`, `job`, `delegate` in that order, the NEO-03A `delegate` and `write` descriptions, the NEO-03A instruction-file rule (first file, 6,000 characters), and the NEO-03A clone rule (the reply stops running clones). The kernel still works in its own `file_*` names; `canonical_name` maps either spelling in.
- **Interactive** uses the `delegate_first` frame: exactly the NEO-04A prompt, names, order, and rules. Clones may outlive an interactive reply, and a one-shot run collects them first.

`tests/test_neo_eval_parity.py` compares the eval frame with a golden copy rendered from the frozen `neo-03a` folder.

## The four switches

Each is off in both profiles until config turns it on (`neo_look_before_delegate`, `neo_read_before_overwrite`, `neo_ledger_shell_reads`, `neo_close_sweep`). They stay off until a SAGE slice shows they help.

- `look_before_delegate`: the first action of an owner turn cannot be `delegate`.
- `read_before_overwrite`: the first `write` over an existing file the agent has not seen is refused once.
- `ledger_shell_reads`: a file printed by `cat`, `head`, `tail`, `nl`, or `sed -n` counts as read in the ledger, so auto-clone and the named-file rules see it.
- `close_sweep`: at close, binary files the turn created that the task does not name are deleted, so a stray build product cannot stop a correct patch from applying.
