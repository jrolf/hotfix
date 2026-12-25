# Hotfix Coder Neo V5 (`hotfix neo-v5`)

Live, shippable Textual TUI bound directly to `SessionEngine` via `EngineBridge` (`bridge.py`), with zero imports from `interface.py`.

## Architecture

- `bridge.py`: Thread-safe `SessionEngine` listener. Buffers off-thread `message_update` text and thinking deltas and drains them on a 30ms UI timer; translates `tool_execution_start/end`, `hotfix_delegation_node`, `hotfix_mmu_telemetry`, `extension_ui_request`, `hotfix_turn_result`, and `*_changed` events into plain-dict UI events for `NeoV5App._on_ui_event`.
- `app.py`: `NeoV5App` and `launch_neo_v5(engine)` providing full parity (slash commands, steer/queue, Esc abort, Retract, seven-mode picker and `Shift+Tab` mode cycle, model/thinking pickers, sessions & history rebuild, logs, transcript copy, readiness & recovery cards).
- `kit.py`: Layered `Shift+Enter` handling (`NeoComposer._on_key`: protocol keys -> CoreGraphics `CGEventSourceFlagsState` modifier probe on local macOS -> `\`+Enter continuation), smooth bell-curve gradient `HeatLine`, and `SettingsModal` reading live credentials and environment info.
- `onboarding.py`: Shared DeepSeek V4.1-first `ModelChooser` (recommended card + collapsible `Pick a different model` + custom OpenRouter model id input, backed by `save_credential`, `verify_provider_connection`, and `engine.set_model`) and vertical `Theme` picker with live sample preview pane.
- `script.py`: Retained for `--shots` SVG captures. The historical `tests/test_neo_v5.py` suite was removed from the live unit battery. See [`docs/TESTING.md`](../../../../../docs/TESTING.md).

## Promoting V5 to Default

In `src/hotfix_coder/cli.py`, replace `from hotfix_coder.interface import launch_interface` with `from hotfix_coder.neo_v5.app import launch_neo_v5 as launch_interface`.

## Launch

```bash
hotfix neo-v5
hotfix neo-v5 --shots /tmp/neo-v5-shots
```
