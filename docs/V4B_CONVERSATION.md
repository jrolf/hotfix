# TF Coder V4b: conversational harness design

V4b makes Hotfix a conversational harness. The harness itself owns the conversation: memory, turn routing, clarifying questions, modes, and durable sessions all live in the engine. Every client (the plain REPL, the Textual TUI, the JSONL RPC server, and the Harness IDE on top of it) is a thin view over the same session engine and the same event stream. Nothing about the conversation is simulated in a client.

V4b is a copy-forward of V4a. The V4a stage clock, per-call ceilings, contract-literal builder, and green closure are unchanged and still govern every edit. What changes is who talks to the user and how a turn is shaped.

## Two profiles

The engine runs in one of two profiles, held in `config["profile"]`.

- `interactive` is the profile for people. The REPL, the TUI, `-p` one-shot prompts, and `--mode rpc` all start in it (the CLI sets it unless `--profile eval` is passed).
- `eval` is the V4a behavior, byte-for-byte: regex turn routing, the single-specialist fast path, the five control tools, and the user-role completion gate notice. It is the library default, so the HARNESS eval wrapper (which builds a `StrategistSession` directly) and the 81 inherited tests keep V4a behavior without any change. When V4b is registered in HARNESS, the wrapper should still pass `profile: "eval"` explicitly so the choice is visible in the trial config.

The interactive profile also turns off the per-call wall ceiling (`per_call_ceiling_enabled: false`). The ceiling was tuned for a 600-second eval wall; in a conversation there is no wall, and a 45-second cap would cut off a slow model in the middle of a long answer. The per-call `llm_call_timeout` stays as the backstop.

## The Strategist owns every interactive turn

In the interactive profile there is no fast path and no regex router. Every user message goes to the Strategist, and the Strategist writes every reply the user sees, including after a delegation. A specialist's prose is evidence for the Strategist, never the reply itself.

To answer simple questions without a delegation round trip, the interactive Strategist gains bounded read-only workspace tools: `read_slice`, `grep`, `find`, `ls`, and `repo_map`. They are the same tools the scout uses, with the same artifact spill for large reads. The Strategist still holds no edit, write, or shell tool; changes always go through `delegate_task` to a builder or debugger, so the V4a verification machinery still governs every edit.

```python
# INTERACTIVE TURN LOOP
Define "_run_interactive_turn", given [user_prompt]:
    Where user_prompt is the raw text the person typed.

    Announce that the agent has started.
    Mint the one-turn human approval token from the raw text.
    If the text invokes a slash skill:
        # Forked skills would answer from a clean-room specialist; the Strategist must own the reply instead.
        Replace the text with the expanded skill prompt.
    If the session is waiting on a clarifying question:
        Record the text as the answer and clear the suspension.
    Record the person's message in the session memory.
    Snapshot the workspace tree so this turn's edits can be detected.
    Build the Strategist with its control tools, its read-only tools, and the interactive disposition.
    Tell the Strategist the current mode in its context.
    Run the Strategist until it replies, asks a question, or is aborted.

    # The completion gate only guards edits made in this turn; questions never trigger it.
    While this turn changed files without a passed verifier and gate retries remain:
        Add a gate control record to memory.
        Run the Strategist again.

    If the Strategist ended without any reply and did not ask a question:
        Add a reply-now control record to memory.
        Run the Strategist once more.

    If the Strategist asked a question:
        Use the question as the reply.
    Otherwise, if there is still no reply:
        Use a short notice that the Strategist ended without a reply.

    Flush artifacts, fold in the token stats, and announce that the agent has settled.
    Return the reply, the mode, the changed files, and the metrics.
```

Clarifying questions use the existing `ask_user` control tool. It suspends the memory and emits `extension_ui_request` with a stable `id`. The next message (a typed reply in a terminal, or an `extension_ui_response` over RPC) resolves the suspension and becomes the next user turn. The client never has to fabricate a "User answered dialog" prompt.

## Conversation brief for specialists

Specialists still start from a blank memory. In the interactive profile the harness, not the Strategist, attaches a conversation brief to every contract it dispatches: the most recent visible exchanges, newest last, each trimmed, within `conversation_brief_chars` (default 4000). The brief is labeled as read-only context so a specialist treats it as background, while the contract objective remains the instruction. Because the harness builds the brief, a follow-up such as "now do the same for the other file" reaches the builder with its referent intact even when the Strategist's contract paraphrase loses it.

## Control records instead of fake user messages

