# Hotfix Coder Package (`hotfix_coder`)

Terminal user interfaces and CLI entry points (`hotfix` and `hfx`) built as thin views over `hotfix_harness.conversation.SessionEngine`.

## Modules

- [`cli.py`](cli.py): Primary `hotfix` / `hfx` command-line dispatcher, headless mode flags, management subcommands, and `hotfix studio` plugin entry-point delegation.
- [`interface.py`](interface.py): Default full-screen Slate & Warm Paper Textual interface with mode pills, model/theme/harness pickers, plan-approval cards, and credential manager.
- [`themes.py`](themes.py): Textual theme registration over the 12 shared palettes in `hotfix_harness.conversation.themes`.
- [`workbench.py`](workbench.py) and [`state.py`](state.py): 3-pane `--tui` engineering workbench (chat, specialist delegation graph, and 4-zone Context MMU meter) and its pure state reducer.
- [`repl.py`](repl.py) and [`rich_repl.py`](rich_repl.py): Scrolling terminal REPL and Rich calm-instrument-panel renderer (`--repl` and `--plain`).
