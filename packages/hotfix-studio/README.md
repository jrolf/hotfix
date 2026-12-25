# Hotfix Studio

Hotfix Studio is a zero-Electron browser IDE and multi-harness arena powered by `hotfix-harness`. It launches a local Python daemon on loopback, opens your OS browser to a four-panel workbench (files, editor, terminal, intelligence dock), and drives conversational harnesses through JSONL RPC, ACP, or one-shot task runners without surrendering secrets to the page. The page can connect a model, switch sessions, review causal diffs, and restore a checkpoint. `hotfix-studio --doctor` prints a read-only health report.

## Quick start

```bash
pip install hotfix-studio
cd your-repo
hotfix-studio
```

Or via the unified CLI:

```bash
hotfix studio --workspace .
```

## Package layout

- [`src/hotfix_studio/`](src/hotfix_studio/README.md): Python daemon (REST + SSE), workspace jail, arena scratch copies, session hub, loopback LLM gateway, control room probes.
- [`src/hotfix_studio/web/`](src/hotfix_studio/web/README.md): Static ES-module frontend (no npm build step).
- [`tests/`](tests/README.md): Offline `unittest` suite. Governing rule: [`docs/TESTING.md`](../../docs/TESTING.md).
- [`docs/`](docs/README.md): Product vision and strategy notes.

## Security defaults

The HTTP server binds to `127.0.0.1` unless you pass `--allow-remote`. Mutating API routes require the per-process `X-Hotfix-Token` header (or `X-Harness-Token` for compatibility). Subprocess environments are scrubbed via `hotfix_harness.sovereignty.scrubbed_subprocess_env` so vault secrets never leak into agent shells.