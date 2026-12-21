# Hotfix Build, Verification, and PyPI Release Scripts

This directory contains pure-Python, zero-YAML release automation for the three independently published packages in the `jrolf/hotfix` workspace (`hotfix-harness`, `hotfix-coder`, and `hotfix-studio`).

## Contents

- [`build_and_verify_pypi.py`](build_and_verify_pypi.py): Builds `sdist` (`.tar.gz`) and `wheel` (`.whl`) distributions for all three packages via `uv build`, audits archive contents for required runtime assets (`models.json`, role prompts, Studio web assets, `LICENSE`, and `CHANGELOG.md`) and zero-leak public hygiene, and smoke-tests wheel installation across all five CLI entry points (`hotfix-harness`, `hotfix`, `hfx`, `hotfix-studio`, and `hotfix studio`).
- [`release.py`](release.py): End-to-end release orchestrator running changelog validation, public sanitization checks, all three package unit test suites, `build_and_verify_pypi.py`, PyPI / TestPyPI publishing (`--reserve-pypi`, `--testpypi`, `--publish`), synchronized version updates (`--set-version`), git tagging (`--tag`), and GitHub Releases (`--github-release`). Non-default harness generations are packed from `generations/<id>/`, not from git branches. See [`docs/HARNESS_VERSIONING.md`](../docs/HARNESS_VERSIONING.md).
- [`freeze_generation.py`](freeze_generation.py): Writes one preserved generation into `generations/<id>/` from a git ref, a forged folder, or a `packages/` staging tree. A frozen folder is the generation. See [`docs/HARNESS_VERSIONING.md`](../docs/HARNESS_VERSIONING.md).
- [`sync_locales.py`](sync_locales.py): Scans `hotfix_coder.neo_v7` for `t()`, `mark()`, and `localized()` keys and checks or syncs the six JSON locale catalogs under `packages/hotfix-coder/src/hotfix_coder/neo_v7/locale/`.

## Quick Usage

Run the full pre-release verification gate (sanitization + changelogs + 179 unit tests + wheel/sdist build + isolated wheel smoke checks):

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
