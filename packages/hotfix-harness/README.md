# hotfix-harness

Pure-Python multi-agent coding harness built on ThoughtFlow. This package has **no** Textual, Rich, or `hotfix-coder` dependency: embed it in your own app, drive it over RPC, or use the `hotfix-harness` headless CLI.

Top-level exports: `DEFAULT_CONFIG`, `load_config`, `StrategistSession`, `SessionEngine`, `build_session`.

```bash
pip install hotfix-harness
hotfix-harness --self-check --bare
hotfix-harness -p "summarize AGENTS.md" --profile eval
hotfix-harness --mode rpc
```

See the monorepo [README](../../README.md) and [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md).