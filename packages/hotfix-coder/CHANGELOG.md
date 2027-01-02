# Changelog (`hotfix-coder`)

## [Unreleased]

### Added

- `hotfix server status` prints budget, bots, and queue depth. `hotfix server doctor` prints the port, each bot's token and poll health, total memory, queue depth, and today's spend.
- The top bar has a satellite-dish Server icon. `/server` opens the Server area. An agent change writes a proposal card for the open window.
- `hotfix server key`, `hook`, and `send`. The Server area has Keys and Hooks pages.
- Take over and Continue in Coder share a conversation session with Telegram.
- Hold `Ctrl+Space` or `Cmd+Space` to dictate into the Neo V7 composer. The transcript lands at the caret for review before Enter. OpenRouter, ElevenLabs, and Deepgram are the providers. First-run setup offers dictation once. Settings has a Dictation tab, and `/voice` opens setup.
- Hotfix server: `hotfix-coder` pins the new `hotfix-server` package. The server stays off until a person turns it on.

### Changed

- Dictation pins `sounddevice==0.5.6`, `soundfile==0.14.0`, `cffi==2.1.1`, and `pycparser==3.13`. Both audio libraries are imported only when dictation runs. On Linux, capture needs the system package `libportaudio2`.
- The capabilities registry lists Deepgram. ElevenLabs now mentions transcription.

## [0.18.6] - 2026-12-31

### Added

- Hyperlog: `hotfix hyperlog on`, `hotfix --hyperlog`, and `HOTFIX_HYPERLOG=1` record one local diagnostic zip. Ordinary launches record nothing.
- `/cd` is on the Neo V7 slash list.

### Fixed

- A greeting no longer waits while NEO-06 walks the working folder.

## [0.18.5] - 2026-12-30

### Fixed

- At 80 columns the scripted probes open Chat History, New Chat, and Save Chat with slash commands, because the header keeps only Settings.

### Added

- First launch asks for a theme right after language. The tour pages are What Hotfix Can Do, Make Hotfix Yours, and YOLO by Default.
- Choose a Model is a one-row table with Chat with Hotfix and Test Again.
- Featherless and Venice appear in the provider list.
- Seven header icons replace the old Menu. Settings tabs are Model, Keys, Customize, Environment, Appearance.
- Chat History offers New Chat and Rename This Chat.
- Keys can add, edit, test, and delete the selected row.
- Shortcuts can filter, run, change a key, and reset.
- Routines keeps the standard top bar, Back, page tabs, and an in-place editor.
- Long user messages and older replies collapse with expand to see more.
- Clone lanes use their own color and a Parallel group.
- A next-step chip with an app action opens that control without sending a message.

### Changed

- The default theme is Flame. A saved crimson choice reads as Flame.
- The welcome line is Move FAST and FIX things.
- The user card says Edit. Undo lives on the rail as Undo Last Turn.
- The rail says Switch Session and Go To Dashboard. TEAM is gone.
- Hint lines, Stop, and the running composer no longer recommend Esc.

## [0.18.4] - 2026-12-29

### Changed

- The install and uninstall scripts live in `installers/`. The website and brand pages are maintained separately.

## [0.18.3] - 2026-12-29

### Added

- The three-line icon opens a Menu of every action. Logs stays on Ctrl+L and at the bottom of that Menu.
- Typing / shows matching commands. /help, /info, /theme, /copy, /keys, and a few common guesses now work.
- New Chat asks first when the current chat has messages.
- First launch walks a short tour and asks once before YOLO mode. How do I get a key? walks through OpenRouter.
- A question typed before a model is connected stays in the box and is sent after a connection succeeds.
- Hotfix Coder tells the agent what the app is and how to open Menu actions with `hotfix app`.
- A finished turn that changed files shows those names as links. CHANGES rows do the same.

### Changed

