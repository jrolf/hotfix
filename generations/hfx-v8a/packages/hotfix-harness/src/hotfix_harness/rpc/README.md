# Studio Protocol v2 & JSONL RPC Server (`hotfix_harness/rpc/`)

Implements TFC V2's backwards-compatible two-layer JSONL RPC bridge (`tfc --mode rpc`) consumed by `PI-CODER/studio/`:

- **Layer 1 (Pi Studio Wire Compatibility)**: Emits and answers every standard Pi Studio record (`prompt`, `abort`, `clear_queue`, `new_session`, `get_state`, `get_messages`, `get_session_stats`, `set_model`, `set_thinking_level`, `bash`, `extension_ui_response`, `agent_start`, `message_start`, `message_update`, `message_end`, `tool_execution_start`, `tool_execution_end`, `agent_settled`).
- **Layer 2 (TFC V2 Cognitive Workbench Extensions)**: Emits `tfc_work_graph`, `tfc_delegation_node`, `tfc_mmu_telemetry`, `tfc_artifact`, `tfc_verifier_gate`, `tfc_subagent_start`, and `tfc_subagent_end`, and answers `get_work_graph`, `get_specialist_trace`, `get_artifact`, `update_config`, and `undo_task`.

## V4b: a thin encoder over `SessionEngine`

Since V4b the server holds no conversation state. `StudioRPCServer` wraps a [`tfc.conversation.SessionEngine`](../conversation/README.md), maps its events to the records above, and maps commands to engine calls. The transcript returned by `get_messages` is derived from session memory, so it survives a resume. V4b adds:

- Commands: `set_mode {mode}` (`auto`, `agent`, `ask`), `list_sessions`, `load_session {sessionId}`. `new_session` now starts a fresh saved session and returns its id. `extension_ui_response {id, value}` answers a pending `ask_user` question and runs the answer as the next turn.
- Events: `mode_changed {mode}`, `session_changed {sessionId, title}`. `extension_ui_request` now carries an `id`; `agent_settled` adds `mode` and `changedFiles`.
- `get_state` adds `harness: "tfc-v4b"`, `version`, `sessionId`, `title`, `mode`, `modes`, `profile`, `isStreaming`, and `suspended`. `engine` stays `tfc-v3`, the protocol family Pi Studio keys on.

`run_stdio_rpc_server` persists sessions under `<HOTFIX_HOME>/sessions/` and accepts `resume` (`tfc --mode rpc --resume [id]`).

## Modules

- [`protocol_v2.py`](protocol_v2.py): Wire framing helpers and Layer 1 / Layer 2 payload normalizers.
- [`rpc_server.py`](rpc_server.py): `StudioRPCServer` and `run_stdio_rpc_server` over `stdin` / `stdout` JSONL.
