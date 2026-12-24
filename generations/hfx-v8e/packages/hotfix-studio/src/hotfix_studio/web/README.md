# Hotfix Studio web frontend

Zero-build-step ES module UI shipped inside the Python wheel under `hotfix_studio/web/`.

- [`index.html`](index.html): Four-panel shell (files, editor, terminal, intelligence dock) plus Connect, Settings, and Logs drawers.
- [`style.css`](style.css): Slate and Warm Paper theme. Settings can swap any of the twelve harness palettes onto the same CSS variables.
- [`app.js`](app.js): Bootstrap, SSE frame reader, REST calls with `X-Hotfix-Token`, chat rendering, editor commands, and the diff scrubber.
- [`surface.js`](surface.js): Markdown, "You said" chips, prose-versus-proof cards, and trace-group summaries. No DOM and no network.
- [`editor.js`](editor.js): Multi-tab buffer. Uses [`vendor/codemirror.js`](vendor/codemirror.js) when that bundle loads, and a textarea when it does not.
- [`reducer.js`](reducer.js): Pure agent view reducer with no side effects (handles `hotfix_*` and `tfc_*` harness events, decisions, plans, turn results, failures, and harness switches). Unit-tested from Python via `node` when available.