- Restore names the file, or the number of files, and the notice after a restore names what changed.
- Save Chat says where a file will be written.
- Done, Stopped, Session, Thinking, and the key card are translated.
- The live row always names the current step. Sending a message during a reply stops that reply and sends the new one.
- The model chip says No model until a connection is ready. The model picker marks checked models with a green check.
- Checking a model says Checking, then that the model is ready. A key card has Skip and, when the service is known, Get a key.
- After a routine is saved, the card stays open with Run now, See schedule, See runs, and Done.
- An empty Routines screen says to press n or ask in the chat.

### Fixed

- Review Changes shows every edit to a file, and a new file's added lines.
- History shows a short local time, and no longer uses the hidden environment note as a chat title.
- The waiting counter keeps counting when motion is off.
- View Logs keeps Esc close and Close on screen at 80 by 24.
- At 80 columns a 16-character chat name stays whole.

### Playtests

- Playtests now keep actions as they happen, prefer a control when a click finds the same words twice, and can switch harness inside a session.
- The simulated person remembers recent actions, sees the whole latest reply, and is interviewed as the user. Live sessions run with animation.
- First-launch draws give most people a key. `paste_key` types it without writing the key into a record.
- Stop reasons are `time_cap` and `turn_cap`, with a progressing or stalled detail, and each reply is timed from Send.
- `evidence`, `replay`, and `crawl` are playtest commands. Batches can run in lanes with a budget, a deadline, and resume.
- The outdated review and setup probes are repaired, the MCP stub speaks a real handshake, and `lantern_app` is a larger practice project.
- Playtest screen comparison keeps header changes and short flashes, so a theme cycle or a rename is not treated as a dead end.
- The unit-test battery ceiling is 5 minutes, up from 4.
- Each playtest action keeps the whole screen. Wide screens used to lose their top rows, which was behind the old wordmark miss.
- Playtests follow the new screen: a named live step is not mistaken for a changed screen by its counter, and no session opens a browser or a file manager on this computer.
- The scripted crawl closes the side panel after a rail click, and it does not treat an empty Send as a missed dialog.

## [0.18.2] - 2026-12-28

### Fixed

- One click on a Mode, History, or Harness row no longer shows an error.
- `hotfix uninstall` on a pip install also removes `hotfix-lite`.

### Changed

- Every library is pinned to the exact version this release was tested with, including ThoughtFlow 0.3.3.
- `hotfix doctor` checks that the installed libraries match those versions.
- The release gate builds its own Python 3.12 environment, runs the probes, installs the built wheels, and rehearses an update.
- The installers no longer install `tzdata` separately. It is one of the pinned libraries.

## [0.18.1] - 2026-12-28

### Changed

- **Default harness**: `neo-04b`. Eval sessions get the NEO-03A prompt, tool names, tool order, and clone rule back; interactive sessions keep every NEO-04A capability. `neo-04b` stays a working folder.
- **Reasoning log**: secrets are redacted before the model's thinking is written to the session log.

## [0.18.0] - 2026-12-27

### Added

- **Cards and controls for NEO-04A**: questions, plan approval, next-step buttons, key entry, quick replies while working, file restore, and launching a version you made.
- **`hotfix launch`**: starts a harness or version by name.

### Changed

- Hotfix Coder tells the agent about itself through its own identity document.

## [0.17.0] - 2026-12-26

### Added

- **Routines**: saved agent work that runs on demand, on a schedule, or after another routine. Say what you want and approve the card. See [`docs/ROUTINES.md`](../../docs/ROUTINES.md).
- **Routines dashboard (`neo_v7`)**: Overview, Routines, Runs, and Schedule, with a page for each routine and run, live progress, Stop, and Pause All. Opens from the new top-bar icon, the side panel, `/routines`, `/schedule`, or `/runs`, singular or plural.
- **`hotfix routines`**: the same actions from a terminal, a script, or an agent.
- **Skills reach every launch**: Hotfix Coder's own skills load on `neo-04a` in the full-screen interface and with `hotfix -p`.

### Changed

