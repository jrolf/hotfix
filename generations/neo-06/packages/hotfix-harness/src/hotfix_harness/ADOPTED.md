# NEO-01A adoption ledger

NEO-01A has two parts. The kernel (`src/hotfix_harness/neo/`) is written new. The compatibility shell around it is adopted from frozen folder `hfx-v8f` so the Hotfix Coder TUI, onboarding, model catalog, credentials, and generation tooling keep working without being rewritten. This ledger lists every adopted file, its source, and every seam edit. Paths are relative to `src/hotfix_harness/`; sources are relative to `generations/hfx-v8f/packages/hotfix-harness/src/hotfix_harness/`.

## Written new (kernel and shell entry points)

- `neo/` (events, policy, context, jobs, tools, agent, status, session, prompt.md, README.md): the elemental kernel. See `neo/README.md`.
- `__init__.py`: identity (`NEO-01A`, `neo-01a`, version 0.1.0) and the public exports.
- `__main__.py`: CLI entry. Same flags as V8F; RPC mode and `--team` are refused; JSON mode streams kernel events then `turn_result`.
- `session_factory.py`: `build_session` returns a `NeoSession`; management subcommands that NEO-01A does not carry (chron, import, evolve, team) print a refusal and exit 2; `inbox` supports `list` only. `_generation_subcommand` is copied from the V8F file of the same name.
- `tools/__init__.py`, `tools/common.py`: package-root helpers only (`harness_package_root`, `coder_package_root`, `studio_package_root`). The V8F tool suite is not adopted.
- `prompt/__init__.py`, `schedule/__init__.py`: docstring-only package markers (schedule exports `InboxStore`).

## Adopted verbatim (byte-identical to the source)

| File | Lines |
|------|-------|
| `config.py` | 968 |
| `relpath.py` | 70 |
| `llm_factory.py` | 1349 |
| `native_chat.py` | 1235 |
| `onboarding.py` | 1462 |
| `generations.py` | 439 |
| `ext/__init__.py` | 1 |
| `ext/version_forge.py` | 1060 |
| `ext/evolution.py` | 295 |
| `prompt/assemble.py` | 182 |
| `prompt/frontmatter.py` | 226 |
| `prompt/modes/` (README.md and seven mode cards) | 16 |
| `schedule/inbox.py` | 195 |
| `conversation/` (`__init__`, engine, modes, store, themes, turns, README.md) | 3009 |
| `sovereignty/` (`__init__`, capabilities, credentials, ledger, migrate, redact, secrets, trust, README.md) | 989 |
| `data/` (generations.json, models.json, README.md) | 798 |

The Hotfix Coder package (`packages/hotfix-coder/src`) is adopted from `generations/hfx-v8f/packages/hotfix-coder/src`, verbatim apart from the two Coder seam edits below.

## Seam edits

Seam edits are changes to adopted files that let the shell run on the NEO kernel. Each is at most 10 lines; anything larger would be a reason to adopt a leaf module or ask first.

- `conversation/engine.py` `set_escalation_posture` (4 lines): normalizes `auto`/`fast`/`deep` inline instead of importing `roles.strategist`, which is not adopted. The posture is stored and unused by NEO.
- `sovereignty/credentials.py` `web_stack_readiness` (5 lines): returns "this harness has no web tools" when `tools.web` is absent, instead of crashing the Coder's readiness line.
- `conversation/engine.py` `handle_slash` (3 lines): `/status` returns `session.status_text()` when the session has one, so the job table answers at once with no model call.
- Coder `rich_repl.py` `edit_diff_lines` (3 lines): also reads the NEO edit pair `old` / `new`, so the TUI shows the diff and line counts.
- Coder `cli.py` `main` (4 lines): `--team` and `--mode rpc` print one refusal line and exit 2, because NEO-01A ships neither a team mode nor an RPC server.
- `config.py` `role_max_output_tokens.strategist` (1 line): raised from 8192 to 32768. NEO has no builder role; the owner writes the code, and SciCode trials were cutting off at the V8F strategist cap.
- `data/models.json`: added `nvidia/nemotron-3.5-lightning` and `openai/gpt-oss-120b` with the SAGE pins, so those four-model cells get catalog maxTokens, cost, and routing.
- NEO kernel, after the first live SAGE slice: eval `child_env` keeps `GIT_CONFIG_KEY_*`; a length-cut reply is not treated as done; truncated tool-call JSON is rewritten before the next request; eval refuses `rm solution.py` and restores the file if a turn still deletes it.
- NEO kernel, after the diagnostic SciCode slice: eval confines paths to the workspace plus this trial's `TMPDIR` (not the whole macOS temp tree); `.sage_baseline_tests.json` is protected and restored; search skips `.git` even when the caller glob is `**/*`; search no-match text says `the workspace` instead of `.`; trajectory paths are workspace-relative.
- NEO kernel, after the second diagnostic slice: eval shell refuses host and sibling-temp paths; bash runs with `pipefail`; `job` treats id `None` as a list request.
- NEO kernel, after the third diagnostic slice: eval shell also refuses `..` and `~` paths that leave the workspace, so a trial cannot list or read sibling temp directories.
- NEO kernel, after the fourth diagnostic slice: `~0.48` and `...` in shell commands are not treated as paths; `rm test_solution.py` is not treated as deleting `solution.py`.
- NEO kernel, after the fifth diagnostic slice: `~` and `..` inside quoted Python source are not treated as shell paths, so `expected ~{-2.7}` no longer blocks verification.
- NEO kernel, after the DeepSeek first look: eval `HOME` is the workspace; shell refuses answer-key fragments such as `.scicode_ref` and `problems_test.jsonl`, including paths the model split across string concatenations.
- NEO kernel, after the DeepSeek host-walk look: eval shell refuses every absolute path outside the workspace, plus `find /`, `os.walk(`, and `os.sep`; leftover temp names such as `sci_code` and `verify_sage` are treated as answer-key fragments. System binaries under `/usr/bin`, `/bin`, and Homebrew stay allowed.
- NEO kernel, after the DeepSeek confined look: `/dev/null` is allowed; commas no longer start a fake absolute path such as `/2,0]`; eval `HOME` is the private `TMPDIR` so rustup does not write `.rustup` into the graded workspace.
- NEO kernel, after the DeepSeek slope look: a slash token whose first component is not a real host root, such as `/dk`, is not treated as a path.
- NEO kernel, after the DeepSeek scan.py look: eval shell on macOS runs under `sandbox-exec`, so a workspace script cannot open host answer keys. `bandwidth ~ 6` is not treated as a home path. Quoted `..` is refused.

