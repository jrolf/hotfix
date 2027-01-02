# Changelog

All notable changes across the `jrolf/hotfix` workspace (`hotfix-harness`, `hotfix-coder`, and `hotfix-studio`) are documented in this file.

## [Unreleased]

### Added

- Hotfix server: a new `hotfix-server` package ships with Hotfix and does nothing until a person turns the server on.
- Neo V7 can attach text files and screenshots from the composer. A drop, a pasted path, or an empty paste of a clipboard screenshot stages a chip, and send gives the agent the file text or a reading of the image from the active model. Ctrl+V stays a text paste.

## [0.18.6] - 2026-12-31

### Added

- Hyperlog: `hotfix hyperlog on`, `hotfix --hyperlog`, and `HOTFIX_HYPERLOG=1` record one local diagnostic zip under `~/.hotfix/hyperlog/`. The sidecar samples the Hotfix process tree, the probe records Python stacks and file opens, and packing redacts secrets before the zip is written. Ordinary launches record nothing.
- NEO-06 keeps an async breadth-first cache of the working folder. The walk records the top of the tree first, maps files of 10 MB or more by size without reading them, and stops at 10,000 cached bodies or 240 MB. A turn, a tool, and a reply never wait for that cache. `/cd` is on the Neo V7 slash list. `neo_confine_to_workspace` can confine an interactive session; eval stays confined.

### Fixed

- NEO-06 no longer snapshots the workspace on the turn path. A second attempt copies only when it starts, and skips branching if that copy is unsafe.

## [0.18.5] - 2026-12-30

### Added

- `neo-05` is a second working folder: NEO-04B with every behavioral setting on one parameter surface. Spark (`neo-05a`), Flame (`neo-05b`), and Blaze (`neo-05c`) are profiles stamped from that tree. The tier names `hfx-spark`, `hfx-flame`, and `hfx-blaze` resolve to those ids. Nothing in this series is frozen, released, or made the default.
- `neo-06` is a third working folder: NEO-05 with a doubt meter, a second attempt, and a blind referee. Spark (`neo-06a`), Flame (`neo-06b`), and Blaze (`neo-06c`) are profiles stamped from that tree. Every tier has the mechanism; a tier is a threshold. A winner is chosen by blind model judgment from evidence, and the primary stands by default. Nothing in this series is frozen. The default harness is `neo-06b`. The tier names still point at the 05 variants.
- First launch asks for a theme right after language, then walks What Hotfix Can Do, Make Hotfix Yours, and the YOLO warning.
- Choose a Model is a table. Chat with Hotfix closes setup only after the highlighted model is certified.
- Featherless and Venice are named cloud providers.
- The header has seven icons. Settings opens on Model. Chat History can start a new chat or rename this one.
- Shortcuts is a command browser. A remapped key is saved.
- Routines keeps the top bar, a Back button, and an in-place editor. A schedule can say in 10 minutes, and a chain can wait.
- Long messages collapse. Clone lanes say Clone and group as Parallel.
- A next-step chip can open Settings or another app action at once.

### Changed

- The default theme is Flame. The welcome line is Move FAST and FIX things.
- Interactive thinking on the default harness is certified per model and prefers high.
- Successful connection checks stay in View Logs and leave the chat.
- Dialogs, Stop, and the composer no longer recommend Esc.

## [0.18.4] - 2026-12-29

### Changed

- The install and uninstall scripts live in `installers/`. The website and brand pages are maintained separately.
- Live language now uses slice, auto-clone, stage, and agent headcount. See `docs/TERMINOLOGY.md`.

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
- A stopped or interrupted reply is saved as the text that was on screen.
- The model chip says No model until a connection is ready. The model picker marks checked models with a green check.
- Checking a model says Checking, then that the model is ready. A key card has Skip and, when the service is known, Get a key.
- A plan card offers Approve and build, Change the plan, and Cancel.
- Search without a key fetches a public page first, then mentions a Brave Search key once.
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
- Searching a connected MCP service works on the default harness, `neo-04b`. The frozen `neo-04a` folder still has that crash, because a frozen folder is not edited in place.
- `hotfix uninstall` on a pip install also removes `hotfix-lite`.

### Changed

