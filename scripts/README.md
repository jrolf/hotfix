# Hotfix Build, Verification, and PyPI Release Scripts

This directory contains pure-Python release tooling for the three independently published packages in the `jrolf/hotfix` workspace (`hotfix-harness`, `hotfix-coder`, and `hotfix-studio`).

## Contents

- [`build_and_verify_pypi.py`](build_and_verify_pypi.py): Builds `sdist` (`.tar.gz`) and `wheel` (`.whl`) distributions for all three packages via `uv build`, audits archive contents for required runtime assets (`models.json`, role prompts, and Studio web assets) and zero-leak public hygiene, smoke-tests installation and CLI entry points (`hotfix-harness`, `hotfix`, `hfx`, `hotfix-studio`, and `hotfix studio`), and supports both `0.0.1a0` PyPI namespace reservation builds and standard workspace builds without dirtying tracked git files.

## Quick Usage

Build and verify both `0.0.1a0` namespace-reservation artifacts and `0.5.0a0` workspace artifacts:

```bash
python3 scripts/build_and_verify_pypi.py --version-override 0.0.1a0 --out-dir dist/reservation
python3 scripts/build_and_verify_pypi.py --out-dir dist/dev
```

Reserve the three PyPI package names (`hotfix-harness`, `hotfix-coder`, `hotfix-studio`) once verified:

```bash
UV_PUBLISH_TOKEN="pypi-..." uv publish dist/reservation/*
```
