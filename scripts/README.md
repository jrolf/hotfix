# Hotfix Build, Verification, and PyPI Release Scripts

This directory contains pure-Python, zero-YAML release automation for the three independently published packages in the `jrolf/hotfix` workspace (`hotfix-harness`, `hotfix-coder`, and `hotfix-studio`).

## Contents

- [`build_and_verify_pypi.py`](build_and_verify_pypi.py): Builds `sdist` (`.tar.gz`) and `wheel` (`.whl`) distributions for all three packages via `uv build`, audits archive contents for required runtime assets (`models.json`, role prompts, Studio web assets, `LICENSE`, and `CHANGELOG.md`) and zero-leak public hygiene, and smoke-tests wheel installation across all five CLI entry points (`hotfix-harness`, `hotfix`, `hfx`, `hotfix-studio`, and `hotfix studio`).
- [`release.py`](release.py): End-to-end release orchestrator running changelog validation, public sanitization checks, all three package unit test suites, `build_and_verify_pypi.py`, PyPI / TestPyPI publishing (`--reserve-pypi`, `--testpypi`, `--publish`), synchronized version updates (`--set-version`), git tagging (`--tag`), and GitHub Releases (`--github-release`).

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
