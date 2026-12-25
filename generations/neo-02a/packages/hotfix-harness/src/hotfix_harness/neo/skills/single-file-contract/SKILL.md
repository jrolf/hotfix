---
name: single-file-contract
trigger: TASK.md plus one source file
description: TASK.md defines nouns and exactly one graded solution file.
---

# Single-file contract

## When this skill applies

`TASK.md` sits beside one primary solution file (commonly `solution.py`). The task text names types, bounds, or return shapes you must honor.

## Inspect first

Read `TASK.md` completely before the first write. Extract every noun: parameter names, types, complexity limits, edge cases, and forbidden shortcuts. Skim the starter file if present.

## Change

Implement or fix only that one solution file. Match the contract literally; do not add extra modules or public API surface unless the task asks for it.

## Check

Run the cheapest check that can fail: the project's test command if one exists, otherwise execute the file with a tiny sanity invocation or the check script named in the workspace. A check that only imports the file is acceptable only when nothing stronger exists.

## Do not touch

Do not edit `TASK.md`. Do not scatter logic across helper files when the grader reads a single path. Do not invent hidden reference caches on the host.