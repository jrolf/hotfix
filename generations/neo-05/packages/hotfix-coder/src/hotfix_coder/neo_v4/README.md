# Hotfix Coder Neo V4 Prototype (`hotfix neo-v4`)

Isolated Textual TUI prototype refining Neo V3 into a cohesive 140-column workstation layout with aligned transcript and composer geometry, live centered header clock, ambient idle HeatLine drift, inline session cost and spaced LinkedIn credit, elevated text-selection Copy/Quote bar, multi-line Shift+Enter composer ergonomics, enriched left-rail diagnostics, `+ Add New Model Connection` inside the model picker, and seven curated themes.

## Architecture & Files

- `tokens.py`: 7 curated palettes (`crimson`, `slate-neon`, `arcade`, `emerald`, `cobalt`, `rosewood`, `nordic`), 140-col stage width, monochrome `\u21af` shortcuts glyph, `NEWLINE_KEYS` / `is_newline_key`, and shortcut catalog.
- `neo.tcss`: Docked layout placing `#neo-selection-bar` and `#neo-dock` inside `#neo-stage-wrap`, 140-col caps, rounded-button corner rules, and expanded `ShortcutsModal` sizing.
- `kit.py`: `TerminalInputGuard` (`modifyOtherKeys` level 2 for Shift+Enter), `NeoComposer` (multi-line newline handling, `Ctrl+G` quote selection, history navigation), `HeatLine` (ambient idle drift + 15 FPS active sweep), `StatusChip`, `LinkChip`, `TablePickerModal` (with `+ Add New Model Connection`), `ShortcutsModal`, `LogsModal`, and `SettingsModal`.
- `transcript.py`: `UserMessage` / `ProseBlock` (`Copy Msg`), `CodeBlockCard` (`Copy Snippet`), `TurnFooter` (4-decimal turn cost without session cost), `ToolRow`, `ToolGroup`, `CrewCard`, `ApprovalCard`, `QuestionCard`, and `ThinkingCard`.
- `rail.py`: Enriched `ContextRail` (`MODEL`, `CONTEXT`, `DIAGNOSTICS`, `COST`, `CREW`, `CHANGES`).
- `onboarding.py`: Three-tier onboarding wizard reused both at startup and from `+ Add New Model Connection`.
- `script.py`: Deterministic scripted demo turns for interactive playback and `--shots` SVG captures.
- `app.py`: `NeoV4App` wiring top bar, live `HH:MM:SS` clock, selection bar, composer, rail, modals, and `--shots` export.

## Launch

```bash
hotfix neo-v4
hotfix neo-v4 --shots /tmp/neo-v4-shots
```