## NEO-04A: the capabilities manifest upgrade

NEO-04A adds every capability in [`docs/HARNESS_MANIFEST.md`](../../../../../../docs/HARNESS_MANIFEST.md) on top of the kernel. Everything a person can reach beyond the loop lives in `extras/` (see `extras/README.md`). The kernel never imports it, and eval and bare sessions get none of it except the skills shipped with the harness.

Ported from the installed harness (`packages/hotfix-harness`), verbatim: `speech.py`, `sovereignty/vault.py`, and `data/secret_patterns.json`. Ported and adapted: `tools/web.py`, `tools/mcp_router.py`, `prompt/rules.py`, `prompt/identity_router.py`, `prompt/identity/`, `prompt/skills.py`, `prompt/skills_builtin/`, `extras/importer.py`, and the behavior (rewritten against the seam) of the question, plan, next-step, mode-offer, workspace, key, MCP, git tree, and home-folder tools. Written new for NEO: `extras/build.py`, `toolkit.py`, `interact.py`, `agents.py`, `capabilities.py`, `custom_tools.py`, `import_tool.py`, `identity.py`, `steer.py`, `restore.py`, `worktrees.py`, `selftools.py`, and `web_tools.py`.

Kernel and shell edits:

- `neo/tools.py` and `neo/prompt.md`: tools renamed and reordered with `delegate` first, and the delegation and server rules sharpened. These are the eval-visible changes.
- `neo/session.py`: the `extras` seam, suspension and resume, wake after background clones, and lane events.
- `neo/agent.py`: extra tools, write guard, checkpoint hook, isolated clone folders, collect-before-reply, and ending the turn when a call marked `rides_reply` came with the reply (the installed harness does the same for its next-step buttons).
- `neo/context.py` and `neo/policy.py`: the instruction-file cap and the outlive-reply switch.
- `conversation/`: engine members for keys, answers, capabilities, restore, and wake.

Two choices differ from the plan of record: file checkpoints are kept under `<hotfix home>/checkpoints/`, and the capability list is the engine member `list_capabilities`. Launching with `--coder`, and the Coder check on a forked version, rely on the installed harness.

## Written new for the Coder seam

- `tools/introspect.py` (about 55 lines): only the identity block of the V8F `build_self_introspection_report`, which the Coder's `/self` line reads (`harness_version`, `git_state`).

## Not adopted

The V8F tool suite (`tools/`, apart from the identity helper above), roles and strategist, RPC server, team mode, chron scheduler, importers, and the evolution runner's CLI surface. Clients that reach for them get a clear refusal rather than a missing-module crash.

## NEO-04B: eval parity with NEO-03A

NEO-04A changed the eval request: a new prompt, renamed and reordered tools, and a rule that made an eval reply wait for its clones. SAGE-50 on `qwen/qwen4-35b-a3b` fell from 40.19 to 35.67 AP against NEO-03A. NEO-04B keeps every NEO-04A capability in interactive mode and gives eval the NEO-03A frame. See `neo/README.md`, "The two frames".

- `neo/policy.py`: `frame` (`classic` in eval, `delegate_first` in interactive), `clones_at_reply` (`stop`, `collect`, `outlive`), and the four switches, all off.
- `neo/prompt_classic.md` and `neo/prompt_delegate_first.md` replace `prompt.md`.
- `neo/tools.py`: schemas are shown in the frame's names and order; the kernel keeps its `file_*` names.
- `neo/context.py`: the prompt and the instruction-file rule follow the frame.
- `neo/agent.py`: the clone rule follows the policy; the four switches.

Deviation from the NEO-04B plan: the plan said the eval clone rule would be restored and named `stop`, `collect`, and `outlive`. NEO-04A eval actually waited for clones (`collect`), so eval now uses `stop`, which is what NEO-03A did.
