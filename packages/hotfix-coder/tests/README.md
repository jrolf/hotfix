# hotfix-coder tests

Unit, REPL, CLI, and onboarding tests for `hotfix-coder`. Shared conversation fixtures live in `../hotfix-harness/tests/conversation_fixtures.py`. Textual pilot suites for historical Neo interfaces and the live V7 TUI were removed from this unit battery so the default gate stays cheap.

The governing rule for what may enter this suite is [`docs/TESTING.md`](../../../docs/TESTING.md). Run it with `python -m unittest discover -s tests -p 'test_*.py'`. New tests are `unittest.TestCase` methods. Do not remount a Textual app in this directory. Remaining pilots in `test_v7a_workspace.py` and `test_v7a_identity.py`, and the pytest-only `test_neo_v7_animation_frames.py`, are exceptions named in that doctrine. Do not copy them.

## Test Suites

- [`test_onboarding.py`](test_onboarding.py): Unit, CLI, and REPL coverage for Step-0 onboarding, OpenRouter credential verification, ephemeral local OpenAI-compatible server discovery under user policy, headless `-p` readiness checks, and `RecoveryCard` translation of raw HTTP `401`/`402`/connection errors.
- [`test_cli_launcher.py`](test_cli_launcher.py): Which interface a bare `hotfix`, `--classic`, `--repl`, and `-p` open, and the side-by-side generation redirect: a verified target receives the original arguments without `--harness`, an explicit `--harness` that cannot run is an error, and a stale pin falls back to the default harness.
- [`test_cli_studio_dispatch.py`](test_cli_studio_dispatch.py): Entry-point discovery and fallback guidance for `hotfix studio`.
- [`test_playtest.py`](test_playtest.py): Closed worlds, the scripted and persona policies, the fact sheet, the debrief (including a rejected score), and the random scenario draw. Docker is skipped when the daemon is down.
- [`test_neo_v7_unit.py`](test_neo_v7_unit.py): Unit-speed Neo V7 checks for fixture diff-line shape, bridge forwarding, OpenRouter key-copy mistakes, and the ban on importing the legacy interface.
- [`test_neo_v7_i18n.py`](test_neo_v7_i18n.py): Catalog completeness, placeholder parity, sheet-match, language normalization, and harness `LANGUAGE_NAMES` sync tests for Neo V7 localization.
- [`test_ide_session.py`](test_ide_session.py): Pure session-surface helpers for draft chips, prose detection, and tool-group summaries.
- [`neo_v7_fixtures.py`](neo_v7_fixtures.py): Shared `FakeEngine` stub and synthetic-session helper. Not a test module.