- **`neo-04a` is the default harness**: `neo-03a` plus the skill loader.
- **Uninstalling removes the routines entry**: `hotfix uninstall`, `hotfix nuke`, and the website's uninstall scripts all do.

## [0.16.5] - 2026-12-26

### Changed

- **`neo-03a` is the default harness**: the picker offers `neo-01c`, `neo-01f`, `neo-03a`, `neo-03c`, and `neo-03d`, and no build from before the NEO family. A retired pin starts the default.

### Fixed

- **`hotfix --version`**: names the harness that would run and the installed package versions.

## [0.16.4] - 2026-12-26

### Added

- **Hidden environment notice (`neo_v7`, classic, workbench)**: Coder attaches the live harness, model, and thinking level to the agent's first turn, and again when those change. The person still sees only what they typed.
- **Named top bar with New Chat, History, Review, and Save (`neo_v7`)**: hovering an icon shows its name, its shortcut, and what it does. The order is Shortcuts, New Chat, History, Review Changes, Save Chat, Logs, Settings, spaced so seven icons take about the room four used to.
- **New Chat (`neo_v7`)**: start in this window, or in a new window of the same size where the terminal allows it. The new window runs the same harness with its own session id.
- **Save Chat (`neo_v7`)**: copy the conversation, save it as Markdown, or save the full record as JSON, into Downloads (or the home folder) without overwriting anything. The full record includes tool output.

### Changed

- **Catchphrase (`neo_v7`, `neo_v6`)**: the splash and welcome tagline is now `Move fast and fix things`.
- **Review Changes is a top bar icon (`neo_v7`)**: it is dim until this chat has an edited file. The turn footer link and the side panel Review button are gone. The file list starts over with New Chat or History, and a resumed chat lists only edits made after it was resumed.
- **Copy Chat is now part of Save Chat (`neo_v7`)**: Ctrl+Y still copies the conversation at once. The header clock is hidden, not clipped, when the whole time does not fit.
- **One-row scrolling (`neo_v7`, classic, workbench)**: the smallest wheel move is one row on every Hotfix Coder TUI surface. A duplicate wheel event from one physical notch is dropped so a notch no longer jumps two rows.
- **User-card actions (`neo_v7`)**: Undo, Edit, and Copy Msg on a sent message are icons in the top-right of the card, with hover names.
- **Work stretches (`neo_v7`)**: hop-0 thoughts and tools stay visible while a turn runs, then fold to one summary line after the agent replies. The stretch stays expandable.

## [0.16.3] - 2026-12-25

### Fixed

- **Side panel beside the chat (`neo_v7`)**: the left rail stays in the layout at every width, narrows below 120 columns, and remembers whether it is open.
- **One click selects a picker row (`neo_v7`)**: Mode, Model, Resume, and Harness pickers select on the first click, the same as Enter.
- **Setup choices on a small window (`neo_v7`)**: the Cloud API and Local Server cards stack when the window is under 100 columns or 30 rows, so both buttons stay on screen.
- **Skipping setup with no model (`neo_v7`)**: Skip shows one Connect Model prompt, hides Retry Last when it cannot work, and does not post a failed certification.
- **Undo after steering (`neo_v7`)**: when a message was sent mid-run, Undo on a later message removed the steer and its reply as well. It now removes only that message and what follows it.
- **Untested models in the picker (`neo_v7`)**: an uncertified row is marked `(not tested)` in the name cell, and the price columns stay in view.

### Added

- **Edit a sent message (`neo_v7`)**: each message has an Edit button beside Undo. It puts the message back in the composer. Send continues the chat from the edited message, and Cancel or Esc leaves the chat as it was.
- **Session links on the side panel (`neo_v7`)**: the rail now offers New chat and Resume a session.
- **Playtest probes (`playtest`)**: `python -m hotfix_coder.playtest probes` runs the scripted Neo V7 regression checks.

### Changed

