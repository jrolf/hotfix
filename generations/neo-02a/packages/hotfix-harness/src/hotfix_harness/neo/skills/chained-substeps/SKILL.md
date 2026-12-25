---
name: chained-substeps
trigger: chained function stubs in one solution file
description: One solution file grows through dependent steps that must persist.
---

# Chained substeps

## When this skill applies

A single solution file contains multiple functions or stubs where later steps depend on earlier ones. Scaffolding often uses `pass`, `raise NotImplementedError`, or empty bodies awaiting the next increment.

## Inspect first

Read the whole solution file and any local check script. Identify which function is the next incomplete step and what prior steps must already work.

## Change

Implement only the next step in sequence. Keep earlier completed steps stable. Persist each step in the same graded file; do not fork alternate answer files.

## Check

Run the step-local check named in the workspace after each increment. Fix the current step before starting the next. If a check prints partial credit, treat that as the gate for continuing.

## Do not touch

Do not invent a host cache of reference answers. Do not skip ahead to later stubs while earlier checks still fail. Do not delete scaffolding the grader still calls.