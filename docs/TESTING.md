# Hotfix Unit-Test Doctrine

Status: governing rule for every Hotfix unit test, fixture, and default test gate.
Scope: `packages/hotfix-harness/tests`, `packages/hotfix-coder/tests`, `packages/hotfix-studio/tests`, `scripts/release.py`, and any later agent that adds, edits, or deletes a test in those trees.
Read this before writing a test, converting a test, adding a fixture, or claiming that a change is covered.

A unit test in Hotfix is a cheap, hermetic, deterministic check that can be rerun after every small edit. The full default battery of the three live packages must finish in under 5 minutes. Anything that threatens that ceiling is not a unit test. It is a different kind of evaluation, and it does not belong in the default gate.

This document exists because the live battery once failed that purpose. Historical Textual pilots, scripted RPC conversations, per-test forge copies, and accidental benchmarks accumulated until the official `unittest discover` gate took 365 seconds and the full packages battery hung past 20 minutes. The cuts of 2026-12-21 restored the ceiling on an earlier tree. Those cuts were then re-applied on current `develop` (V7C / 0.16.0) without deleting develop-only cheap suites. The anti-patterns that created the bloat are now forbidden.

Frozen generation folders keep the tests they shipped with and are never edited to follow this doctrine. Live trees on `develop` follow this document.

## 1. The hard ceiling

The default Hotfix unit battery is the three package runs that `scripts/release.py` executes:

```text
python -m unittest discover -s tests -p 'test_*.py'
```

Run once in each of `packages/hotfix-harness`, `packages/hotfix-coder`, and `packages/hotfix-studio`, with `PYTHONPATH` set to the three package `src` trees. That combined wall time must stay under 5 minutes on this class of workstation, including ordinary machine load. `packages/hotfix-lite` and `packages/hotfix-server` each have their own small battery and do not raise that ceiling.

The ceiling is a product requirement. A battery that cannot finish in a few minutes cannot be applied ten times while a feature branch is being made ready for `develop`. Slow tests also hide hangs: a 45-second poll looks like progress until the suite is killed.

Individual tests have a second, stricter budget:

- A typical unit test finishes in well under 1 second. Most of the current harness battery finishes in under 0.05 seconds.
- A unit test that takes more than 2 seconds is already expensive and must justify itself in the test module docstring.
- A unit test that takes more than 10 seconds does not belong in the default battery.
- A wait, poll, or timeout inside a unit test is measured in tenths of a second, never in tens of seconds. A 45-second or 120-second settle deadline is a hang with a polite name.

After adding or changing tests, time the official three-package `unittest discover` gate. If the combined wall time crosses 5 minutes, cut or reclassify before merging. Do not raise the ceiling to fit the new tests. The owner raised it once, from 4 minutes to 5, on 2026-12-28, and 5 minutes is the maximum.

## 2. What a unit test is allowed to be

A Hotfix unit test proves one contract of one module, or a small cluster of closely related contracts, without starting the product.

Allowed:

- Pure functions, reducers, parsers, policy tables, catalog completeness, placeholder parity, path jails, redaction, and identity constants.
- Engine, session, and tool behavior driven by an in-process fake model, a cassette, `ReplayLLM`, `ReplayDM`, `ReplayEMBED`, or `ReplayTOOL`.
- Filesystem work inside a temporary directory that creates a handful of files, never a full package-tree copy, unless the contract under test is the copy itself and the copy is shared (see section 6).
- Short, bounded subprocesses whose only job is to prove an import boundary, a CLI flag, or a `--self-check` that exits immediately. The subprocess must not start a TUI, an RPC conversation, or a model server.
- Offline network fakes: a hand-written SSE fixture, a fake `open_chat_request`, a refused local port. Live OpenRouter, live local model servers, and live Docker stay out of the default battery.

A good unit test can fail for one reason, names that reason in the assertion, and leaves no process, thread, or directory behind.

## 3. What a unit test is not

These are different evaluation layers. They have their own commands, their own time budgets, and their own documents. They are never smuggled into `packages/*/tests/test_*.py`.

