# `neo/` - the NEO-02A kernel

The whole harness in one sentence: an owner agent runs one loop with seven tools; slow commands and clones become jobs; finished jobs come back as notices at step boundaries; and a deterministic status render answers "what is it doing" without a model call.

NEO-02A keeps the NEO-02 stack: NEO-01C warm-spine clones, NEO-01D land-write (`neo_land_write`), and NEO-01F graded-tree delivery (`neo_graded_sync`). It adds one seam: workspace skills (`neo_skills`, default on).

At turn start the harness scans the workspace for general shapes (not task ids), injects a short catalog of skill names and one-line descriptions into the frozen prefix, and loads the full body of every skill whose trigger matches (capped so the prefix stays short). The agent may read any catalog skill by name through ``read`` on ``.hotfix/neo-skills/<name>/SKILL.md`` when a trigger missed. Builtin playbooks live under ``neo/skills/<name>/SKILL.md``. Interactive sessions also load ``~/.hotfix/skills`` and trusted project ``.hotfix/skills``. Eval ``--bare`` still loads NEO builtins. Turn ``neo_skills`` off to restore the neo-02 prefix. The signature event is ``hotfix_neo_skill`` with ``name``, ``trigger``, and ``reason``.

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
| `tools.py` | The seven tools (`read`, `search`, `edit`, `write`, `shell`, `job`, `delegate`) and their schemas |
| `context.py` | The frozen system prefix, token estimate, and old-tool-result elision at the context cap |
| `policy.py` | `EVAL_POLICY` and `INTERACTIVE_POLICY` (the only profile branch), path confinement, child env, baseline test protection, the `land_write` switch |
| `session.py` | `NeoSession`, the surface the conversation engine drives |
| `status.py` | The `/status` render and the footer summary |
| `events.py` | Event record shapes shared with the TUI and the SAGE adapter |
| `graded.py` | Terminal-Bench detection, mirror sync through `./tb_exec`, visible check, and the `hotfix_neo_graded_sync` event |
| `skills.py` | Workspace shape scan, skill catalog and triggered bodies in the prefix, virtual skill reads |
| `skills/` | Builtin operating manuals (`repo-with-tests`, `single-file-contract`, `contained-workspace`, `chained-substeps`) |
| `prompt.md` | The one system prompt, shared by owner and clones |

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
            Run them, in parallel when they are all reads, and append their results.
            Continue with the next step.
        If this is the first attempt to finish and the finish check has a note:
            Append the note and continue.
        If the owner has clones still running, wait for a receipt and continue.
        Stop with a done reason and the model's last text as the reply.
```

## Physics

- A shell command is never killed for being slow. After its foreground wait (default 20 s, at most 120 s) it keeps running as a job and its owner gets a notice when it finishes.
- A job dies only for a reason a person would accept: memory cap of its process group, firehose output cap, owner cancelled, session closed, or (eval only) the 600 s job cap.
- Land-write is on by default (`neo_land_write`). After the owner reads a named source file, further search is refused until that file is written or skipped. An empty eval `done` is refused once. A token-budget death keeps the last non-empty diff. Turn the switch off to restore 01C search and finish behavior.
- Graded-tree delivery is on by default (`neo_graded_sync`). On a Terminal-Bench workspace, a mirror edit refuses `done` once, then the harness syncs `container_workdir` into the container through `./tb_exec` and runs the visible check. Turn the switch off to restore 01C close behavior.
- Workspace skills are on by default (`neo_skills`). Shape-triggered bodies and a name catalog land in the frozen prefix; `hotfix_neo_skill` records each load. Turn the switch off to restore the neo-02 prefix. Ported 01C/01D/01F seams stay on.
- Clones are full agents when `neo_force_clones` is on (the NEO-02 default, inherited from NEO-01C): same prompt, `read`/`search`/`edit`/`write`/`shell`/`job`/`delegate`, and a step budget equal to the owner's remaining steps. The only change from NEO-01B is context: at spawn the harness deep-copies the parent messages, copies the parent `files_read` and `files_changed` ledger, then appends the slice brief. A depth-1 clone that starts a grandchild forks its own spine the same way. Depth 0 is the owner, depth 1 is a clone that may delegate, depth 2 is the leaf and cannot delegate. The receipt lists `files_changed` as well as `files_read`. The signature event `hotfix_neo_delegate` records `source` (`harness` or `owner`), `capability` `full`, `context` `warm_spine`, `depth` 1 or 2, and `forked_messages`. After the owner reads `TASK.md` on a multi-file repo workspace, the harness starts one parallel wave when the task names two or more unwritten source files, or the owner opened two or more source files with an empty diff, or the owner spent about 14 exploration steps with no source write. The owner keeps one slice and keeps working. Single-file local tasks (`solution.py` plus `TASK.md`) stay width 1. The harness still decides whether a clone may start: no empty brief, no duplicate, at most 3 at once (1 on a local model), 6 per request, and none past 75% of the wall budget. Eval jail, the baseline-test freeze, and the parallel cap stay in force. Turn `neo_force_clones` off to restore neo-01a read-only depth-1 clones with the 12-step cap. A named cloud provider keeps the cap of 3 even when SAGE points `base_url` at the loopback TelemetryProxy; hostname alone is not treated as a local model.
- Any stop other than `done` appends `Stopped before finishing (...)` to the reply, including when earlier prose is already present. A timed-out model call is retried once if the trial wall still has room; a second timeout stops with `model_error`.
- The kernel imports nothing else from `hotfix_harness`. `session_factory.build_session` injects the model builder, pricing, redaction, and mode cards.
- Eval confines file tools and shell paths to the workspace plus a private `TMPDIR`. Any absolute shell path outside that sandbox is refused, including `/opt` and `/private`. Unquoted `..` and home `~` shell paths are refused when they leave that sandbox. A `..` inside a quoted string or heredoc is Python source, not a parent walk. After `cd lib`, a later `../calc.py` is resolved from `lib`. Host-walk patterns inside a heredoc are ignored. Quoted Python source may still contain `...`, array slices such as `[a/2,a/2,0]`, and math tokens such as `/dk` or `bandwidth ~ 6`. Eval `HOME` is the private `TMPDIR` when that directory does not contain the workspace. Answer-key fragments such as `.scicode_ref` are refused, and so are leftover temp names such as `sci_code-test.arrow.pkl`. Eval shell also refuses `find /`, `os.walk(`, and `os.sep`. On macOS, eval shell jobs run under `sandbox-exec` unless SAGE already applied the outer trial sandbox, so a script cannot open a host path that never appeared in the command string. The command-string scanner stays on under that outer jail, so `find /` is still refused. A bare `~` inside a heredoc body is not treated as a home path. The Darwin `xcrun_db` cache stays writable so `git` and `/usr/bin/python3` can run. System binaries under `/usr/bin`, `/bin`, and Homebrew stay allowed, and so do `/dev/null`, `/dev/stdin`, `/dev/stdout`, and `/dev/stderr`. The baseline manifest is frozen. Search skips `.git`. Shell runs with `pipefail`. Eval refuses `rm solution.py` and leaves other filenames alone.
