# hotfix-coder tests

TUI, REPL, CLI, and onboarding tests for `hotfix-coder`. Shared conversation fixtures live in `../hotfix-harness/tests/` (for example `test_v4b_conversation.py`).

## Test Suites

- [`test_onboarding.py`](test_onboarding.py): Unit, CLI, REPL, and Textual Pilot coverage for Step-0 onboarding, OpenRouter credential verification, ephemeral local OpenAI-compatible server discovery under user policy, headless `-p` readiness checks, `SetupModal` prompt hold/restore/auto-send, and `RecoveryCard` translation of raw HTTP `401`/`402`/connection errors.
- [`test_v4b_interface.py`](test_v4b_interface.py): Full-screen Textual interface tests covering modes, model/theme/key pickers, specialist trees, diff cards, selection/clipboard ergonomics, and session replay.
- [`test_v4b_repl_and_rich.py`](test_v4b_repl_and_rich.py): Scrolling `--plain` and Rich `--repl` terminal parity tests.
- [`test_cli_studio_dispatch.py`](test_cli_studio_dispatch.py): Entry-point discovery and fallback guidance for `hotfix studio`.
- [`test_playtest.py`](test_playtest.py): Closed worlds, the scripted and persona policies, the fact sheet, the debrief (including a rejected score), one Textual pilot run of the question-card scenario, and the random scenario draw (including one generated scripted session). Docker is skipped when the daemon is down.
