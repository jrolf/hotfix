# Hotfix Coder Neo V2

`hotfix_coder.neo_v2` is the second-pass clickable prototype of the Hotfix Coder interface, incorporating the comparative review against production (`interface.py` / `panels.py`) and `neo-demo`.

## Running the prototype

```text
hotfix neo-v2
```

Or via Python:

```text
python -m hotfix_coder.neo_v2
```

Flags:

- `--skip-onboarding` jumps straight to the workspace.
- `--palette NAME` selects `crimson` (default), `slate-neon`, or `arcade`.
- `--speed FLOAT` scales the canned replay speed (default `1.0`).
- `--shots DIR` renders named SVG screenshots into `DIR` and exits.

## Scope

Self-contained UI prototype using stdlib, `textual`, and `rich` only. Does not import `hotfix_harness` or `hotfix_coder.interface`, and makes no network or credential calls.
