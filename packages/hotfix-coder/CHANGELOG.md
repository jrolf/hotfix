# Changelog (`hotfix-coder`)

## [0.14.5] - 2026-12-15

### Changed

- **Neo V7 first-run setup (`neo_v7/onboarding.py`)**: new installs start on a welcome splash (animated wordmark, Get Started). Language, route, connect, and theme steps sit in one centered, bordered box that fits 80x24 and up, each with a filled main button so every step works by mouse. The Connect step shows the key field, a Connect button, the recommended model with Change model, and Get a key (opens openrouter.ai/keys). A confirmed key retitles the theme step "You're connected" and Start chatting focuses the composer. A stray click outside the box no longer closes setup.
- **Background key check**: OpenRouter verification runs in a worker with a "Checking..." state and ignores repeat clicks. `openrouter_key_problem` catches empty, shortened (`...`), wrong-prefix, and too-short keys before any network call; a rejected key shows OpenRouter's reason plus what to do; an unreachable OpenRouter offers one retry and then saves the key. Pressing Back during a check drops the late answer.

## [0.14.4] - 2026-12-15

## [0.14.4] - 2026-12-15

### Added

- **Neo V7 multi-language support (`i18n.py`, `locale/*.json`)**: added full interface localization for `en`, `es-419`, `pt-BR`, `fr`, `de`, `ja`, and `zh-Hans`, live in-place `relabel()` switching, `Ctrl+O` language cycling, a `LANGUAGE` picker in `Settings` -> `Appearance`, an animated first-run greeting and language step in `OnboardingScreen` with live preview behind the modal, `--language <code>` CLI/shot override, and `11_language_greeting.svg` in `--shots`.

### Fixed

- **Jump to latest**: the pill shows again when you scroll up. It floats over the bottom-left of the transcript, one row above the composer, instead of being clipped inside the composer dock.

## [0.14.3] - 2026-12-15

### Changed

- **Neo V7 is the default interface**: `hotfix` on a terminal now opens Neo V7 (`hotfix neo-v7` still works; the previous screen stays available as `hotfix --classic`). Send stays Send for the whole run, Stop lives as a quiet link inside the running turn (plus `Esc`), a message sent mid-turn shows a live steer card with the strategist's side reply while specialists run, welcome modes use one line or a fixed 4 + 3 split, and Neo V7 declares `next_steps` on attach and logs `hotfix_next_steps_shown` once chips are on screen.

## [0.14.2] - 2026-12-11

### Added

- **Studio by default**: `hotfix-studio` is a normal dependency, so `hotfix studio` opens the browser IDE after a standard install. `install.sh --without-studio` and `install.ps1 --without-studio` leave it out and write `~/.hotfix/no-studio`. `hotfix update` on a uv install removes Studio again when that marker is present.
- The setup handshake (provider verify, local probe, OpenRouter PKCE, and turn-failure classification) is re-exported from `hotfix_harness.onboarding`. The terminal wizard, clipboard, doctor, and uninstall stay in this package.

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
