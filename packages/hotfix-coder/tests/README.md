# hotfix-coder tests

TUI, REPL, CLI, and onboarding tests for `hotfix-coder`. Shared conversation fixtures live in `../hotfix-harness/tests/` (for example `test_v4b_conversation.py`).

## Test Suites

- [`test_onboarding.py`](test_onboarding.py): Unit, CLI, REPL, and Textual Pilot coverage for Step-0 onboarding, OpenRouter credential verification, ephemeral local OpenAI-compatible server discovery under user policy, headless `-p` readiness checks, `SetupModal` prompt hold/restore/auto-send, and `RecoveryCard` translation of raw HTTP `401`/`402`/connection errors.
- [`test_cli_launcher.py`](test_cli_launcher.py): Which interface a bare `hotfix`, `--classic`, `--repl`, and `-p` open, and the side-by-side generation redirect: a verified target receives the original arguments without `--harness`, an explicit `--harness` that cannot run is an error, and a stale pin falls back to the default harness.
- [`test_cli_studio_dispatch.py`](test_cli_studio_dispatch.py): Entry-point discovery and fallback guidance for `hotfix studio`.
- [`test_playtest.py`](test_playtest.py): Closed worlds, the scripted and persona policies, the fact sheet, the debrief (including a rejected score), one Textual pilot run of the question-card scenario, and the random scenario draw (including one generated scripted session). Docker is skipped when the daemon is down.
- [`test_neo_v7_i18n.py`](test_neo_v7_i18n.py): Unit, catalog completeness, placeholder parity, sheet-match, `Ctrl+O` cycle, first-run greeting, and harness `LANGUAGE_NAMES` sync tests for Neo V7 localization.
- [`test_services_registry.py`](test_services_registry.py): The 21-service registry has a guide path, a secret name, a key pattern, and a verify call for every entry.
- [`test_neo_v7_perf.py`](test_neo_v7_perf.py): Idle whole-tree query baseline at 5 and 20 turns. The long 50 to 5,000 turn cases run only with `HFX_SLOW=1`.
