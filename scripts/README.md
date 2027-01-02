# Hotfix Build, Verification, and PyPI Release Scripts

This directory contains pure-Python, zero-YAML release automation for the five independently published packages in the `jrolf/hotfix` workspace (`hotfix-harness`, `hotfix-coder`, `hotfix-studio`, `hotfix-lite`, and `hotfix-server`).

## Contents

- [`build_and_verify_pypi.py`](build_and_verify_pypi.py): Builds `sdist` (`.tar.gz`) and `wheel` (`.whl`) distributions for all five packages via `uv build`, audits archive contents for required runtime assets (`models.json`, role prompts, Studio web assets, `LICENSE`, and `CHANGELOG.md`) and zero-leak public hygiene, installs those wheels into a fresh Python 3.12 environment the way a new user would, compares the installed libraries with the pins, and smoke-tests the five CLI entry points (`hotfix-harness`, `hotfix`, `hfx`, `hotfix-studio`, and `hotfix studio`).
- [`dependency_env.py`](dependency_env.py): Reads the exact pins, builds a fresh Python 3.12 environment, and reports any library that is missing, extra, or at a different version. Run `python3 scripts/dependency_env.py` after moving a pin.
- [`release.py`](release.py): End-to-end release orchestrator. It checks changelogs, public sanitization, exact pins, and the smallest version step. It builds its own Python 3.12 environment from the pins, runs the five unit batteries and the scripted probes there, builds the wheels, installs them as a new user would, and rehearses an update from the published release with both `uv tool upgrade` and `pip install --upgrade`. `--bump` sets the next allowed version. `--set-version` stays, and without `--allow-version-jump` it is held to the same step. `--publish` and `--testpypi` refuse `--skip-tests`. After a publish, the script pushes the release tags and creates the GitHub release, then installs that version from PyPI and compares it with the pins. The Homebrew formula is written only after that check passes. If the check fails, the report names the command that writes the formula later. Every registered harness generation that is not the installed `HARNESS_ID` is packed from `generations/<id>/`, not from git branches. The packer verifies `GENERATION.json` and `source_hash`, then writes the bundle. It does not re-run a frozen folder's historical suites. Each expensive subprocess has a timeout, and the JSON report includes step durations and the resolved libraries. See [`docs/HARNESS_VERSIONING.md`](../docs/HARNESS_VERSIONING.md) and [`docs/DEPENDENCIES.md`](../docs/DEPENDENCIES.md). The unit batteries are `python -m unittest discover -s tests -p 'test_*.py'` and must finish together in under 5 minutes. The release runner isolates `HOTFIX_HOME` so a developer's personal agents cannot fail the gate. See [`docs/TESTING.md`](../docs/TESTING.md).
- [`check_manifest.py`](check_manifest.py): `python3 scripts/check_manifest.py neo-04a` fails unless `generations/neo-04a/MANIFEST_RECORD.json` records all 28 capabilities of [`docs/HARNESS_MANIFEST.md`](../docs/HARNESS_MANIFEST.md) as passed or waived and every capability has a passing `test_manifest_<ID>_*` test. `release.py` runs it for the default generation and `freeze_generation.py` runs it before writing a frozen folder for `neo-04a` or later.
- [`freeze_generation.py`](freeze_generation.py): Writes one preserved generation into `generations/<id>/` from a git ref, a forged folder, or a `packages/` staging tree. A frozen folder is the generation. See [`docs/HARNESS_VERSIONING.md`](../docs/HARNESS_VERSIONING.md).
- [`check_hosted_generations.py`](check_hosted_generations.py): Opens every registered generation the way Neo V7 hosts it, in a temporary `HOTFIX_HOME`, and prints one pass or fail line each. `--build-bundles` packs the frozen folders first. No model is called. After that, a route matrix prints `ROUTE` or `REFUSED` for every generation and every provider in the installed catalog. A refusal fails the check only when that generation already speaks the provider's protocol.
- [`sync_locales.py`](sync_locales.py): Scans `hotfix_coder.neo_v7` for `t()`, `mark()`, and `localized()` keys and checks or syncs the six JSON locale catalogs under `packages/hotfix-coder/src/hotfix_coder/neo_v7/locale/`.
- [`server_soak.py`](server_soak.py): Soaks the Hotfix server idle, then under scripted load, and records peak memory and CPU. The release gate is 24 hours idle and one hour of load. `--idle-seconds` and `--load-seconds` run a shorter check.
- [`hyperlog_check.py`](hyperlog_check.py): Runs the real Hyperlog recorder against a stand-in that walks files and allocates past a 300 MB ceiling. It checks that samples continue, the safety stop fires, the stack dump names the stand-in function, and the audit log lists the walk. This is not part of the default unit battery.
- [`dictation_pause_lab.py`](dictation_pause_lab.py): Speaks synthetic coding phrases, sweeps the pause-squeeze settings, and can send those clips to the five OpenRouter models. Clips and reports land in `~/.hotfix/dictation-lab/`.
- [`dictation_bench.py`](dictation_bench.py): Times prepare and encode for 5, 30, and 120 second clips against the 100 ms budget, and times the squeeze of a 120 second clip against 5 ms.
- [`dictation_bakeoff.py`](dictation_bakeoff.py): Owner-run ranking. `record` captures 20 coding prompts and 8 think-aloud prompts. `run` sends every clip to every catalog model and prints word error rate, median latency, and cost.

## Quick Usage

Run the full pre-release verification gate (sanitization, changelogs, pins, the five unit batteries and the probes on a fresh pinned environment, wheel build, a real install, and an update rehearsal). The unit portion is the default battery defined in [`docs/TESTING.md`](../docs/TESTING.md):

```bash
python3 scripts/release.py --out-dir dist/dev
```

Reserve `hotfix-harness`, `hotfix-coder`, and `hotfix-studio` on PyPI at `0.0.1a0`:

```bash
UV_PUBLISH_TOKEN="pypi-..." python3 scripts/release.py --reserve-pypi --skip-tests
```

Bump to the next allowed version, verify everything, publish to PyPI, and create a GitHub Release:

```bash
python3 scripts/release.py --bump
UV_PUBLISH_TOKEN="pypi-..." python3 scripts/release.py --publish --github-release
```
- [`render_eval_frame.py`](render_eval_frame.py): `python3 scripts/render_eval_frame.py neo-04b --against neo-03a` renders, in a subprocess per folder, the system prefix, tool declarations, and clone rule an eval session sends first, and reports which parts differ. `check_manifest.py` uses it for any generation that names `eval_frame_parent`.
- [`render_interactive_frame.py`](render_interactive_frame.py): `python3 scripts/render_interactive_frame.py neo-05` prints the interactive tool names in order, the interactive prompt hash, and the interactive settings. `check_manifest.py` uses it for any generation that names `interactive_frame_parent`: the child's tool names must keep every parent tool, and a changed interactive setting must be listed in `interactive_settings_changes`.
