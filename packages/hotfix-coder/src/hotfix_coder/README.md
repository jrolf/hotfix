# Hotfix Coder Package (`hotfix_coder`)

Terminal user interfaces and CLI entry points (`hotfix` and `hfx`) built as thin views over `hotfix_harness.conversation.SessionEngine`.

## Modules

- [`cli.py`](cli.py): Primary `hotfix` / `hfx` command-line dispatcher, `hotfix setup`, `hotfix update`, `hotfix doctor`, `hotfix hyperlog`, `hotfix uninstall`, and `hotfix nuke` subcommands, pre-flight readiness checks for headless `-p` runs, management subcommands, `hotfix app` window actions, and `hotfix studio` plugin entry-point delegation.
- [`hyperlog/`](hyperlog/README.md): Opt-in flight recorder. The sidecar samples the Hotfix process tree, the probe records Python stacks and file opens, and `hotfix hyperlog` prints the zip a person can send. Ordinary launches record nothing.
- [`app_actions.py`](app_actions.py): `hotfix app <action> [value]` writes one JSON request under `<HOTFIX_HOME>/app-actions/<client_id>/`. The open Neo V7 window reads and deletes those files on the routines poll, then runs the same dispatcher the header icons and Settings use.
- [`identity/CODER.md`](identity/CODER.md): The short interactive identity layer. It names Hotfix Coder, the header and Settings controls, `hotfix app` commands, next-step action ids, full file paths, the scratch folder, and keyless search.
- [`engine_client.py`](engine_client.py) and [`engine_host.py`](engine_host.py): How Neo V7 runs another harness generation. `open_engine` returns the installed `SessionEngine` or a `RemoteEngine` backed by `engine_host.py`, a child process that imports only that generation's folder and speaks JSON lines.
- [`routines/`](routines/README.md): `hotfix routines` and the runner that carries out saved agent work.
- [`dictation/`](dictation/README.md): Hold-to-talk capture, pause trim, and speech-to-text for the Neo V7 composer. The package does not import Textual, so the later Hotfix server and Telegram path can reuse it.
- [`server/`](server/README.md): `hotfix server` and the headless worker that answers Telegram turns.
- [`onboarding.py`](onboarding.py): Pure-stdlib model readiness inspection, passive policy-respecting local server discovery, found-route choices in `hotfix setup` and `hotfix doctor`, live OpenRouter and OpenAI-compatible endpoint verification, OpenRouter OAuth PKCE 1-click sign-in, clipboard key detection, `update`/`doctor` diagnostics, shared program removal (`hotfix uninstall` keeps `~/.hotfix`, `hotfix nuke` deletes it), raw provider/tool error translation (`classify_turn_failure`), and the shared `run_cli_setup_wizard` flow.
- [`interface.py`](interface.py): Default full-screen Slate & Warm Paper Textual interface with mode pills, Step-0 `SetupModal` (OpenRouter + Local Model Server with zero-lost-prompt hold/restore), structured `RecoveryCard` error recovery, model/theme/harness pickers, plan-approval cards, and credential manager.
- [`themes.py`](themes.py): Textual theme registration over the 12 shared palettes in `hotfix_harness.conversation.themes`.
- [`workbench.py`](workbench.py) and [`state.py`](state.py): 3-pane `--tui` engineering workbench (chat, specialist delegation graph, and 4-zone Context MMU meter) and its pure state reducer.
- [`repl.py`](repl.py) and [`rich_repl.py`](rich_repl.py): Scrolling terminal REPL and Rich calm-instrument-panel renderer (`--repl` and `--plain`), including `/setup` onboarding and clean recovery panels when an API key or local server is missing.