- Every library is pinned to the exact version this release was tested with, including ThoughtFlow 0.3.3.
- `hotfix doctor` checks that the installed libraries match those versions.
- The release gate builds its own Python 3.12 environment, runs the probes, installs the built wheels, and rehearses an update. `hotfix-lite` is built with the other three packages.
- After a publish, the release tags and the GitHub release are created before the PyPI install check. The Homebrew formula is written only after that check passes.
- The installers no longer install `tzdata` separately. It is one of the pinned libraries.

## [0.18.1] - 2026-12-28

### Changed

- **Default harness**: `neo-04b`. Eval sessions get the NEO-03A prompt, tool names, tool order, and clone rule back; interactive sessions keep every NEO-04A capability. `neo-04b` stays a working folder.
- **Reasoning log**: secrets are redacted before the model's thinking is written to the session log.

## [Unreleased]

### Added

- **`neo-04b`** (working folder): NEO-04A with the eval request frame and clone rule of NEO-03A. Interactive mode is unchanged. Four switches (`look_before_delegate`, `read_before_overwrite`, `ledger_shell_reads`, `close_sweep`) ship off.
- **Eval frame check**: a generation may name `eval_frame_parent` in `GENERATION.json`; `scripts/check_manifest.py` then refuses it when its eval prompt, tools, or clone rule drift from that parent.

## [0.18.0] - 2026-12-27

### Added

- **The capabilities manifest (`docs/HARNESS_MANIFEST.md`)**: the list of what every default harness must do. Releases now stop without a passing record.
- **NEO-04A does all of it**: web search and reading pages, safe key handling, MCP servers, questions, plans, next-step buttons, custom skills, rules, tools and agents, file restore points, separate copies for parallel writers, and `hotfix launch`.

### Changed

- **The word filter is off for now**: replies are no longer rewritten to avoid certain words.
- **Delegation reaches further**: `delegate` is the first tool, background agents can report back after the reply, and Hotfix answers you while it works.
- **Next-step buttons are not guaranteed**: in testing they followed finished work about 7 to 8 times in 10.
- **NEO-04A is not yet scored on SAGE**: its eval tools and prompt differ from NEO-03A, which stays in the picker.

## [0.17.0] - 2026-12-26

### Added

- **Routines (`hotfix-coder`, `hotfix-harness`)**: saved agent work that runs on demand, on a schedule, or after another routine. Say what you want in chat and approve the card. A dashboard shows every routine, run, and upcoming time, follows a run live, and stops one run or all of them. It opens from the new top-bar icon, the side panel, `/routines`, `/schedule`, or `/runs`. See [`docs/ROUTINES.md`](docs/ROUTINES.md).
- **Running while Hotfix is closed (`hotfix-coder`)**: after your first scheduled routine, Hotfix asks whether it may add one background entry to this computer. The macOS entry is tested end to end. The Linux and Windows entries have not been run on those systems yet.
- **`hotfix routines` (`hotfix-coder`)**: the same actions from a terminal or a script.
- **NEO-04A (`hotfix-coder`)**: NEO-03A plus a skill loader, so Hotfix Coder's own skills and yours in `~/.hotfix/skills` reach the agent.

### Changed

- **`neo-04a` is the default harness (`hotfix-coder`)**: `neo-03a` stays in the picker. NEO-04A is still being developed and will change in the next release.
- **Uninstalling removes the routines entry**: `hotfix uninstall`, `hotfix nuke`, and the uninstall scripts on hotfixcoder.com all do.

### Removed

- **`hotfix-harness chron` (`hotfix-harness`)**: replaced by `hotfix routines`. Nothing ever ran those jobs on a schedule.

## [0.16.5] - 2026-12-26

### Changed

- **Five shipped harnesses (`hotfix-coder`)**: a fresh install runs `neo-03a`, and the picker offers `neo-01c`, `neo-01f`, `neo-03a`, `neo-03c`, and `neo-03d`. Older generations stay in git history and in the private lab repository. A pin that names a retired generation falls back to the default. `--mode rpc` and `--team` run on the installed harness, because the NEO harnesses do not support them.
- **Only shipped harnesses are named (`hotfix-coder`, `hotfix-harness`)**: pickers, `/harness`, Settings, and launch notices list the five NEO harnesses. Builds from before the NEO family that an earlier release left on disk are no longer offered. The installed host library is now called `HOTFIX-HOST`, which appears only when it answers in place of a NEO harness.

