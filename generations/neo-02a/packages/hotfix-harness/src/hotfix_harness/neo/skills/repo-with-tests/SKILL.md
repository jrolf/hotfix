---
name: repo-with-tests
trigger: test runner present
description: A repository tree with a test runner or a tests/ directory.
---

# Repo with tests

## When this skill applies

The workspace is a software project meant to be checked by automated tests. You see a `tests/` tree, or project metadata that defines how tests run (`pyproject.toml`, `pytest.ini`, `setup.cfg`, `tox.ini`, `Makefile` test targets, `package.json` scripts, `Cargo.toml`, or similar).

## Inspect first

Read the task or failing output the person gave you. Locate the project's documented test entrypoint. List `tests/` or the package named in the error. Open the failing test file only to learn which production code it exercises, not to patch expectations.

## Change

Edit the production source files the failing test names. Keep edits minimal and localized to the reported failure.

## Check

Run the smallest command that reproduces the failure (one file, one test name, or the project's shortest documented test target). Read stderr. Rerun until that command passes.

## Do not touch

Do not edit, delete, or skip tests to greenwash a run. Do not weaken assertions. Do not modify baseline or lock files unless the task explicitly requires dependency work.