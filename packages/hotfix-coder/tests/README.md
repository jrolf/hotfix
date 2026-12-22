# hotfix-coder tests

Unit, REPL, CLI, and onboarding tests for `hotfix-coder`. Shared conversation fixtures live in `../hotfix-harness/tests/conversation_fixtures.py`. Textual pilot suites for historical Neo interfaces and the live V7 TUI were removed from this unit battery so the default gate stays cheap.

The governing rule for what may enter this suite is [`docs/TESTING.md`](../../../docs/TESTING.md). Run it with `python -m unittest discover -s tests -p 'test_*.py'`. New tests are `unittest.TestCase` methods. Do not remount a Textual app in this directory. Remaining pilots in `test_v7a_workspace.py`, `test_v7a_identity.py`, and `test_onboarding.py` are exceptions named in that doctrine. Do not copy them.

## Test Suites

- [`test_onboarding.py`](test_onboarding.py): Unit, CLI, REPL, and remaining Textual Pilot coverage for Step-0 onboarding, OpenRouter credential verification, ephemeral local OpenAI-compatible server discovery under user policy, headless `-p` readiness checks, `SetupModal` prompt hold/restore/auto-send, and `RecoveryCard` translation of raw HTTP `401`/`402`/connection errors. Also covers a found route offered first in `hotfix setup` without copying the key, stable numbered choices when routes are found, the headless hint and doctor naming a found route, a cancelled browser sign-in writing nothing, and the saving sign-in flow writing only after a key is returned.
- [`test_cli_launcher.py`](test_cli_launcher.py): Which interface a bare `hotfix`, `--classic`, `--repl`, and `-p` open, and the side-by-side generation redirect: a verified target receives the original arguments without `--harness`, an explicit `--harness` that cannot run is an error, and a stale pin falls back to the default harness.
- [`test_engine_host.py`](test_engine_host.py): The engine host and `RemoteEngine` joined by in-memory pipes: calls, errors, events, identity, shutdown, a dead harness, and older mode names. No child process.
- [`test_cli_studio_dispatch.py`](test_cli_studio_dispatch.py): Entry-point discovery and fallback guidance for `hotfix studio`.
- [`test_playtest.py`](test_playtest.py): Closed worlds, the scripted and persona policies, the fact sheet, the debrief (including a rejected score), and the random scenario draw. Docker is skipped when the daemon is down.
- [`test_neo_v7_unit.py`](test_neo_v7_unit.py): Unit-speed Neo V7 checks for fixture diff-line shape, bridge forwarding, OpenRouter key-copy mistakes, picker route labels, terminal-window commands, the ban on importing the legacy interface, `think_chip_label` showing `Think: NA`, the picker Thinking cell (`none medium`, `NA`, or `not certified`), and the live harness switch (order of pin, rebind, and close; failure and refusal paths). Also covers found-route labels, the pending connection that leaves a found key in place, and the found step leading first run while staying out of the add-model flow.
- [`test_neo_v7_ui_rules.py`](test_neo_v7_ui_rules.py): Theme code-color rules, the calm Coder color, shared code and diff coloring, the pop-up fade helper, the outside-click cancel, and top-bar tooltip ids.
- [`test_neo_v7_i18n.py`](test_neo_v7_i18n.py): Catalog completeness, placeholder parity, sheet-match, language normalization, and harness `LANGUAGE_NAMES` sync tests for Neo V7 localization.
- [`test_neo_v7_window_math.py`](test_neo_v7_window_math.py): The band arithmetic as pure functions: offsets, straddling-turn margins, the build and release thresholds, the half-buffer floor that stops oscillation, and the contiguity invariant.
- [`test_neo_v7_animation_frames.py`](test_neo_v7_animation_frames.py): Golden pulse frames for Neo V7 ambient animation.
- [`test_ide_session.py`](test_ide_session.py): Pure session-surface helpers for draft chips, prose detection, and tool-group summaries.
- [`test_services_registry.py`](test_services_registry.py): The 21-service registry has a guide path, a secret name, a key pattern, and a verify call for every entry.
- [`test_capabilities_skill.py`](test_capabilities_skill.py): Each service guide follows the fixed template, and the capabilities skill is discovered through the harness `skill_dirs` seam.
- [`test_v7a_workspace.py`](test_v7a_workspace.py): Remaining Textual pilots for `/cd` and `/pwd`. Named exception in [`docs/TESTING.md`](../../../docs/TESTING.md).
- [`test_v7a_identity.py`](test_v7a_identity.py): Remaining Textual pilots for the banner, badge, `/self`, and picker. Named exception in [`docs/TESTING.md`](../../../docs/TESTING.md).
- [`neo_v7_fixtures.py`](neo_v7_fixtures.py): Shared `FakeEngine` stub. `current_model()` reports `certified`, and catalog rows carry `certified` plus `thinking_levels`. Not a test module.
