# Conversation layer (`tfc/conversation/`)

V4b's answer to "who owns the conversation": the harness does. This package holds the conversation state and behavior that every client shares, so the REPL, the Textual TUI, the JSONL RPC server, and the Harness IDE on top of it are all thin views with no conversation logic of their own. The full design, including the turn loop in Pseudo, is in [`docs/V4B_CONVERSATION_DESIGN.md`](../../docs/V4B_CONVERSATION_DESIGN.md).

## Modules

- [`turns.py`](turns.py): Plain functions the Strategist uses in the `interactive` profile. Profiles (`interactive`, `eval`) and `INTERACTIVE_CONFIG` (agent mode and YOLO policy by default, see below); session modes (`MODES` is `auto`, `agent`, `plan`, `ask`; `READ_ONLY_MODES` is `ask` and `plan`) and the mutating tools the read-only modes deny; the plan-approval constants and `render_plan_markdown`, which turns a proposed plan into the Markdown file saved under `.tfc/plans/`; control records (harness notices tagged `metadata={"internal": True}` so the model sees them but transcripts do not); `visible_messages` (one person message and one Strategist reply per turn, derived from memory); and the conversation brief the harness appends to every specialist contract.
- [`store.py`](store.py): Durable session records under `<HOTFIX_HOME>/sessions/<workspace key>/<session id>.json`, each holding the full ThoughtFlow `MEMORY` payload plus title, mode, turn count, and timestamps. Atomic writes, per-workspace folders.
- [`engine.py`](engine.py): `SessionEngine`, the one object every client drives. It owns the `StrategistSession`, the session id, persistence, a background turn worker with a follow-up queue, abort, answering `ask_user` questions, plan approval (answering "Build it" or `/build` to a pending plan switches the session to agent mode before the turn runs), mode changes, workspace switching (`set_workspace`, `/cd`, and `/pwd`), event fan-out, and the shared slash commands.
- [`terminal.py`](terminal.py): The REPL loop over the engine (`run_repl`), the plain-text renderer used when output is piped or `rich` is missing, multi-line input (end a line with `\`), and readline history. Ctrl-C aborts the running turn.
- [`rich_terminal.py`](rich_terminal.py): The "calm instrument panel" renderer used on a real terminal when the optional `rich` package is installed: a header card, a mode badge above the prompt, Strategist steps as single dim rows, each specialist as a small tree (a rounded corner with the role and its task, a rail of its steps, a closing corner with a check mark, its verdict, and its time), edits as colored diff panels, plans and questions as panels, a live status bar during the turn, and a cost footer after it. Glyphs exist only in rendered output; the source writes them as `\u` escapes. It also owns `PALETTE`, the Slate & Warm Paper colors shared with the full-screen interface; the fallback console sets a warm-paper base color, rules between turns, and a sky-teal color for typed input so user and agent text never match.

## How the pieces relate

```text
StrategistSession = memory + mode + tools + specialists (turn loop in tfc/roles/strategist.py)
SessionEngine     = StrategistSession + session id + store + worker + listeners
REPL              = SessionEngine + terminal.run_repl + (rich_terminal.make_rich_renderer or terminal.make_renderer)
TUI               = SessionEngine + tfc/tui/app.py
INTERFACE         = SessionEngine + tfc/tui/interface.py (default on a terminal)
RPC server        = SessionEngine + hotfix_harness/rpc/rpc_server.py (JSONL encoder)
```

`turns.py` has no imports from the rest of `tfc`, so `tfc/roles/strategist.py` can use it without a cycle. `engine.py` never imports the Strategist; it receives a session object.

## Events the engine adds

On top of the session's own telemetry, the engine emits `tfc_user_message {text}` before each turn, `tfc_turn_result {reply, suspended, aborted, error, mode, changed_files, metrics, turn_cost_usd}` after each turn (always, even on error), `queue_update`, `mode_changed {mode}`, `model_changed {provider, model}`, `thinking_level_changed {level}`, `theme_changed {theme}` (from `/theme` or the picker; `set_theme` persists it), `harness_switch {target, bin, sessionId, mode}` (from `/harness`; `switch_harness` saves the session and pins `default_harness`, then the client exits and `tfc.__main__.exec_pending_switch` execs the target build with `--resume`), `workspace_changed {cwd, previousCwd, sessionId}` (from `set_workspace`, `/cd`, or the Depth-0 `set_workspace` tool; the conversation keeps its session id and memory), and `session_changed {sessionId, title}`. `/copy` and `transcript_markdown()` produce the `## YOU` / `## HOTFIX` Markdown export the full-screen interface copies. In plan mode the Strategist's `propose_plan` tool also emits `tfc_plan {path, title, markdown}` and then suspends with a question of kind `plan_approval` (choices "Build it" and "Keep planning").

## YOLO by default

Interactive sessions start in agent mode and never stop to ask permission: `INTERACTIVE_CONFIG` sets `"policy_ask_as_allow": True`, so a tool call that the workspace policy marks `ask` simply runs. The person accepts responsibility for what they ask for. Hard `deny` rules still apply, and `/ask` and `/plan` remain the opt-in read-only modes. The `eval` profile is unchanged (`policy_ask_as_allow` is `False` in `tfc/config.py`).

## The renderer contract

Both renderers return `(listener, view)`. The engine calls `listener(event)`; the REPL reads `view["options"]` (choices of the pending question, so a bare number answers) and draws everything through the view: `header()`, `prompt()`, `continuation`, `notice(text)`, `show_transcript()`, and `close()`. Nothing in `run_repl` writes to the terminal directly, because a write around the rich live region would corrupt its redraw.

## Persistence switch

`SessionEngine(session, sessions_dir=None)` keeps everything in memory, which is what library callers and unit tests want. The CLI, TUI, and RPC entry points pass `store.default_sessions_dir()`.
