# Hotfix Build, Verification, and PyPI Release Scripts

This directory contains pure-Python, zero-YAML release automation for the three independently published packages in the `jrolf/hotfix` workspace (`hotfix-harness`, `hotfix-coder`, and `hotfix-studio`).

## Contents

- [`build_and_verify_pypi.py`](build_and_verify_pypi.py): Builds `sdist` (`.tar.gz`) and `wheel` (`.whl`) distributions for all three packages via `uv build`, audits archive contents for required runtime assets (`models.json`, role prompts, Studio web assets, `LICENSE`, and `CHANGELOG.md`) and zero-leak public hygiene, and smoke-tests wheel installation across all five CLI entry points (`hotfix-harness`, `hotfix`, `hfx`, `hotfix-studio`, and `hotfix studio`).
- [`release.py`](release.py): End-to-end release orchestrator running changelog validation, public sanitization checks, all three package unit test suites, `build_and_verify_pypi.py`, PyPI / TestPyPI publishing (`--reserve-pypi`, `--testpypi`, `--publish`), synchronized version updates (`--set-version`), git tagging (`--tag`), and GitHub Releases (`--github-release`). Every registered harness generation that is not the installed `HARNESS_ID` is packed from `generations/<id>/`, not from git branches. The packer verifies `GENERATION.json` and `source_hash`, then writes the bundle. It does not re-run a frozen folder's historical suites. Each expensive subprocess has a timeout, and the JSON report includes step durations. See [`docs/HARNESS_VERSIONING.md`](../docs/HARNESS_VERSIONING.md). The three unit batteries are `python -m unittest discover -s tests -p 'test_*.py'` and must finish together in under 4 minutes. The release runner isolates `HOTFIX_HOME` so a developer's personal agents cannot fail the gate. See [`docs/TESTING.md`](../docs/TESTING.md).
- [`check_manifest.py`](check_manifest.py): `python3 scripts/check_manifest.py neo-04a` fails unless `generations/neo-04a/MANIFEST_RECORD.json` records all 28 capabilities of [`docs/HARNESS_MANIFEST.md`](../docs/HARNESS_MANIFEST.md) as passed or waived and every capability has a passing `test_manifest_<ID>_*` test. `release.py` runs it for the default generation and `freeze_generation.py` runs it before writing a frozen folder for `neo-04a` or later.
- [`freeze_generation.py`](freeze_generation.py): Writes one preserved generation into `generations/<id>/` from a git ref, a forged folder, or a `packages/` staging tree. A frozen folder is the generation. See [`docs/HARNESS_VERSIONING.md`](../docs/HARNESS_VERSIONING.md).
- [`check_hosted_generations.py`](check_hosted_generations.py): Opens every registered generation the way Neo V7 hosts it, in a temporary `HOTFIX_HOME`, and prints one pass or fail line each. `--build-bundles` packs the frozen folders first. No model is called. After that, a route matrix prints `ROUTE` or `REFUSED` for every generation and every provider in the installed catalog. A refusal fails the check only when that generation already speaks the provider's protocol.
- [`sync_locales.py`](sync_locales.py): Scans `hotfix_coder.neo_v7` for `t()`, `mark()`, and `localized()` keys and checks or syncs the six JSON locale catalogs under `packages/hotfix-coder/src/hotfix_coder/neo_v7/locale/`.

## Quick Usage

Run the full pre-release verification gate (sanitization + changelogs + the three-package unit test suites + wheel/sdist build + isolated wheel smoke checks). The unit portion is the default battery defined in [`docs/TESTING.md`](../docs/TESTING.md):

```bash
python3 scripts/release.py --out-dir dist/dev
```

Reserve `hotfix-harness`, `hotfix-coder`, and `hotfix-studio` on PyPI at `0.0.1a0`:

```bash
UV_PUBLISH_TOKEN="pypi-..." python3 scripts/release.py --reserve-pypi --skip-tests
```

Bump to `0.5.0`, verify everything, publish to PyPI, and create a GitHub Release:

```bash
UV_PUBLISH_TOKEN="pypi-..." python3 scripts/release.py --set-version 0.5.0 --publish --github-release
```
- [`render_eval_frame.py`](render_eval_frame.py): `python3 scripts/render_eval_frame.py neo-04b --against neo-03a` renders, in a subprocess per folder, the system prefix, tool declarations, and clone rule an eval session sends first, and reports which parts differ. `check_manifest.py` uses it for any generation that names `eval_frame_parent`.
