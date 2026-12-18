# Hotfix Studio web frontend

Zero-build-step ES module UI shipped inside the Python wheel under `hotfix_studio/web/`.

- [`index.html`](index.html): Four-panel shell (files, editor, terminal, intelligence dock).
- [`style.css`](style.css): Slate and Warm Paper theme aligned with `hotfix_harness.conversation.themes`.
- [`app.js`](app.js): Bootstrap, SSE event wiring, REST calls with `X-Hotfix-Token`.
- [`reducer.js`](reducer.js): Pure side-effect-free agent view reducer (handles `hotfix_*` and `tfc_*` harness events). Unit-tested from Python via `node` when available.