| Layer | What it proves | Where it lives | Default unit gate |
| --- | --- | --- | --- |
| Unit battery | Cheap contracts of the live packages | `packages/*/tests` | Yes. Must finish under 5 minutes. |
| Generation self-check | A forged or bundled generation can import, declare identity, and pass its own unit tests | `hotfix generation test <id>` | No. Run when a generation folder is built or shipped. |
| Release gate | Sanitization, changelogs, exact pins, the five unit batteries in an environment built from those pins, the scripted probes, frozen-folder hash packing, wheel build, a real install of those wheels, and an update rehearsal | `python3 scripts/release.py` | The unit portion is the battery above, run on the pinned libraries. The probes follow. Frozen generation folders are proved by `GENERATION.json` and `source_hash`, then packed. Their historical suites are not re-run. Wheel smokes are not unit tests. |
| Playtest | A simulated person in a closed world, with a written debrief | `packages/hotfix-coder/playtests` | No. |
| Live onboarding | A real OpenRouter key can complete setup | `HOTFIX_LIVE_ONBOARDING` | No. Skipped unless that variable is set. |
| Slow / perf | Turn-count scaling, DOM query cost, long synthetic sessions | `HFX_SLOW` or a dedicated perf command | No. |
| SAGE | Constant-model task performance of a harness generation | `sage-bench` `SAGE-20-V1` / `SAGE-50-V1` / `SAGE-100-V1` | No. Never run SAGE to "cover" a unit change. SAGE-20 is the fast learning screen. SAGE-50 remains the gold standard for pins and defaults. |

If a proposed test needs a painted screen, a child RPC process, a multi-turn conversation, a model, Docker, or more than a few seconds, classify it into one of the lower rows. Do not put it in the unit battery and hope the ceiling holds.

## 4. How the official runner collects tests

The official runner is `unittest discover`, not pytest.

Write every new default-gate test as a `unittest.TestCase` method named `test_*`. Module-level `def test_*` functions are collected by pytest and missed by `unittest discover`. That split is how the live battery once hid 160 TUI tests from the release gate: unittest collected 536 cases, pytest collected 696, and the extra cases were almost all coder Textual pilots.

Rules:

- New files match `test_*.py` and contain `unittest.TestCase` classes.
- Shared helpers live in fixture modules whose names do not match `test_*.py`, for example `conversation_fixtures.py` and `neo_v7_fixtures.py`. A fixture module is never a test module.
- Do not add a pytest-only suite to the default package `tests/` directories.
- Do not import a production callable whose name starts with `test_` into a pytest-collected module. Pytest will collect it as a test.
- `unittest discover` must be able to import every `test_*.py` file with the package `src` trees on `PYTHONPATH`. If a test module imports a sibling fixture, put the tests directory on `sys.path` the same way `test_v4b_conversation.py` does.
- Keep `HFX_SLOW` and `HOTFIX_LIVE_ONBOARDING` unset in the default gate. Env-gated tests may exist. They must skip by default.

The documented command for a package is the command the release gate runs. Do not document pytest as the suite runner for Hotfix packages.

## 5. Forbidden patterns

These patterns created the bloat. Recreating any of them is a doctrine violation, even if the new test is well written and currently green.

### 5.1 Textual pilots in the unit battery

Do not mount a Textual app in a default-gate test. That includes `App.run_test`, `pilot.pause`, `pilot.press`, full-screen `NeoV7App`, `InterfaceApp`, and any combinatorial loop over widths, densities, palettes, or languages that remounts the app.

A single Textual pilot took 15 to 70 seconds. A suite of them hung the coder battery past 20 minutes. The live V7 TUI suite `test_neo_v7.py` alone took 538 seconds on a quieter rerun.

Test the TUI the unit way:

- Pure helpers for draft chips, prose detection, tool-group summaries, locale catalogs, and language normalization.
- Bridge and fixture functions that emit the same data shapes the interface consumes.
- Policy and import-boundary checks that never paint a screen.

If a painted-screen contract must be proven, it belongs in a playtest or an explicit, env-gated interactive check. It does not belong in `packages/hotfix-coder/tests`.