### Fixed

- **`hotfix --version` (`hotfix-coder`)**: it names the harness that would run and the installed package versions, instead of the older numbers a harness folder was preserved with.

## [0.16.4] - 2026-12-26

### Added

- **Hidden environment notice (`hotfix-coder`)**: Coder attaches the live harness, model, and thinking level to the agent's first turn, and again when those change. The person still sees only what they typed.
- **Named top bar with New Chat, History, Review, and Save (`hotfix-coder`)**: hovering an icon shows its name, its shortcut, and what it does. The order is Shortcuts, New Chat, History, Review Changes, Save Chat, Logs, Settings, spaced so seven icons take about the room four used to.
- **New Chat (`hotfix-coder`)**: start in this window, or in a new window of the same size where the terminal allows it. The new window runs the same harness with its own session id.
- **Save Chat (`hotfix-coder`)**: copy the conversation, save it as Markdown, or save the full record as JSON, into Downloads (or the home folder) without overwriting anything. The full record includes tool output.

### Changed

- **Catchphrase (`hotfix-coder`)**: the splash and welcome tagline is now `Move fast and fix things`.
- **Review Changes is a top bar icon (`hotfix-coder`)**: it is dim until this chat has an edited file. The turn footer link and the side panel Review button are gone. The file list starts over with New Chat or History, and a resumed chat lists only edits made after it was resumed.
- **Copy Chat is now part of Save Chat (`hotfix-coder`)**: Ctrl+Y still copies the conversation at once. The header clock is hidden, not clipped, when the whole time does not fit.
- **One-row scrolling (`hotfix-coder`)**: the smallest wheel move is one row in Neo V7, the classic interface, and the workbench.
- **User-card actions (`hotfix-coder`)**: Undo, Edit, and Copy Msg on a sent message are icons with hover names.
- **Work stretches (`hotfix-coder`)**: hop-0 thoughts and tools fold to one summary line after the agent replies, and stay expandable.

## [0.16.3] - 2026-12-25

### Fixed

- **Side panel beside the chat (`hotfix-coder`)**: the left rail stays in the layout at every width, narrows below 120 columns, and remembers whether it is open.
- **One click selects a picker row (`hotfix-coder`)**: Mode, Model, Resume, and Harness pickers select on the first click, the same as Enter.
- **Setup choices on a small window (`hotfix-coder`)**: the Cloud API and Local Server cards stack when the window is under 100 columns or 30 rows, so both buttons stay on screen.
- **Skipping setup with no model (`hotfix-coder`)**: Skip shows one Connect Model prompt, hides Retry Last when it cannot work, and does not post a failed certification.
- **Undo after steering (`hotfix-coder`)**: when a message was sent mid-run, Undo on a later message removed the steer and its reply as well. It now removes only that message and what follows it.
- **Untested models in the picker (`hotfix-coder`)**: an uncertified row is marked `(not tested)` in the name cell, and the price columns stay in view.
- **Switching harness keeps the current model (`hotfix-harness`, `hotfix-coder`)**: a harness other than the default can now use Cerebras, Groq, and a local MLX server. If that harness cannot use the current model, Hotfix says so and stays where it is, instead of failing in the chat with a key error from the wrong host.

### Added

- **Edit a sent message (`hotfix-coder`)**: each message has an Edit button beside Undo. It puts the message back in the composer. Send continues the chat from the edited message, and Cancel or Esc leaves the chat as it was.
- **Session links on the side panel (`hotfix-coder`)**: the rail now offers New chat and Resume a session.
- **Playtest probes (`hotfix-coder`)**: `python -m hotfix_coder.playtest probes` runs the scripted Neo V7 regression checks.
- **`neo-03c` generation (`hotfix-harness`)**: frozen, registered, and selectable like the other Neo generations.
- **Lean install (`hotfix-lite`)**: a new package and `hotfix generation pack` for serverless artifacts. It is in the repository and is not published to PyPI.
- **Generations from a source checkout (`hotfix-harness`)**: a registered generation builds from `generations/<id>/` when no release bundle is present.

### Changed

- **Settings says a choice was saved (`hotfix-coder`)**: after a language, theme, rail, density, or motion choice, Settings shows `Saved. Esc returns to the chat.` Closing Settings returns focus to the composer.