- **Settings says a choice was saved (`neo_v7`)**: after a language, theme, rail, density, or motion choice, Settings shows `Saved. Esc returns to the chat.` Closing Settings returns focus to the composer.
- **Harness switching (`engine_client`, `cli`)**: a harness that cannot reach the current model is refused with one sentence, and the current model carries across a switch.

## [0.16.2] - 2026-12-24

### Fixed

- **Idle CPU (`neo_v7`)**: decorative motion rests when the terminal is unfocused or after 30 seconds without input, and the stream drain sleeps while nothing is streaming.
- **December 24 playtest (`neo_v7`)**: theme preview then confirm with Esc restoring, one-word theme names, a model step after every key check, a condensed welcome wordmark that stays at the top of the chat, bulleted next-step rows (a list written into the reply becomes rows), Review changes only on turns that changed files, icon-only top bar buttons, content-height setup cards, and a masked key prompt that closes when you type instead.
- **Local server naming**: the local preset is `MLX` on port 8080.

### Added

- **Harness badge and live switch (`neo_v7`)**: the top bar names the running generation, and choosing another one moves the saved conversation, model, mode, and thinking level to it without restarting. A harness that cannot start leaves the current one in place.
- **Hosted generations (`engine_host.py`, `engine_client.py`)**: the installed interface runs another generation's harness in a child process over JSON lines. `scripts/check_hosted_generations.py` opens every registered generation.
- **Found connections at first run (`neo_v7`, CLI)**: first-run Neo V7 opens on connections already usable on this machine when any are found. `hotfix setup` offers the same connections as lettered choices above the unchanged numbered menu.
- **Browser sign-in in Neo V7 (`neo_v7`)**: the OpenRouter key step offers a quieter browser sign-in link under the paste field. The returned key is saved only after certification.

### Changed

- **A pinned or `--harness` generation opens in the installed interface**: the full-screen `hotfix` no longer runs that folder's copy of the TUI. Headless, RPC, REPL, classic, workbench, and team runs still do.
- **`hotfix doctor` and the headless hint**: when the active route is not ready, both name a found connection that can run now.

## [0.16.1] - 2026-12-22

### Added

- **Certified connections in setup and the picker (`neo_v7`, CLI, classic UI)**: setup names a custom provider or uses the reduced address, then calls `connect_provider`. The model picker shows certified thinking levels, and can certify again or remove a provider or a model. An uncertified active model is certified in the background at launch.
- **Hover explanations on the top bar (`neo_v7`)**: each top-bar control shows a one-line tooltip on hover.
- **Vivid code colors tuned per theme (`neo_v7`)**: fenced code, new-file cards, diff cards, and the Review window use the active theme's code colors.

### Changed

- **Think chip and classic thinking cycle**: a model with no certified level shows `Think: NA`. The classic cycle walks the certified list and shows `NA` when that list is empty.
- **A click outside the setup box cancels setup (`neo_v7`)**: setup now closes on an outside click, like every other pop-up.
- **The Think chip shows only the level (`neo_v7`)**: the chip no longer appends extra wording after the level.
- **The mode chip is a solid block in the mode's color (`neo_v7`)**: Coder is a quiet steel blue.
- **Next steps are left-aligned under an `Optional Next Steps:` line (`neo_v7`)**: the header and every label start in the same column as the reply text.

### Fixed

- **Pop-up titles, step dots, and key hints no longer sit on a dark patch after the box fades in (`neo_v7`)**.

## [0.16.0] - 2026-12-20

### Added