### 5.2 Historical interface suites

Do not keep a full test suite for a retired or superseded interface in the default battery. `test_neo_v2.py` through `test_neo_v6.py`, `test_neo_demo.py`, `test_neo_v7.py`, `test_neo_v7_selection.py`, and `test_neo_v7_perf.py` were deleted from the live coder tree for this reason. Product CLIs such as `hotfix neo-v6` may remain. Their old pilot suites do not.

When a new interface generation lands, extract the cheap contracts into a unit file. Do not copy the previous generation's Textual suite forward.

### 5.3 Scripted multi-turn RPC conversations

Do not play a full scripted conversation over stdio JSONL RPC as a unit test. `test_v4b_conversation.py` once ran `V4bConversationTests` and `V4bYoloAndPlanModeTests` with 45-second to 120-second `wait_settled` polls. `test_v4c_conversation_invariance.py` ran that conversation twice. Studio `HotfixDriverTests` and `AcpDriverTests` started child processes and waited for sessions to settle.

Keep the cheap guarantees: policy overlays, profile defaults, eval-flag resolution, reducer nodes, driver mode catalogs. Put the scripted model, repo, and session helpers in `conversation_fixtures.py` so remaining tests can build a tiny world without importing a test class. `scripted_rpc_harness.py` may remain as a fixture for a non-default client suite. It is not a license to add RPC roundtrips to the default gate.

### 5.4 Per-test forge copies

`fork_harness_version` copies a package tree. Doing that in `setUp` for every test method is how forge tests became a Pareto head.

If several tests only read a forged tree, forge once in `setUpClass` and share it. If a test mutates, verifies, activates, or deletes the fork, give that class its own per-test setup. `ForgeWriteLeaseTests` shares one fork. `ZeroDiffGuardTests` does not, because a shared fork made a later delete assertion fail after another test had activated it.

Use `tempfile.TemporaryDirectory(ignore_cleanup_errors=True)` for trees that contain `.git/objects`. Cleanup races are not a reason to skip isolation, and they are not a reason to leave directories behind without trying.

### 5.5 Benchmarks posing as unit tests

Do not put performance measurements in the default battery. `test_neo_v7_perf.py` ran a 20-turn synthetic session of DOM queries and took more than 36 seconds, with longer turn counts behind `HFX_SLOW`. A perf check may exist behind an env flag or as a one-off measurement. It is not a unit test, and it is not collected by the release gate.

### 5.6 Accidental waits and tautological asserts

A unit test does not sleep to "let the app catch up" unless the sleep is a few hundred milliseconds and the assertion that follows can fail. A stub that sleeps 30 seconds while the test asserts a 15-second bound is a hang. An assertion of the form `condition or True` cannot fail and is forbidden.

Timeouts inside unit tests are safety nets for a stuck fake, not the mechanism that makes the test pass.

### 5.7 Live models, live network, and local servers

Default-gate tests never call OpenRouter, never start or probe a local model server, and never require a running model. Onboarding tests that would touch host ports use fakes. The live onboarding test stays behind `HOTFIX_LIVE_ONBOARDING`.

Personal machine names never enter live files. `packages/hotfix-harness/tests/test_generation_vocabulary.py` holds the retired list and fails on any live file that uses one.

## 6. Fixtures, isolation, and shared setup

Fixtures exist so tests stay small. They are not a second product.

- Put reusable fakes in fixture modules. Downstream tests import the fixture, never a `TestCase` from another `test_*.py` file.
- `FakeEngine` in `neo_v7_fixtures.py` is the SessionEngine stub for remaining V7 unit tests. Use it. Do not boot the real TUI to obtain an engine.
- `conversation_fixtures.py` holds `ScriptedConversationLLM`, `CONVERSATION_SCRIPT`, `PLAN_SCRIPT`, `_make_repo`, and `_make_session`. Use those helpers when a remaining test needs a tiny repo or a scripted model. Do not revive the deleted conversation plays in order to use them.
- Each test owns its temporary files. Shared class-level setup is allowed only when the shared object is immutable for the life of the class, or when every method restores what it changed.
- Tests must pass in isolation and in the full discover run. A test that depends on leftover process state, a leftover pin, or a leftover `~/.hotfix` directory is not hermetic.
- Never write into the developer's real home, real `~/.hotfix`, or the repository working tree except through an explicit, restored fixture.

