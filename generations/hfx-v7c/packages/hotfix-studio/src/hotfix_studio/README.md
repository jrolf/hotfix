# `hotfix_studio` Python package

Hotfix Studio is a loopback-only browser IDE daemon. The package serves static assets from [`web/`](web/README.md), exposes REST + SSE APIs from [`server.py`](server.py), and orchestrates harness sessions through [`session_hub.py`](session_hub.py).

## Key modules

| Module | Role |
| --- | --- |
| [`cli.py`](cli.py) | `hotfix-studio` entry: bind loopback, open browser, `--self-check`, and `--doctor`. |
| [`editor_ops.py`](editor_ops.py) | Cmd+K inline rewrite. Returns a diff and does not write the file. |
| [`server.py`](server.py) | Threading HTTP server, CSRF `hfx_*` tokens, `/api/*` routes. |
| [`session_hub.py`](session_hub.py) | Hotfix / Pi JSONL, ACP, and task drivers plus Arena slot hubs. |
| [`gateway.py`](gateway.py) | Loopback LLM proxy with budget guard and SSE telemetry. |
| [`workspace_fs.py`](workspace_fs.py) | Path jail, editor CRUD, git status/diff, checkpoints. |
| [`arena.py`](arena.py) | Scratch worktree copy, diff, adopt, discard. |
| [`vault_bridge.py`](vault_bridge.py) | `~/.hotfix/studio/` UI state and harness secret bridge. |
| [`catalog.py`](catalog.py) | Models, endpoints, harness health from `hotfix_harness`. |
| [`control_room.py`](control_room.py) | Read-only MLX/Ollama/memory/credential probes. |
| [`terminal_mgr.py`](terminal_mgr.py) | Scrubbed workspace shell runner. |
| [`task_runner.py`](task_runner.py) | One-shot external harness invocations through the gateway. |