# `neo/` - the NEO-01D kernel

The whole harness in one sentence: an owner agent runs one loop with seven tools; slow commands and clones become jobs; finished jobs come back as notices at step boundaries; and a deterministic status render answers "what is it doing" without a model call.

NEO-01D adds one owner-loop seam on top of the NEO-01A kernel: land the write. The switch is `neo_land_write` (policy key `land_write`), default ON. Turning it off restores NEO-01A search and finish behavior.

```text
Harness = Agent Loop + Job Table + Notice Queue + Status Render
Agent   = Frozen Prefix + Capabilities + Message List
Job     = Identity + Owner + Live Facts + Receipt
```

## Files

| File | Owns |
| --- | --- |
| `agent.py` | The one loop (owner and clones), the model call adapter, notice delivery, the delegation gate, clone receipts, and the land-write gate |
| `jobs.py` | `JobTable`: shell jobs in their own process groups, agent jobs in threads, the supervisor and its kill reasons, notices |
| `tools.py` | The seven tools (`read`, `search`, `edit`, `write`, `shell`, `job`, `delegate`) and their schemas |
| `context.py` | The frozen system prefix, token estimate, and old-tool-result elision at the context cap |
| `policy.py` | `EVAL_POLICY` and `INTERACTIVE_POLICY` (the only profile branch), path confinement, child env, baseline test protection, the `land_write` switch |
| `session.py` | `NeoSession`, the surface the conversation engine drives |
| `status.py` | The `/status` render and the footer summary |
| `events.py` | Event record shapes shared with the TUI and the SAGE adapter |
| `prompt.md` | The one system prompt, shared by owner and clones |

## The loop

```python
# THE NEO AGENT LOOP
Define "run_agent", given [agent, rt, max_steps]:
    Build a fresh model client for this agent and bind it to the agent's cancel signal.
    Repeat:
        If the agent was cancelled, stop with a cancelled reason.
        If the wall or token budget is spent, stop with a budget reason.
        If the token budget fired, keep the last non-empty workspace diff.
        If the step limit is reached, stop with a step-limit reason.
        # Notices are the only way background work re-enters the conversation.
        Deliver finished jobs, clone receipts, warnings, and steering as one notice message.
        Elide old tool results if the context is past 80% of its cap.
        Call the model once, streaming text to the client.
        If the owner skipped an opened named file, record that skip receipt.
        If the model asked for tools:
            If search is blocked by an unwritten opened named file, refuse it and name the file.
            Otherwise run the tools, in parallel when they are all reads, and append their results.
            Continue with the next step.
        If this is the first attempt to finish and the finish check has a note:
            Append the note and continue.
        If the owner has clones still running, wait for a receipt and continue.
        Stop with a done reason and the model's last text as the reply.
```

## Land the write (NEO-01D)

Three harness acts, one switch:

1. After the owner reads a source file named by `TASK.md` or the task text, further `search` is refused until that file is written or the owner says `skip <file>`. The refusal names the unwritten file. A write or skip of an opened named file emits `hotfix_neo_write_commit`.
2. If eval expects a change and the workspace diff is empty, `done` is refused once and the owner is told to write. The 01A "say why no change is needed" escape is gone. The close record carries `empty_done_refused`.
3. If `token_budget` fires, the harness keeps the last non-empty diff and does not revert files. An empty workspace stays a loss. A budget death after a real write keeps that write, including restoring the last write if the owner reverted it. The close record carries `kept_last_diff`.

This member does not start clones, restate a BCB contract, or sync Terminal-Bench `/app`.

## Physics

- A shell command is never killed for being slow. After its foreground wait (default 20 s, at most 120 s) it keeps running as a job and its owner gets a notice when it finishes.
- A job dies only for a reason a person would accept: memory cap of its process group, firehose output cap, owner cancelled, session closed, or (eval only) the 600 s job cap.
- Clones are read-only copies of the owner (same prompt, `read` and `search` only, depth 1, 12 steps). The harness decides whether one may start: no empty brief, no clone of a clone, no duplicate, at most 3 at once (1 on a local model), 6 per request, and none past 75% of the wall budget. A named cloud provider keeps the cap of 3 even when SAGE points `base_url` at the loopback TelemetryProxy; hostname alone is not treated as a local model.
- Any stop other than `done` appends `Stopped before finishing (...)` to the reply, including when earlier prose is already present. A timed-out model call is retried once if the trial wall still has room; a second timeout stops with `model_error`.
- The kernel imports nothing else from `hotfix_harness`. `session_factory.build_session` injects the model builder, pricing, redaction, and mode cards.
- Eval confines file tools and shell paths to the workspace plus a private `TMPDIR`. Any absolute shell path outside that sandbox is refused, including `/opt` and `/private`. Unquoted `..` and home `~` shell paths are refused when they leave that sandbox. A `..` inside a quoted string or heredoc is Python source, not a parent walk. After `cd lib`, a later `../calc.py` is resolved from `lib`. Host-walk patterns inside a heredoc are ignored. Quoted Python source may still contain `...`, array slices such as `[a/2,a/2,0]`, and math tokens such as `/dk` or `bandwidth ~ 6`. Eval `HOME` is the private `TMPDIR` when that directory does not contain the workspace. Answer-key fragments such as `.scicode_ref` are refused, and so are leftover temp names such as `sci_code-test.arrow.pkl`. Eval shell also refuses `find /`, `os.walk(`, and `os.sep`. On macOS, eval shell jobs run under `sandbox-exec` unless SAGE already applied the outer trial sandbox, so a script cannot open a host path that never appeared in the command string. The command-string scanner stays on under that outer jail, so `find /` is still refused. A bare `~` inside a heredoc body is not treated as a home path. The Darwin `xcrun_db` cache stays writable so `git` and `/usr/bin/python3` can run. System binaries under `/usr/bin`, `/bin`, and Homebrew stay allowed, and so do `/dev/null`, `/dev/stdin`, `/dev/stdout`, and `/dev/stderr`. The baseline manifest is frozen. Search skips `.git`. Shell runs with `pipefail`. Eval refuses `rm solution.py` and leaves other filenames alone.
- The kernel line budget is 3100 in this staging tree. NEO-01A sat at 2700; the land-write seam needs the extra lines. The import boundary is unchanged.