## 7. How to add a test

Before writing the test, answer these questions in order. Stop at the first "no" that sends the work to another layer.

1. Is the contract a cheap, deterministic property of live package code?
2. Can it be proven without painting a Textual screen, starting an RPC child, playing a multi-turn conversation, copying a full package tree per method, calling a model, or waiting more than a few seconds?
3. Will `unittest discover` collect it as a `TestCase` method?
4. After it lands, will the three-package battery still finish under 5 minutes?

If all four answers are yes, write the smallest test that can fail for the right reason. Prefer one focused `TestCase` over a new suite. Reuse an existing fixture. Add a one-line entry to that package's `tests/README.md`. Time the official gate if the new test does anything heavier than a pure function call.

If any answer is no, do not add the test to the default battery. Record the gap, and put the check in the layer that matches its cost: generation test, playtest, env-gated live check, or SAGE.

When a behavior change lands, update or delete the tests that named the old behavior. Do not leave a historical suite beside the new one "for safety." That is how Neo V2 through V7 accumulated.

## 8. How to change or delete a test

A test that no longer names a live contract is deleted. A test that names a live contract but costs too much is rewritten as a cheap unit check, or moved out of the default battery. A test that is slow because the product is slow is a product bug or a misclassified evaluation, never a reason to raise the 5-minute ceiling.

When deleting a test file:

- Move any helper that other remaining tests import into a fixture module first.
- Update the package `tests/README.md` in the same change.
- Do not edit the same file under `generations/<id>/`. Frozen folders keep the tests they shipped with.

When a test fails after a cut or a refactor, decide whether the failure is the cut, a dirty tree, or a real product bug. The 2026-12-21 post-cut rerun saw `test_slice4_strategist_and_graph` and `test_v2a_optimizations` fail for reasons unrelated to the deleted TUI files. Do not restore deleted bloat to silence an unrelated failure.

## 9. Commands

Official default battery, matching `scripts/release.py`:

