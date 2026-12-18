# Narrowed Specialist Toolkits (`tfc/tools/`)

TFC V2a eliminates small-model Context Confusion by depriving the `Hop 0` Strategist of all workspace tools and equipping each `Hop 1..3` Specialist with only **4 to 7 domain-specific `thoughtflow.TOOL` primitives**. Every tool scrubs secrets via `redact_text` and routes oversized outputs through the Two-Stage Middle-Out Shaper (`tfc/mmu/shaper.py`).

## Modules

- [`common.py`](common.py): Symlink-safe workspace path confinement (`resolve_workspace_path`), downward contract `allowed_paths` glob lease enforcement (`check_path_lease`), inline-cap bypass tags (`bypass_inline_cap` up to `2,200` tokens), and pre-ingestion observation finalization (`finalize_tool_output`).
- [`read_slice.py`](read_slice.py): Unified single-numbered slice reader (`read_slice`, `DEFAULT_SLICE_LIMIT = 140`) and explicit Plane B range unpacker (`unpack_context(id, start_line, end_line)`). Oversized slices store raw un-numbered text in `ArtifactStore` before adding `"%6d|"` prefixes so unpacked ranges never double-number lines.
- [`edit.py`](edit.py): 4-rung forgiving matcher (Exact -> NFKC/quote/dash/rstrip fuzzy map -> indentation-insensitive line window -> copied `"%6d|"` line-gutter stripping + aligned closest-region hint + atomic `os.replace`) enforcing `allowed_paths`.
- [`write.py`](write.py): Atomic file writer (`write`, restricted to `allowed_paths`) plus `write_contract` for `architect` (restricted exclusively to `.tfc/artifacts/contracts/`).
- [`bash_scoped.py`](bash_scoped.py): Credential-scrubbed `bash_scoped` for `builder` and `debugger`, plus read-only `run_checks` and `git_diff` for fresh-context `verifier`.
- [`search.py`](search.py): `grep`, `find`, `ls`, `repo_map` (AST + `import_centrality` + `VectorIndex`), and `search_artifact` (semantic/BM25 chunk lookup over Plane B artifacts).
- [`web.py`](web.py): Quarantined `web_search` and `web_fetch` exclusively for `researcher`.
- [`mcp_router.py`](mcp_router.py): 4,000-token Direct-vs-Gateway router (`mcp_list`, `mcp_call`, or `<server>__<tool>`) over `thoughtflow.MCP`, mounted strictly inside `researcher`.