The harness sometimes needs to steer the model mid-turn: the completion gate, the reply-now nudge, and the MMU's length and ceiling recovery notices. These must reach the model as messages, but they are not things the person said. V4b stores them as control records: messages with `metadata={"internal": true, "control": <kind>}`. The model still sees them (the MMU compiles every message), while the visible transcript, the conversation brief, session listings, and resumed views all skip them. In the interactive profile the text also says plainly that it is a harness notice and not a message from the user. In the eval profile only the metadata is added; the text the model sees is unchanged.

## Modes: agent, plan, auto, ask

Each session has a mode, set with `/agent`, `/plan`, `/auto`, `/ask` in the REPL and TUI and `set_mode` over RPC. The mode is persisted with the session, and a resumed session keeps its saved mode.

- `agent` (default for interactive sessions): the person expects changes; the Strategist delegates edits without asking first.
- `plan`: read-only research that ends in a written plan the person approves before anything changes (see below).
- `auto`: the Strategist decides. It answers questions directly and only changes files when the person asks for a change.
- `ask`: read-only. The Strategist explains and inspects, but nothing in the workspace may change.

The read-only modes (`READ_ONLY_MODES` in `hotfix_harness/conversation/turns.py`: `ask` and `plan`) are enforced by the policy engine, not by the prompt. `PolicyEngine` carries a mode overlay that denies `edit`, `write`, `bash_scoped`, and `run_checks`. The overlay is checked before the `bare` shortcut, so a read-only mode holds even in a bare session, and it applies to every hop because specialists share the session's policy engine. The Strategist's `delegate_task` also refuses mutating roles in a read-only mode and says why, which keeps the refusal cheap and legible.

## YOLO: no permission prompts

The interactive profile assumes the person accepts responsibility for what they ask for and for what the agent does in response. There is no per-action approval anywhere in the terminal clients: `INTERACTIVE_CONFIG` starts sessions in agent mode and sets `"policy_ask_as_allow": True`, so a tool call that a workspace policy rule marks `ask` runs instead of failing. Hard `deny` rules and the read-only mode overlay still hold; `/ask` and `/plan` are how a person opts into caution. The eval profile keeps `policy_ask_as_allow` off, exactly as V4a behaved.

```python
# POLICY EVALUATION WITH A MODE OVERLAY
Define "evaluate", given [tool_name, args]:
    If the session mode denies this tool:
        Stop with a deny decision that names the mode.
    If the session is bare:
        Stop with an allow decision.
    For each bucket in deny, then ask, then allow:
        If a rule in the bucket matches the tool and its arguments:
            Stop with that bucket's decision and the rule's reason.
    Stop with an allow decision.

# HOW THE AGENT LOOP TREATS AN ASK DECISION
When a tool call gets an ask decision:
    If the session treats ask as allow:
        Run the tool as if it were allowed.
    Otherwise:
        Return an error to the model saying the policy requires explicit approval.
```

## Plan mode

Plan mode is for engineers who want to be deliberate: agree on the shape of the work with the agent before any file changes. It is owned by the harness, so the REPL, TUI, RPC server, and IDE all get the same flow. In plan mode the Strategist gains one extra tool, `propose_plan {title, overview, steps, risks}`, which exists only in the interactive profile while the session is in plan mode (tools are rebuilt every turn).

```python
# PLAN MODE, FROM REQUEST TO BUILD
When the person sends a request in plan mode:
    Let the Strategist research with its read-only tools and read-only specialists.
    Let the Strategist ask clarifying questions with ask_user when the request is ambiguous.
    When the Strategist calls propose_plan:
        Render the plan as Markdown with a title, an overview, numbered steps, and risks.
        Save it under the workspace at .hotfix/plans/<session id>-<n>.md.
        Emit a tfc_plan event carrying the path, the title, and the Markdown.
        Suspend the turn with a plan-approval question whose choices are "Build it" and "Keep planning".
        Stop the turn with a suspended result.

When the next message arrives while a plan is waiting:
    If the message is "Build it" or /build:
        Switch the session to agent mode.
        Run the turn as "Build it", so the Strategist builds the approved plan through its usual builder and verifier delegation.
        Stop with the build turn's result.
    Otherwise:
        Treat the message as feedback and stay in plan mode, so the Strategist revises the plan.
        Stop with the revised turn's result.
```

`/build` with no plan waiting prints "No plan is waiting for approval" and runs nothing. `get_state` reports `planPending` (the plan path, or empty).

## Durable sessions

A session is saved after every turn under `<TFC_HOME>/sessions/<workspace key>/<session id>.json`. The record holds the session id, the workspace path, a title (the first visible user message, trimmed), the mode, the created and updated times, and the full ThoughtFlow `MEMORY.to_json()` payload, so tool calls, control records, and a pending suspension all round-trip. The workspace key is a short hash of the absolute workspace path, so sessions from different repositories never mix.