- **Cerebras and Groq in setup (`neo_v7`)**: both appear under OpenAI in the cloud provider list, with key-page links. `hotfix setup` offers them too.
- **Models detected at key setup (`neo_v7/onboarding.py`)**: after a passing check, seven or fewer chat models are registered and the picking step is skipped. A longer list still opens the picker.
- **Two-pane model picker (`neo_v7/kit.py`)**: providers on the left, that provider's models on the right. A typed id is probed before it is saved. Refresh re-runs detection for the highlighted provider.
- **Thinking remembered per model (`neo_v7`)**: the Think chip, rail, and picker show the level the next request will send. The picker lists only that model's levels. A model with no levels shows `Think: none`.
- **Session names in the header (`neo_v7`)**: clicking the date renames the session in place. The resume list gains a Name column.
- **Mode offers (`neo_v7/transcript.py`)**: `ModeSwitchCard` is one sentence and two buttons. Plan approval clicks send the choice id. A next-step chip that names a mode switches, then sends.
- **Transcript model (`neo_v7/model.py`)**: every mounted transcript event is also a segment dict. Copy Msg, Undo, Fork, and quoting read that list. Live Copy Chat still uses the engine transcript.
- **Replies and thoughts split by Markdown block (`neo_v7`)**: a finished reply and an expanded thought render as one Markdown widget per block. Streaming still uses one document so the etch can append in place.
- **Service registry and capabilities guides (`skills/capabilities/`)**: 21 services in `services.json`, each with a secret name, key shape, key page, verify call, and guide under `skills/capabilities/services/`. Interactive sessions pass `skill_dirs` and `credential_slots` to the harness.
- **Key masking and grouped Keys screen (`neo_v7`)**: pasted API keys are masked in the composer and stored via the vault; Settings > Keys groups credentials by service category, and `/keys` help points to Settings > Keys.
- **Transcript window (`neo_v7/window.py`)**: a long conversation keeps one contiguous band of turns built around the reader and stands in for the rest with two spacers, so the scrollbar still covers the whole chat. Past four buffers a release removes the widgets and a restore rebuilds them from the model, so memory stays flat over thousands of turns. `transcript_window` turns it off; `transcript_buffer_lines` starts at 2,000.

### Changed

- **Long command output stays on the command (`neo_v7`)**: a spilled observation adds its line count to the specialist step or tool row that produced it. Click the row to preview the first 40 lines, and Copy Text copies the full saved file. The artifact path is no longer a chat card. A contract or other non-observation artifact still uses the existing card.
- **Plain launch runs V7C**: the installed package reports `HFX-V7C`. The picker also offers every other 7-series and 8-series generation, each from its frozen folder.
- **Connected means the model answered**: setup, `hotfix setup`, and the classic setup modal say a model is ready only after the wake check returns text containing `12`. A custom URL that answers, with a mistyped model id, stays on the setup step and saves nothing.
- **Cost text only when the price is known (`neo_v7`)**: the turn footer, the Session chip, and the rail cost block omit dollar amounts when a call had no price table and no provider-reported cost. A stated price of 0 still shows.

- **Cloud provider list is one line per row (`neo_v7/onboarding.py`)**: descriptions and "(Recommended)" are gone. Each named provider shows `key saved` in green or `no key` in red, starting at the same column. Custom shows no status.
- **Cloud and Local cards share one height (`neo_v7/neo.tcss`)**: both cards take the taller height and the button sits on the bottom row. The Cloud copy is shortened so translations wrap less.
- **Sidebar starts closed and is remembered (`neo_v7`)**: a new install hides the rail. Ctrl+B and Settings persist `neo_rail`, and the next launch restores it.
- **Mode names without READ ONLY / PLAN ONLY (`neo_v7`)**: the chip, welcome card, and mode picker show the mode name only. Guards are unchanged; the picker Promise column still explains them.
- **Next-step chips, one per line (`neo_v7/transcript.py`)**: each option is a full-width row. A long label ends in `...` on screen; the click still sends the full text.

## [0.15.1] - 2026-12-17

### Fixed

- **The model you pick is the model the first message calls (`neo_v7`)**: connecting Anthropic, Ollama, or another provider and choosing a model left the footer on that model while the turn still called the OpenRouter model from session start. The picker now lists providers that are set up, and the chip and the next turn stay on the same route.

## [0.15.0] - 2026-12-17

### Added

