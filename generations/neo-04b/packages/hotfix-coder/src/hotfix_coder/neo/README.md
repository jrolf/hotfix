# Hotfix Coder Neo Demo

`hotfix_coder.neo` is a standalone, clickable prototype of the Neo terminal interface for Hotfix Coder. It runs a canned, scripted session with simulated onboarding, specialist lanes, diffs, menus, and a Design Lab for comparing visual variants live.

## Running the demo

```text
hotfix neo-demo
```

Or directly via Python:

```text
python -m hotfix_coder.neo
```

Useful flags:

- `--skip-onboarding` skips the first-run sequence and opens straight into the workspace.
- `--palette NAME` selects the starting palette (`ember`, `slate-neon`, or `arcade`).
- `--speed FLOAT` scales the canned replay speed (default `1.0`).
- `--shots DIR` renders named SVG screenshots headlessly into `DIR` and exits.

## Variants in the Design Lab

Open the Design Lab from the `Lab` button in the header or by pressing `F2`:

- `palette`: `ember`, `slate-neon`, `arcade`
- `mark`: `drawn` (block-character flame plus bold HOTFIX), `emoji`
- `nav`: `menu` (Menu button plus anchored dropdowns), `bar` (persistent top menu bar)
- `rail`: `right`, `left`, `hidden`
- `density`: `live` (open while running, folded when done), `folded`, `expanded`
- `motion`: `full`, `subtle`, `off`
- `controls`: `inside` (turn controls inside the composer frame), `strip` (below the composer)

## Scope

This package is a self-contained UI prototype. It does not import `hotfix_harness`, does not connect to any model provider or local server, and does not read API keys or the system clipboard.
