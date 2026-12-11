# Changelog (`hotfix-coder`)

## [0.14.1] - 2026-12-11

### Added

- **Program removal**: `hotfix uninstall` removes the program and leaves `~/.hotfix` so a later install wakes up with the same credentials and chats. `hotfix nuke` does that uninstall and then deletes `~/.hotfix`. Both print a plan and refuse to continue without `--yes` or a typed confirmation. `uv`, the Python runtime, shell startup files, and source checkouts stay in place.
- **OpenRouter 1-click sign-in**: browser OAuth PKCE from `hotfix setup` and the setup screen, with the pasted-key path still available.
- **Linux startup fix**: `tzdata` is a dependency, and the installers add it to the uv tool environment so a machine without system zoneinfo can import Hotfix.
- **Source links**: package metadata points at the public GitHub tree for this library.

## [0.14.0] - 2026-12-11

### Added

- **Step-0 Onboarding Quick Wins & CLI Diagnostics**: Added `Open openrouter.ai/keys` button, cross-platform clipboard `sk-or-` paste and auto-detect, smart default OpenRouter model selection in `SetupModal`, plus `hotfix update` and `hotfix doctor` CLI subcommands.

## [0.13.0] - 2026-12-10

### Added

- Minimalist top bar with `HotfixCoder.com` branding and separated `Settings`, `View Logs`, and `Copy Chat` buttons, plus `Shortcuts` modal and `Made with love by James Rolfsen` LinkedIn footer link.
- Added tabbed `SettingsModal`, searchable `LogsModal` with `Export Logs`, cleaner `ModePickerModal`, universal modal `Close` + backdrop click-to-dismiss, `COLUMN_WIDTH = 108`, collapsed `ThoughtGroup`, per-block `CodeBlockCard` copy, and reordered `TurnFooter` with clickable `Trace: <id>`.
- Wired live mid-turn steering echo and fast `<10s` turn abort handling in `InterfaceApp`.

## [0.5.0a0] - 2026-12-08

### Added

- Initial standalone terminal client package (`hotfix` and `hfx` executables) layered cleanly over `hotfix_harness.conversation.SessionEngine`.
- Added the default full-screen Slate & Warm Paper Textual interface (`interface.py`), 12 live-switchable color themes (`themes.py`), 3-pane `--tui` cognitive workbench (`workbench.py` + `state.py`), scrolling Rich calm-instrument REPL (`rich_repl.py` + `repl.py`), and `hotfix studio` plugin subcommand dispatch via `hotfix.subcommands` entry points.

## [0.0.1a0] - 2026-12-08

### Added

- Initial pre-release PyPI namespace reservation build for `hotfix-coder`.