- **Harness picker (`neo_v7`)**: bare `/harness` and Settings > Model > Switch harness... open a table of every generation and local build (Harness, Status, Version, Current) with the running harness and the pin marked. Enter pins the row through `switch_harness`; a different harness resumes the conversation in it at once. Settings shows the running generation and the pin when they differ. New strings are translated in all six catalogs.
- **Generation bundles ship in the wheel (`hotfix_coder/generations/`)**: `scripts/release.py` writes one tested bundle per non-default generation, included through hatch `artifacts`.
- **`hotfix --harness <hfx-id>` and pinned generations at startup (`cli.py`)**: a session launch execs the pinned generation (or the one `--harness` names) from its folder, forwarding the original arguments. An explicit `--harness` that cannot run exits with an error; a stale pin warns and starts the default. Setup, doctor, update, and management commands (including `hotfix generation`) always run in the installed Hotfix.

## [0.14.7] - 2026-12-16

### Fixed

- **Playtest scripted agent reads past the live tail (`playtest/scripted.py`)**: since 0.14.3 an interactive turn ends with a `<live_tail>` mode notice sent as a user-role message, so scripted playtests answered "No script for" and the debrief lost claimed-but-missing files. The scripted agent now skips the live tail like the other harness control records.

### Changed

- **Adding a model starts at Cloud API or Local (`neo_v7/onboarding.py`)**: the add flow never assumes OpenRouter. Cloud offers OpenRouter, Anthropic, Google Gemini, OpenAI, DeepSeek, or a custom OpenAI-compatible URL; Local lists detected servers with their real status. A passing check lists the models the key or server can use (or type any id), and only then is anything saved, connection first and key second. Added from inside a session, it asks "Switch to <new> now" or "Keep <current>" and reopens the picker on the new row. Settings -> Model -> Add a model and `+ Add Model` in the picker both open it.
- **Model picker (`open_model_modal`, `TablePickerModal`)**: columns Model, Route, ID, price, Context from the catalog, with the Route naming the OpenRouter provider pin when there is one (`OpenRouter (primeintellect/fp8)`); the active row is always present and under the cursor; the filter has focus on open; unmatched text becomes a "Use: <route> - <model>" row; running local servers add the models they actually serve; picking the active route is a no-op.
- **Chip, rail, and welcome card follow the engine**: they read `current_model()` and apply the `model_changed` payload, so a switch shows in the same paint. Local routes read `local - <name>`.
- **`/model` prints its confirmation**: the composer reads the engine's `output` field.
- **Settings**: the Model tab shows the route marked "(local)" or "(cloud)" and an "Add a model..." action; Left/Right switch tabs unless a text field has focus.
- **`hotfix setup` cloud branch**: the CLI wizard adds Anthropic, Gemini, OpenAI, DeepSeek, and custom endpoints with the same check-then-save order.

## [0.14.6] - 2026-12-15

### Fixed

- **Neo V7 no longer exits when the agent edits a file**: the bridge sends diff lines as strings (`"+ new"`, `"- old"`), but `DiffCard` unpacked them as `(lineno, sign, code)` tuples that only the demo fixture produced, so every live `edit` raised `ValueError` in `DiffCard.on_mount` and Textual tore down the whole app. Diff lines are now strings everywhere (bridge, demo fixture, `DiffCard`, Review modal), styled by one shared `tokens.diff_line_style`. Context and gap lines also render as muted text instead of as deletions.
- **Jump to latest rests on the composer**: the pill's leftover one-row bottom margin is gone, so it sits directly on the text box as `test_jump_to_latest_above_composer` expects.

### Added

- **UI error containment (`NeoV7App._handle_exception`)**: once the screen is up, an exception inside any widget, timer, or handler is written to View Logs with its full traceback, shown as an error toast, and the widget that raised is hidden; the session, the agent's turn, and the composer keep running. Startup errors, headless runs (tests and `--shot`), and crash loops (more than 5 errors in 10 seconds) still exit as before so real breakage stays loud.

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
