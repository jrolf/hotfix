# Conversation layer (`tfc/conversation/`)

V4b's answer to "who owns the conversation": the harness does. This package holds the conversation state and behavior that every client shares, so the REPL, the Textual TUI, the JSONL RPC server, and the Harness IDE on top of it are all thin views with no conversation logic of their own. The current conversation behavior is described in [`docs/ARCHITECTURE.md`](../../../../../docs/ARCHITECTURE.md) and [`docs/MODES.md`](../../../../../docs/MODES.md).

## Modules

- [`turns.py`](turns.py): Plain functions the Strategist uses in the `interactive` profile. Profiles (`interactive`, `eval`) and `INTERACTIVE_CONFIG` (agent mode and YOLO policy by default, see below); session modes (`MODES` is `auto`, `agent`, `plan`, `ask`; `READ_ONLY_MODES` is `ask` and `plan`) and the mutating tools the read-only modes deny; the plan-approval constants and `render_plan_markdown`, which turns a proposed plan into the Markdown file saved under `.tfc/plans/`; control records (harness notices tagged `metadata={"internal": True}` so the model sees them but transcripts do not); `visible_messages` (one person message and one Strategist reply per turn, derived from memory); and the conversation brief the harness appends to every specialist contract.
- [`store.py`](store.py): Durable session records under `<HOTFIX_HOME>/sessions/<workspace key>/<session id>.json`, each holding the full ThoughtFlow `MEMORY` payload plus title, mode, turn count, and timestamps. Atomic writes, per-workspace folders. Beside each record sits `<session id>.events.jsonl`, an append-only log of everything the session did: every event stamped with a 16-character ThoughtFlow `EventStamp` (see below), plus `local_time`, `ts`, `session_id`, and `turn_index`. Also owns `redact_secrets`, which the export bundle uses so a credential can never ride along into a bug report.
- [`engine.py`](engine.py): `SessionEngine`, the one object every client drives. It owns the `StrategistSession`, the session id, persistence, a background turn worker with a follow-up queue, abort, answering `ask_user` questions, plan approval (answering "Build it" or `/build` to a pending plan switches the session to agent mode before the turn runs), mode changes, workspace switching (`set_workspace`, `/cd`, and `/pwd`), event fan-out and stamping, the event log, the metadata export (`export_metadata_bundle` / `export_metadata_json`), and the shared slash commands.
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

On top of the session's own telemetry, the engine emits `tfc_user_message {text}` before each turn, `tfc_turn_result {reply, suspended, aborted, error, mode, changed_files, metrics, turn_cost_usd, elapsed_s}` after each turn (always, even on error), `queue_update`, `mode_changed {mode}`, `model_changed {provider, model}`, `thinking_level_changed {level}`, `theme_changed {theme}` (from `/theme` or the picker; `set_theme` persists it), `harness_switch {target, bin, sessionId, mode}` (from `/harness`; `switch_harness` saves the session and pins `default_harness`, then the client exits and `tfc.__main__.exec_pending_switch` execs the target build with `--resume`), `workspace_changed {cwd, previousCwd, sessionId}` (from `set_workspace`, `/cd`, or the Depth-0 `set_workspace` tool; the conversation keeps its session id and memory), and `session_changed {sessionId, title}`. `/copy` and `transcript_markdown()` produce the `## YOU` / `## HOTFIX` Markdown export the full-screen interface copies. In plan mode the Strategist's `propose_plan` tool also emits `tfc_plan {path, title, markdown}` and then suspends with a question of kind `plan_approval` (choices "Build it" and "Keep planning").

In every mode whose `MODE_SPECS` entry has `next_steps=True`, the Strategist's `suggest_next_steps` tool emits `hotfix_next_steps {steps}` (2 to 5 short labels, usually 3) and does not suspend. Clients that understand it (Neo V7) draw the steps as clickable chips under the finished turn; the rest ignore it. When the person asks an identity question, the Strategist appends the matching `prompt/identity/` document as an `identity_context` control record before the turn (see [`prompt/identity/README.md`](../prompt/identity/README.md)).

## Event stamps, the session log, and the export bundle

Every event the engine fans out is stamped once, before any listener sees it, with an identity block:

```text
event_id    16-character ThoughtFlow EventStamp (EventStamp.stamp), time-first and sortable
ts          float Unix time, the authority on order inside one tenth of a millisecond
local_time  "YYYY-MM-DD HH:MM:SS" in the machine's local zone
session_id  the conversation the event belongs to
turn_index  1-based turn number, the same for every event of one turn
```

The stamp is the handle a person quotes. The interface prints it at the end of an `AgentTurn` footer, and `engine.turn_event(index)` reads it back from the log, so the same id survives a resume and a repaint.

The stamped records are appended to `<session id>.events.jsonl` next to the session record. What is written is deliberately narrower than what is fanned out:

- `message_update` deltas are **not** logged. A turn emits hundreds and the reply is already in the turn result.
- Reasoning **is** logged, once per turn, as a single `hotfix_reasoning` record with the full text and a `chars` count. It is written directly, never fanned out, because clients already draw reasoning from the live deltas.
- `tfc_*` records are **not** logged. Each one is the same moment as a `hotfix_*` record under an older name, so logging both would double every line.

`engine.export_metadata_bundle(client_versions=...)` returns the whole run as one JSON-serializable dict: `format` (`hotfix-export/1`), `exported_at`, `versions` (harness and generation, ThoughtFlow, Python, plus whatever the client passes in for itself), `session` (id, cwd, mode, profile, turns, record and events paths, and the config with credentials redacted), `metrics`, `last_result`, the full ThoughtFlow `MEMORY` payload, and `events`. `transcript_markdown()` stays the human reading copy; this is the machine copy for another agent or a bug report. `redact_secrets` walks the config and replaces anything credential-shaped (`*_api_key`, `*token`, `password`, `secret`, or a value with a known key prefix) with `[redacted]`, while leaving counters such as `prompt_tokens` and `max_tokens` readable.

## YOLO by default

Interactive sessions start in agent mode and never stop to ask permission: `INTERACTIVE_CONFIG` sets `"policy_ask_as_allow": True`, so a tool call that the workspace policy marks `ask` simply runs. The person accepts responsibility for what they ask for. Hard `deny` rules still apply, and `/ask` and `/plan` remain the opt-in read-only modes. The `eval` profile is unchanged (`policy_ask_as_allow` is `False` in `tfc/config.py`).

## The renderer contract

Both renderers return `(listener, view)`. The engine calls `listener(event)`; the REPL reads `view["options"]` (choices of the pending question, so a bare number answers) and draws everything through the view: `header()`, `prompt()`, `continuation`, `notice(text)`, `show_transcript()`, and `close()`. Nothing in `run_repl` writes to the terminal directly, because a write around the rich live region would corrupt its redraw.

## Persistence switch

`SessionEngine(session, sessions_dir=None)` keeps everything in memory, which is what library callers and unit tests want. The CLI, TUI, and RPC entry points pass `store.default_sessions_dir()`. Unit tests that exercise this engine follow [`docs/TESTING.md`](../../../../../docs/TESTING.md): in-process fakes, no painted screen, no multi-turn RPC conversation in the default battery.