- `tfc --resume` reopens the most recent session for the workspace; `tfc --resume <id>` reopens a specific one.
- `/sessions`, `/resume <id>`, and `/new` work in the REPL and TUI.
- RPC gains `list_sessions` and `load_session`; `new_session` now starts a fresh saved session instead of only clearing memory.

## One session engine for every client

`hotfix_harness/conversation/engine.py` holds `SessionEngine`, the one object every client drives. It owns the `StrategistSession`, the session id, persistence, a background turn worker with a follow-up queue, abort, question answering, mode changes, and event fan-out to any number of listeners. It also parses the shared slash commands, so `/ask` means the same thing in the REPL, the TUI, and (as `set_mode`) the RPC server.

```text
REPL      = SessionEngine + terminal renderer
TUI       = SessionEngine + Textual panes
RPC       = SessionEngine + JSONL encoder
IDE       = RPC client  + browser view
```

The terminal client is a single scrolling column, in the style of Claude Code but with its own look, a "calm instrument panel" (`hotfix_harness/conversation/rich_terminal.py`, used when the optional `rich` package is installed and output is a terminal; otherwise the plain renderer in `terminal.py`). It shows a header card with the workspace, model, and session; a colored mode badge above each prompt; Strategist tool steps as single dim rows; each specialist as a small tree with its steps on a role-colored rail and a closing line with its verdict and time; every edit as a red and green diff panel; plans and questions as panels with numbered choices; a live status bar during the turn (activity, elapsed time, context use, live cost, mode); and a footer after it (time, turn cost, session cost, changed files). Ctrl-C during a turn stops the turn instead of quitting. Every line the REPL prints goes through the renderer's view (`header`, `prompt`, `notice`), so nothing writes around the live region and corrupts its redraw.

The default client on a terminal is now the full-screen single-column Textual interface (`hotfix_harness/tui/interface.py`, palette "Slate & Warm Paper" shared with the Rich REPL through `PALETTE` in `rich_terminal.py`); `--repl` selects the scrolling Rich REPL. All three clients are thin views over the same `SessionEngine`. The Textual three-pane TUI (`--tui`) stays available as an optional three-pane dashboard over the same engine.

## RPC protocol additions

All existing Studio Protocol v2 commands keep working. V4b adds or changes these:

| Command | Effect |
| --- | --- |
| `set_mode` `{mode}` | Switch to `agent`, `plan`, `auto`, or `ask`; emits `mode_changed`. `get_state` lists the modes in `modes`. |
| `list_sessions` | Saved sessions for this workspace, newest first. |
| `load_session` `{sessionId}` | Replace the live session with a saved one; responds with its visible messages. |
| `new_session` | Start a fresh saved session; responds with the new id. |
| `extension_ui_response` `{id, value}` | Answers the pending question; becomes the next user turn. |
| `get_messages` | Now derived from session memory, so it survives resume. |
| `get_state` | Adds `mode`, `profile`, `sessionId`, and `harness: "tfc-v4b"`. `engine` stays `tfc-v3`, the protocol family Pi Studio keys on. |

New events: `mode_changed {mode}`, `session_changed {sessionId, title}`, and in plan mode `tfc_plan {path, title, markdown}`. `extension_ui_request` now carries an `id`; a plan approval also carries `kind: "plan_approval"` and `plan_path`. Answering it with "Build it" switches the session to agent mode and builds.

## The IDE as a client

The [Harness IDE](../../harness-ide/README.md) reaches V4b through its `JsonlDriver` (`harness_ide/harness_session.py`): it spawns `bin/tfc --mode rpc --cwd <workspace> --provider <endpoint> --model <model> --session-mode <mode>` (plus `--resume <id>`), forwards each typed message as one `prompt`, answers question cards with `extension_ui_response`, and maps `set_mode`, `list_sessions`, `load_session`, and `new_session` onto the buttons above the chat. The same driver serves Pi, and an ACP driver serves qwen-code, so the browser view is identical across harnesses and adds no conversational behavior. The IDE's session tests replay this design's scripted conversation through that driver using `tests/scripted_rpc_harness.py`.

## What stays the same

The eval profile, the four-zone MMU, the stage clock, the contract-literal builder, green closure, tiered verification, worktrees, the policy file format, hooks, skills, team configs, and every inherited test. The V4b conversation suite lives in `tests/test_v4b_conversation.py` and drives the RPC server with a scripted fake model through a repository question, a dependent follow-up, an edit, a "why" question, a clarifying question, an ask-mode refusal, and a save and resume, plus the YOLO default and a plan-then-build flow.