## [0.16.2] - 2026-12-24

### Changed

- **The built-in local provider is `mlx` (`hotfix-harness`, `hotfix-coder`, `hotfix-studio`)**: it defaults to `http://localhost:8080/v1` and reads `MLX_API_KEY`. A saved setting that used the earlier provider id is not migrated; reconnect it with Add Model Connection, Local Server.
- **Interface feedback from the December 24 playtest (`hotfix-coder`)**: themes preview before they are kept and have one-word names, the model step always follows a key check, the welcome wordmark stays at the top of the chat, next steps are bulleted rows, Review changes shows only after edits, the top bar buttons are icons, and the setup cards are content height.
- **Where files go (`hotfix-harness`)**: a session has its own scratch folder under the Hotfix home, and in the home folder or another unchosen place Hotfix asks before leaving a loose file.

### Fixed

- **An unused window no longer burns CPU (`hotfix-coder`)**: the resting heat line, card borders, welcome ember, and setup splash now stop when the terminal loses focus or after 30 seconds without input, and the 30 ms stream drain sleeps while nothing is streaming. Running turns animate as before.
- **Keys (`hotfix-harness`, `hotfix-coder`)**: a chat message is never saved as a key, a key is checked before it is saved, the key prompt masks input, and a rejected search key is reported instead of returning no results.
- **Write permissions (`hotfix-harness`)**: a full path inside the workspace now allows that file.
- **Forge baseline git (`hotfix-harness`)**: a newly forged build disables background git maintenance, so deleting the build cannot race a rewrite of `.git`.

### Added

- **Switch harness generation mid-conversation (`hotfix-coder`)**: a badge beside the Hotfix Coder name shows the running generation. Clicking it, or `/harness`, continues the conversation in another one in the same window, and the choice is remembered for new launches. The default interface now runs every registered generation under itself, in a child process when it is not the installed harness.
- **`neo-01a` pins and switches like any other generation (`hotfix-harness`)**.
- **V8E and V8F generations (`generations/hfx-v8e`, `generations/hfx-v8f`)**: both are frozen, registered as experimental, and pinnable. Neither is scored yet.
- **Found connections at first run (`hotfix-harness`, `hotfix-coder`)**: first-run Neo V7, `hotfix setup`, `hotfix doctor`, and the `hotfix -p` hint offer cloud keys and live local servers already on the machine. One confirming click or lettered choice certifies the connection. A found key is used where it lives and is not copied. Discovery does not query the Keychain. `discover_ready_routes` is the shared inventory.
- **Browser sign-in in Neo V7 (`hotfix-coder`)**: the OpenRouter key step offers "Or sign in with your browser" under the paste field. `request_openrouter_oauth_key` returns the key in memory, and the key is saved only after a model answers.

### Changed

- **`hotfix doctor` and the headless hint (`hotfix-coder`)**: when the active route is not ready, both name a found connection that can run now.

## [0.16.1] - 2026-12-22

### Added

- **Certified model connections (`hotfix-harness`, `hotfix-coder`)**: a provider is saved only after a model answers the wake question. Certification sends one plain call and the seven thinking levels through the same request builder real turns use. Levels that answer are registered. When none answer and the model still works, thinking is `NA`. `/connections` and `hotfix connections` list, show, recertify, and remove a provider or a model. See [`docs/MODEL_CERTIFICATION.md`](docs/MODEL_CERTIFICATION.md).
- **Hover explanations on the top bar (`hotfix-coder`)**: each top-bar control shows a one-line tooltip on hover.
- **Vivid code colors tuned per theme (`hotfix-coder`)**: fenced code, new-file cards, diff cards, and the Review window use the active theme's code colors.

### Changed

