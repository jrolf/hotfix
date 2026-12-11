# `tfc/ext/` - V3 Extensibility, Copy-On-Import, Policy, Hooks, and Self-Evolution

This package houses ThoughtFlow Coder V3's lean extensibility kernel and sovereign self-evolution machinery. All runtime extensions are read exclusively from `<HOTFIX_HOME>` (`~/.hotfix/`) and `<cwd>/.tfc/` so external ecosystems (`.cursor/`, `.agents/`, `.claude/`) never leak into runtime execution.

## Modules

- `importer.py`: Copy-On-Import pipeline (`scan_external_configs`, `apply_import`, `diff_imports`) with `.tfc > .cursor > .agents > .claude` precedence and SHA-256 provenance tracking in `imports.json`. `discover_external_mcp_servers` deduplicates candidate config files by real path and expands Cursor's `${userHome}` / `${workspaceFolder}` macros (and preserves `${env:VAR}` references) before any secret scan, and `_sanitize_mcp_config` scrubs literal credentials out of `headers` exactly as it already did for `env`.
- `tools_loader.py`: Unified tool loader for `.tfc/tools/*.py` (AST-verified) and lazy `.tfc/mcp.json` servers with automatic `tool_search` / `tool_call` collapse above `8` direct tools or `4,000` tokens.
- `policy.py`: Deterministic `Deny > Ask > Allow` policy engine loaded from `.tfc/policy.json`.
- `hooks.py`: 4-event lifecycle hook bus (`session_start`, `before_tool`, `after_tool`, `before_stop`) loaded from `.tfc/hooks.json`.
- `capabilities.py`: Ring 1 capability authoring (`propose_capability`), `human_turn_token` verbal + UI approval verification, and `capabilities.jsonl` SHA-256 ledger.
- `version_forge.py`: Side-by-side frozen builds under `<HOTFIX_HOME>/versions/hotfix-<slug>`: `fork_harness_version`, `test_harness_version`, `activate_harness_version`, `revert_to_previous`, and `delete_forged_version` (inactive, unverified forks only, recorded in `forge_ledger.jsonl`). Each `list_forged_versions` row reports `changed_files_count`, the diff against the fork baseline, and a summarized `last_test` verdict; the zero-diff rule that refuses `test` and `activate` on an unchanged fork lives in the agent-facing `manage_harness_version` tool, not here, so frozen eval snapshots keep their semantics. Builds are edited through the `@forge/<version>/` lease in `tools/common.py`, which refuses the running build, the forge manifest, and the constitutional frozen paths.
- `evolution.py`: Ring 2 shadow-worktree core engine self-evolution, immutable constitutional guard, `unittest` + `--self-check` promotion gate, and `tfc evolve rollback`.