```text
# from packages/hotfix-harness, packages/hotfix-coder, or packages/hotfix-studio
# Isolate HOTFIX_HOME so a developer's personal agents cannot change scripted-role prompts.
HOTFIX_HOME=$(mktemp -d) \
PYTHONPATH=src:../hotfix-harness/src:../hotfix-coder/src:../hotfix-studio/src \
  ../../.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

Run the batteries with `.venv/bin/python` from the checkout, so they use the pinned libraries. Bare `python3` may have other versions.

Adjust `PYTHONPATH` to the packages that the suite actually imports. Studio needs harness `src`. Coder needs harness `src`. Harness needs only its own `src` plus stdlib, ThoughtFlow, and NumPy.

Time the three runs together when claiming the ceiling still holds. A single package finishing quickly does not prove the battery.

Generation folders use their own trees:

```text
hotfix generation test <id>
```

That command may run the generation's unit tests. The live `hotfix generation test` hang ceiling is 12 minutes (`timeout_s=720`). Frozen folders keep the timeout they shipped with. Generation test is not a substitute for the live-package battery, and it is not a reason to add expensive tests to the live battery.

SAGE runs are governed by the sage-bench evaluation protocol. They are never part of this battery.

## 10. Invariants an agent must keep

1. Read this document before adding, editing, converting, or deleting a Hotfix unit test.
2. Keep the live three-package `unittest discover` battery under 5 minutes.
3. Write default-gate tests as `unittest.TestCase` methods so the official runner collects them.
4. Keep Textual pilots, scripted RPC conversations, child-process driver roundtrips, per-test full-tree forge copies, and performance benchmarks out of the default battery.
5. Put shared helpers in fixture modules that `unittest discover` does not collect as tests.
6. Keep live network, live model servers, and Docker out of the default battery.
7. Never edit a frozen generation folder to update its tests. A change is a new frozen folder.
8. Update the relevant `tests/README.md` when the suite inventory changes.
9. If an older document still tells an agent to run pytest as the Hotfix package suite, or still lists a deleted Neo/TUI suite as live coverage, that text is stale. Follow this document, then correct the stale text.
10. SAGE, playtests, generation self-checks, and release wheel smokes remain available. They are not unit tests, and they are not how a unit-test gap is closed.

## 11. Mistakes this doctrine is built to prevent

These are the failure modes that made the 2026-12-21 cuts necessary. An agent that recreates any of them has left the path.

- Adding a Textual `run_test` pilot "just for this one keybinding" and leaving it in `packages/hotfix-coder/tests`.
- Copying `test_neo_v7.py` forward as `test_neo_v8.py` when a new interface lands.
- Writing a pytest module of `async def test_*` pilots that the release gate never runs, then treating a green `unittest discover` as proof the TUI is covered.
- Replaying the V4b scripted conversation over RPC to prove a policy flag that a direct config assertion already proves.
- Starting a Studio child, sending JSONL, and polling for 45 seconds until the session settles.
- Calling `fork_harness_version` in `setUp` for every lease test.
- Adding a 20-turn synthetic session to measure DOM query time and naming the file `test_*.py`.
- Leaving `test_neo_v2.py` in the tree because the CLI still has a `neo-v2` entry point.
- Importing `FakeEngine` from `test_neo_v7.py` after that file has been deleted, instead of from `neo_v7_fixtures.py`.
- Raising a wait from 5 seconds to 45 seconds because the test is flaky under load.
- Running SAGE-50 to decide whether a unit-test change is safe.
- Editing `generations/hfx-v7b/packages/hotfix-coder/tests` to match the live cuts.

## 12. Remaining live exceptions

The cuts restored the 4-minute ceiling on current `develop`. They did not make every remaining file a model to copy. These live files still violate this doctrine. Do not imitate them. Rewrite or remove them when touching that area. Do not add siblings.

- [`packages/hotfix-coder/tests/test_v7a_workspace.py`](../packages/hotfix-coder/tests/test_v7a_workspace.py) still mounts a Textual app with `run_test` and `pilot.pause` to prove `/cd` and `/pwd`. The cheap contract is that the engine swaps workspace and the bar reads `engine.session.cwd`. Prove that without painting a screen.
- [`packages/hotfix-coder/tests/test_v7a_identity.py`](../packages/hotfix-coder/tests/test_v7a_identity.py) still mounts a Textual app to prove the banner, badge, `/self`, and picker. Identity constants and CLI/engine surfaces can be asserted without a pilot.
- [`packages/hotfix-coder/tests/test_onboarding.py`](../packages/hotfix-coder/tests/test_onboarding.py) still mounts Textual pilots for setup-modal flows. The cheap contract is credential verification, readiness, and error translation without painting a screen.

[`packages/hotfix-coder/tests/test_neo_v7_animation_frames.py`](../packages/hotfix-coder/tests/test_neo_v7_animation_frames.py) stays in the default battery as a cheap golden-frame `unittest.TestCase`. It is no longer a pytest-only exception.

A green official gate is not permission to copy the remaining Textual pilots.

## 13. Related documents

- [`docs/README.md`](README.md) indexes this doctrine with the other governing Hotfix documents.
- [`packages/hotfix-harness/tests/README.md`](../packages/hotfix-harness/tests/README.md), [`packages/hotfix-coder/tests/README.md`](../packages/hotfix-coder/tests/README.md), and [`packages/hotfix-studio/tests/README.md`](../packages/hotfix-studio/tests/README.md) inventory the live suites.
- [`scripts/README.md`](../scripts/README.md) documents the release gate that runs the three unit batteries.
- [`docs/DEPENDENCIES.md`](DEPENDENCIES.md) governs the exact library pins the release gate installs before it runs this battery.
- [`docs/HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md) governs generation folders. Generation tests run a generation's own battery. They do not relax this doctrine for the live trees.
- [`packages/hotfix-coder/playtests/README.md`](../packages/hotfix-coder/playtests/README.md) is the playtest layer.