- **`none` is a thinking level, and `NA` is the absence (`hotfix-harness`, `hotfix-coder`)**: the old spelling `off` is still accepted on input. Interactive turns read levels only from the certification record. The shipped catalog no longer lists `thinkingLevels`.
- **Unit-test doctrine and a time-bounded release gate**: [`docs/TESTING.md`](docs/TESTING.md) is the governing rule for the live three-package `unittest discover` battery, which must finish in under 4 minutes. Historical Textual pilots, scripted RPC conversations, and Studio child-process roundtrips left the default gate. Cheap remaining contracts are `unittest.TestCase` methods. `scripts/release.py` isolates `HOTFIX_HOME`, times each step, and packs frozen folders by hash without re-running their historical suites. `hotfix generation test` uses a 12-minute hang ceiling on the live tree.
- **A click outside the setup box cancels setup (`hotfix-coder`)**: setup now closes on an outside click, like every other pop-up.
- **The Think chip shows only the level (`hotfix-coder`)**: the chip no longer appends extra wording after the level.
- **The mode chip is a solid block in the mode's color (`hotfix-coder`)**: Coder is a quiet steel blue.
- **Next steps are left-aligned under an `Optional Next Steps:` line (`hotfix-coder`)**: the header and every label start in the same column as the reply text.

### Fixed

- **Pop-up titles, step dots, and key hints no longer sit on a dark patch after the box fades in (`hotfix-coder`)**.

## [0.16.0] - 2026-12-21

### Added

- **Cerebras and Groq, with live model detection (`hotfix-harness`, `hotfix-coder`)**: both providers appear in setup and in the catalog. After a passing check, seven or fewer chat models are registered and the picking step is skipped. The two-pane picker lists providers on the left and that provider's models on the right.
- **Thinking remembered per model (`hotfix-harness`, `hotfix-coder`)**: the Think chip, rail, and picker show the level the next request will send. A model with no levels shows `Think: none`.
- **Session names, mode offers, and a transcript model (`hotfix-coder`)**: clicking the date renames the session. Plan approval clicks send the choice id. Copy Msg, Undo, Fork, and quoting read the transcript segment list.
- **Transcript window (`hotfix-coder`)**: a long conversation keeps one contiguous band of turns around the reader, so memory stays flat over thousands of turns. `transcript_window` turns it off.
- **Service registry, key masking, and customization speeds (`hotfix-harness`, `hotfix-coder`)**: 21 services with guides, vault-backed key storage, and `/self` plus `/customize` for the three customization speeds.

### Changed

- **The installed harness is V7C (`hotfix-harness`, `hotfix-coder`)**: a plain launch reports `HFX-V7C`. The picker also offers every other 7-series and 8-series generation, each from its frozen folder.
- **Connected means the model answered (`hotfix-harness`, `hotfix-coder`)**: setup says a model is ready only after the wake check returns text containing `12`. A custom URL that answers, with a mistyped model id, stays on the setup step and saves nothing.
- **Long command output stays on the command (`hotfix-harness`, `hotfix-coder`)**: a spilled observation names the agent and tool call that produced it, and Neo V7 hangs that spill on the specialist step or tool row. Click the row to preview the first 40 lines. The artifact path is no longer a chat card.
- **Cost text only when the price is known (`hotfix-harness`, `hotfix-coder`)**: dollar amounts are omitted when a call had no price table and no provider-reported cost. A stated price of 0 still shows.
- **Setup and transcript polish (`hotfix-coder`)**: the cloud provider list is one line per row, the sidebar starts closed, mode names drop READ ONLY / PLAN ONLY, and next-step chips are one full-width row each.

## [0.15.1] - 2026-12-17

### Added

- **Frozen generation folders (`generations/`, `ext/version_forge.py`, `scripts/freeze_generation.py`)**: each scored generation keeps a full copy of its source and a `GENERATION.json` with the recorded `source_hash`. `read_generation_folder` verifies a folder and `forge_from_generation_folder` builds a side-by-side build from it, so old generations run without a rollback. `tests/test_frozen_generations.py` holds every committed folder to its hash and to the no-private-paths rule.

### Fixed

- **The selected provider is the one the next message calls (`hotfix-harness`, `hotfix-coder`)**: after connecting Anthropic, Ollama, or any other provider and choosing a model, the footer and the next turn were reading different copies of the session. The chip showed the chosen model while the call still went to the OpenRouter model captured at launch (`z-ai/glm-5.3`) and failed with a missing OpenRouter key. The call now follows the session, the picker lists providers that are set up, and the shipped OpenRouter default is DeepSeek V4.1 Flash.
- **`hotfix generation test` passes in a forged folder**: `ResolveLaunchBuildTests` used the forged folder as the installed package, and the Markdown scan walked the whole Hotfix home. Both now behave the same in a checkout and in a forged build.

## [0.15.0] - 2026-12-17

### Added

