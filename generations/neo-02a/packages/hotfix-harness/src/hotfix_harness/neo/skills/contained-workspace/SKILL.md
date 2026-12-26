---
name: contained-workspace
trigger: exec wrapper or mirror directory
description: A host mirror plus a wrapper that runs commands inside another environment.
---

# Contained workspace

## When this skill applies

The tree you are editing is staged for delivery somewhere else. A host directory mirrors files that must land in the scored environment, and a small exec wrapper (for example `./tb_exec` with a sibling `container_workdir/`) is how commands run where the grader looks.

## Inspect first

Read the wrapper script to learn the container workdir path and how stdin and paths are passed. List the mirror directory. Compare host layout to where commands will execute.

## Change

Edit files in the graded mirror tree, not ad-hoc copies at the workspace root that the scorer will never see. Keep paths consistent between mirror and wrapper examples in comments.

## Check

Run verification through the same wrapper the harness will use so stdout, exit codes, and paths match the scored environment. After edits, sync or copy through the documented mechanism before claiming done.

## Do not touch

Do not treat the host root as the live scored tree when a mirror exists. Do not curl or clone upstream sources into the host unless the person asked for network access. Example names like `container_workdir` and `./tb_exec` are one layout, not the identity of every contained task.