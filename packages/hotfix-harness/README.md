# hotfix-harness

Pure-Python multi-agent coding harness built on ThoughtFlow (`0.8.0` / Hotfix V5c). This package has **no** Textual, Rich, or `hotfix-coder` dependency: embed it in your own app, drive it over RPC, or use the `hotfix-harness` headless CLI.

V5c adds frozen Version Forge builds, shape-based lanes A/B/C/T with structured Scout maps and narrowed builder leases, shell recon rewrite + turn economy controls, JSON-guaranteed Completion Critic, failure-typed repair with rollback, and a child process-group memory watchdog.

Top-level exports: `DEFAULT_CONFIG`, `load_config`, `StrategistSession`, `SessionEngine`, `build_session`.

```bash
pip install hotfix-harness
hotfix-harness --self-check --bare
hotfix-harness -p "summarize AGENTS.md" --profile eval
hotfix-harness --mode rpc
```

See the monorepo [README](../../README.md) and [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md).