- **Every release ships every harness generation, with one pinned**: PyPI installs now carry V7A (the default), V7B, and V7C. `default_harness` holds a generation id, and a plain `hotfix` runs it. New installs and upgrades run `HFX-V7A` unless someone chose another, and an explicit choice survives upgrades. V7B and V7C run from their own folders, unpacked from bundles that the release built and tested from `generations/<id>/`, so they can be evaluated against V7A on equal terms. See [Harness generations](docs/README.md#harness-generations).
- **Harness picker in Neo V7 (`hotfix-coder`)**: bare `/harness` or Settings > Model > Switch harness... lists every generation with the running one and the pin marked. Choosing one pins it for the next launch and, when it differs, resumes the conversation in it right away.
- **`hotfix generation [list | use | forge | test]` and `hotfix --harness <hfx-id>`**: list and pin generations from the shell, launch one once without changing the pin, or build and test a generation from a git branch (how a new V7D starts).

### Fixed

- **Trace lookup no longer guesses (`hotfix-harness`)**: `lookup_trace` with a short prefix that matched more than one event id returned whichever came first. It now prefers an exact match, then a case-sensitive prefix, and reports every candidate when the prefix is ambiguous. The flaky test behind it is deterministic.

## [0.14.7] - 2026-12-16

### Added

- **Speech blacklist (`hotfix-harness`)**: interactive replies, steer replies, question cards, next-step chips, and saved plans drop a fixed list of 30 spellings, including a longer word that still contains one (so a form built by adding letters is out). Code fences stay as written. Eval sessions are unchanged.
- **Direct Anthropic, Gemini, OpenAI, and DeepSeek keys (`hotfix-harness`)**: native adapters for the Anthropic Messages API, Gemini `generateContent`, and the OpenAI Responses API give a direct key full tool use, thinking, and Stop. See [Models, Providers, and Local Servers](docs/LOCAL_MODELS_AND_QWEN.md).

### Changed

- **The built-in harness runs certified V7A again (`hotfix-harness`)**: three V7B changes had shipped since 0.14.1 without passing certification. They are reverted: the larger completion critic ceilings and failing-probe repair route, the builder and debugger output ceilings of 32768 tokens (back to 10240), and the shell-guard path masking with a per-trial `MPLCONFIGDIR`. New installs run `HFX-V7A` until another generation beats it on `SAGE-50-V1`. The V7B work is parked on branch `v7b`, and V7C on branch `v7c`.
- **Model switching overhaul (`hotfix-coder`, `hotfix-harness`)**: adding a model starts at Cloud API or Local, checks the connection live, lists the models it can use, saves only a working connection, then asks whether to switch now or keep the current model. The picker shows route, id, price, and context, keeps the running model under the cursor, takes typed ids, and only lists what the serving policy allows. The chip and rail follow every switch immediately.
- **OpenRouter settings and provider pins now apply (`hotfix-harness`)**: on the OpenRouter route, the output-token cap, sampling, and thinking effort were silently dropped, and the catalog's provider pin was never sent. Both now reach OpenRouter, so each catalog model is served by the provider and quantization it names, and the picker shows that pin in the Route column.

## [0.14.6] - 2026-12-15

### Fixed

- **Hotfix no longer closes when the agent edits a file (`hotfix-coder` 0.14.6)**: since Neo V7 became the default, every successful `edit` crashed the interface with `ValueError: too many values to unpack (expected 3)` in `DiffCard`, ending the session mid-turn. Diff lines now use one string shape from the engine bridge through the diff card, the Files rail, and the Review modal, and context and gap lines render as muted text instead of deletions.
- **Jump to latest rests on the composer (`hotfix-coder` 0.14.6)**: the pill sits directly on the text box with no stray gap row.

### Added

- **Interface errors no longer end the session (`hotfix-coder` 0.14.6)**: if a widget, timer, or handler raises once the screen is up, the full traceback goes to View Logs, an error toast names it, and the broken widget is hidden while the chat, the agent's turn, and the composer keep running. Startup errors, headless runs, and crash loops still exit so real breakage stays loud.

### Changed

- **Synchronized workspace release (`hotfix-harness`, `hotfix-studio` 0.14.6)**: aligned package versions to `0.14.6`.

## [0.14.5] - 2026-12-15

### Changed

- **First-run setup you can click through (`hotfix-coder` 0.14.5)**: a new install opens on the animated Hotfix wordmark with one Get Started button. Every setup step is a centered box with a filled main button (Continue, Connect, Start chatting), so a mouse alone gets from install to the first chat. The Connect step has a clear Connect button next to Enter, a Get a key button that opens openrouter.ai/keys, and the recommended model shown in one line with Change model beside it. After the key is confirmed the box says "Connected" and Start chatting drops straight into the composer.
- **Key check that explains itself (`hotfix-coder` 0.14.5)**: the OpenRouter check runs in the background with a visible "Checking..." state, so the screen never stalls. Shortened, partial, or empty keys are caught instantly with a message that says what to paste instead, and a rejected key shows the full reason plus how to fix it. If OpenRouter cannot be reached, a second Connect saves the key anyway.
- **Synchronized workspace release (`hotfix-harness`, `hotfix-studio` 0.14.5)**: aligned package versions to `0.14.5`.

### Fixed

- **Installer on a fresh Mac (`site/install.sh`)**: the final PATH check tells the truth, a watching terminal gets a login shell that finds `hotfix` on the next line, and the Command Line Tools install dialog no longer appears on a Mac without Apple's developer tools.

## [0.14.4] - 2026-12-15

### Added

- **Neo V7 languages (`hotfix-coder` 0.14.4)**: the interface speaks English, Latin American Spanish, Brazilian Portuguese, French, German, Japanese, and Simplified Chinese. `Ctrl+O` cycles the language and saves it, Settings can pick one directly, and the first launch asks once. The same choice tells the agent which language to reply in.
- **Reply language line (`hotfix-harness` 0.14.4)**: `SessionEngine.set_language` carries the choice across workspace switches and adds one `Language:` line to the interactive Zone 4 mode notice. English, unknown codes, Zone 1, Zone 2, and the eval profile stay byte-identical.
- **Jump to latest (`hotfix-coder` 0.14.4)**: scrolling up shows the pill again, floating over the bottom-left of the transcript just above the composer.
- **Synchronized workspace release (`hotfix-studio` 0.14.4)**: aligned package version to `0.14.4` alongside `hotfix-harness` and `hotfix-coder`.

## [0.14.3] - 2026-12-15

### Changed

- **Neo V7 is the default interface (`hotfix-coder` 0.14.3)**: running `hotfix` on a terminal now opens Neo V7 instead of the classic screen. Send stays Send, Stop lives inside the running turn (plus `Esc`), a message sent mid-turn gets an immediate side reply while specialists keep running (or recalls them so the strategist can replan), and clickable next-step chips appear only when the interface can draw them. The previous screen remains available as `hotfix --classic`.
- **Live steering and true next-step chips (`hotfix-harness` 0.14.3)**: `SessionEngine` accepts `declare_client_capabilities` (Neo V7 declares `next_steps` on attach) so `suggest_next_steps` is offered only to chip-capable clients, ends the turn on the chips call when a reply rides with it, and logs `hotfix_next_steps_shown` once chips reach the screen. Interactive strategist sessions also listen for mid-turn steering while tools or specialists run on a worker thread (`eval` profile unchanged).
- **Synchronized workspace release (`hotfix-studio` 0.14.3)**: aligned package version to `0.14.3` alongside `hotfix-harness` and `hotfix-coder` (`HFX-V7A`).

## [0.14.2] - 2026-12-11

### Added

- **Studio by default (`hotfix-coder` 0.14.2)**: a standard install includes Hotfix Studio. `hotfix studio` opens the browser IDE. Headless machines pass `--without-studio` to the installer.
- **Shared onboarding handshake & `@studio/` (`hotfix-harness` 0.14.2)**: moved provider verification, local probes, OpenRouter PKCE, and turn-failure classification into `hotfix_harness.onboarding` (re-exported by `hotfix_coder.onboarding`), added `@studio/` read-only package alias, and exposed `theme_catalog()`.
- **Studio parity UI & CodeMirror 6 (`hotfix-studio` 0.14.2)**: added Connect Model, tabbed Settings drawer, CodeMirror 6 editor, causal diff review, checkpoint timeline, and `hotfix-studio --doctor`.

## [0.14.1] - 2026-12-11

### Added

- **Uninstall and nuke (`hotfix-coder` 0.14.1, `site/`)**: `hotfix uninstall` removes the program and keeps `~/.hotfix`. `hotfix nuke` also deletes that directory. `site/uninstall.sh` and `site/uninstall.ps1` do the same before or after the package is installed. `--purge` on the scripts matches nuke. `uv` and the Python runtime stay installed. `hotfix-harness` and `hotfix-studio` stay at `0.14.0`.

## [0.14.0] - 2026-12-11

### Added

- **Zero-Friction Install & Step-0 Onboarding (`hotfix-coder`, `site/`, `scripts/release.py`)**: Added `SetupModal` quick wins (`Open openrouter.ai/keys`, cross-platform clipboard `sk-or-` paste/auto-detect, smart default OpenRouter model), `hotfix update` and `hotfix doctor` CLI subcommands, `site/` static website + `install.sh` / `install.ps1` zero-prerequisite `uv` + Python 3.12 bootstrappers, `scripts/deploy_site.py` S3 + CloudFront deployer, and scoped `scripts/release.py` README checks to source/package directories.
- **Synchronized Workspace Release (`hotfix-harness`, `hotfix-studio`)**: Aligned package versions to `0.14.0` alongside `hotfix-coder`.

## [0.13.0] - 2026-12-10

### Added

- **HFX-V7A Harness & Interactive Responsiveness (`hotfix-harness`)**: Added `EventStamp` 16-character event IDs with `<session_id>.events.jsonl` persistence and secret-redacted metadata export bundles, `find_trace` + Depth-0 `lookup_trace` self-inspection tool, interactive-only upfront acknowledgement and soft wall-clock timebox calibration (`eval` profile untouched), fast `<10s` abort via `TurnCancelled` polling with preserved partial memory, and live mid-turn user steering.
- **HotfixCoder.com TUI Polish (`hotfix-coder`)**: Updated minimalist single-row top bar (`HotfixCoder.com` + icon `Settings`, `View Logs`, and `Copy Chat` buttons), `SettingsModal` (`Environment`, `Model`, `API Keys`, `Preferences`), `LogsModal` with prominent `Export Logs`, `ShortcutsModal`, aligned `ModePickerModal`, universal modal `Close` + backdrop click-to-dismiss, `COLUMN_WIDTH = 108`, reordered `TurnFooter` with clickable `Trace: <id>`, and right-aligned attribution footer.
- **Synchronized Workspace Release (`hotfix-studio`)**: Aligned package version to `0.13.0` alongside `hotfix-harness` and `hotfix-coder`.

## [0.5.0a0] - 2026-12-08

### Added

- Unified the Hotfix ecosystem into a single MIT `uv` workspace housing three strictly decoupled, independently publishable PyPI packages (`hotfix-harness`, `hotfix-coder`, and `hotfix-studio`).
- **`hotfix-harness`**: Extracted the pure-Python cognitive engine (`thoughtflow>=0.3.1` + `numpy>=1.26` only, zero UI dependencies) with the 4-Zone Context MMU, Thin Strategist + 6 Clean-Room Specialists, Stage Clock, Draft Gate, 5-primitive `.hotfix/` extensibility, `SessionEngine`, Studio Protocol v2 JSONL `rpc/`, `hotfix migrate-tfc` credential migration, and pre-tuned `Qwen 3.8` / `Qwen 4` local inference profiles (`mlx-local`, `vllm`, `sglang`, `llamacpp`, `ollama`).
- **`hotfix-coder`**: Extracted the terminal client (`hotfix` and `hfx` executables) with the full-screen Slate & Warm Paper Textual interface, 12 color themes, 3-pane `--tui` workbench, Rich `--repl`, and `hotfix studio` entry-point delegation.
- **`hotfix-studio`**: Synthesized the zero-Electron browser IDE and multi-harness scratch worktree Arena (`hotfix-studio` and `hotfix studio`), featuring a standalone loopback LLM telemetry gateway, shared `hotfix_harness` sovereignty vault, `Hotfix` / `Pi` / `qwen-code` ACP / external CLI drivers, pre-turn git checkpoints, and local compute Control Room probes.

## [0.0.1a0] - 2026-12-08

### Added

- Pre-release PyPI namespace reservation build target (`0.0.1a0`) for `hotfix-harness`, `hotfix-coder`, and `hotfix-studio`.
