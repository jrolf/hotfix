# `tfc` Package Root (`tf-coder-v2`)

`tfc` implements ThoughtFlow Coder V2 on `thoughtflow >= 0.3.1`: a `Hop 0` Thin Strategist coordinating six ephemeral clean-room Specialists (`scout`, `researcher`, `architect`, `builder`, `debugger`, `verifier`), each bounded by an independent 4-Zone `50,000`-token Context MMU and a shared content-addressed Plane B artifact store. Since V7a the interactive Strategist also holds a small set of single-call read-only lookups (`repo_outline`, `read_slice`, `web_search`, `web_fetch`, `mcp_call`); multi-file reconnaissance, every edit and write, shell, and tests stay on specialists, and the eval profile's tool list is unchanged.

## Subpackages

- [`config.py`](config.py) and [`llm_factory.py`](llm_factory.py): Layered plain-dict configuration (`DEFAULT_CONFIG`), workspace model-serving policy enforcement (`AI-SERVER-01` port `8741` or sanctioned remote APIs), and resilient `LLM` / `DM` / `EMBED` client builders. `project_hotfix_dir(cwd)` is the project-scoped durable state root, and for the home directory itself it resolves to `<HOTFIX_HOME>/workspaces/_home_scratch` (`is_unscoped_home_cwd`) so a home launch never reads user configuration back as untrusted project configuration.
- [`mmu/`](mmu/README.md): 4-Zone `50,000`-token Memory Management Unit, pre-ingestion Dual-Representation Shaper (`<=800` tokens inline), and `80%` soft-watermark Epoch Checkpointer.
- [`index/`](index/README.md): AST/regex symbol outline + `import_centrality` repository mapper and `EMBED` + `numpy` / Okapi BM25 hybrid vector index.
- [`graph/`](graph/README.md): Atomic `.tfc/work_graph.json`, content-addressed `.tfc/artifacts/`, ~30 ms throwaway-index git worktree undo, and Mode C contract-locked parallel worktrees.
- [`tools/`](tools/README.md): Narrowed Specialist toolkits (`read_slice`, 3-rung forgiving `edit`, `write`, `bash_scoped`, `search`, `web`, and `4,000`-token progressive MCP gateway).
- [`prompt/`](prompt/README.md): Cache-frozen Zone 1 role dispositions, six minimalist built-in `SKILL.md` playbooks, and lazy Zone 2 project rules.
- [`roles/`](roles/README.md): 7-part downward Task Contracts, `<=1,200`-token upward verdicts, `MMUAgent`, 3-Hop Specialist Admission Gateway, and `Hop 0` `StrategistSession` with deterministic Fresh-Verifier Root Completion Gate.
- [`sovereignty/`](sovereignty/README.md): Secret scrubbing, mode-`0600` secret storage, Strategist-only `CapabilityGate`, SHA-256 hash-chained `AuditLedger`, and repository trust registry.
- [`schedule/`](schedule/README.md): `thoughtflow.CHRON` autonomous job runner and crash-safe durable `InboxStore`.
- [`conversation/`](conversation/README.md): V4b conversation layer. Profiles, session modes, control records, the visible transcript, the specialist conversation brief, durable sessions, and `SessionEngine`, the one object the REPL, TUI, and RPC server drive.
- [`studio/`](studio/README.md): Backwards-compatible Layer 1 + Layer 2 Studio Protocol v2 JSONL RPC server (a thin encoder over `SessionEngine` since V4b).
- [`tui/`](tui/README.md): Pure-Python workbench state reducer and optional lazy-imported `textual` 3-pane terminal UI.
