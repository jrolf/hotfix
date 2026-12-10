# hotfix-harness

Pure-Python multi-agent coding harness built on ThoughtFlow (`0.10.0` / Hotfix V6a). This package has **no** Textual, Rich, or `hotfix-coder` dependency: embed it in your own app, drive it over RPC, or use the `hotfix-harness` headless CLI.

V5c adds frozen Version Forge builds, shape-based lanes A/B/C/T with structured Scout maps and narrowed builder leases, shell recon rewrite + turn economy controls, JSON-guaranteed Completion Critic, failure-typed repair with rollback, and a child process-group memory watchdog.

V5d keeps that spine and adds Cursor-style seams: rich stage handoffs, a verification evidence ladder (including `verifier_blocked`), `verify_recipe` inheritance, an acceptance author that is on outside eval and A/B-gated under SAGE, and a session handoff ledger for longer-horizon continuity. It does not add default roles, depth, or parallel builders.

V6a records the move before the tool. Builder and debugger beats start from doctrine (no model call before the first lane A edit), later beats call `DECIDE` on a compact state, and `allow` binds the tool class while Zone 1 schemas stay frozen. The specialist close is one `THOUGHT`. A scrape or a synthetic handoff is only the rescue. `verifier_blocked` stays a policy block with no model call. Set `enable_phase_decide`, `enable_closing_thought`, `enable_stop_decide`, `enable_delegate_decide`, or `enable_repair_decide` to false to restore that slice of the V5d path.

Top-level exports: `DEFAULT_CONFIG`, `load_config`, `StrategistSession`, `SessionEngine`, `build_session`.

```bash
pip install hotfix-harness
hotfix-harness --self-check --bare
hotfix-harness -p "summarize AGENTS.md" --profile eval
hotfix-harness --mode rpc
```

See the monorepo [README](../../README.md) and [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md).