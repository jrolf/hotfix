---
name: filesystem-reconnaissance
description: Progressive 30-command context acquisition protocol (orient shallowly -> discover paths -> localize lines/AST -> read bounded scopes -> verify callers).
user-invocable: true
---

# Progressive Filesystem Reconnaissance Protocol

Acquire the minimum sufficient context to answer or implement accurately with maximum signal per token:

1. **Orient shallowly (`ls`, `repo_map`, `find`)**: Confirm directory structure and package boundaries first. Never recursively scan `/`, `~`, `.git`, `.venv`, or `node_modules`.
2. **Discover before ingesting (`grep(mode="files_only")`, `grep(mode="count")`, `ast_search`)**: Retrieve candidate file paths, match counts, and AST symbol spans before opening full file contents. Batch independent read-only calls (`grep`, `find`, `ast_search`, `read_slice`) in a single assistant turn so they execute concurrently.
3. **Read complete enclosing scopes (`read_slice`)**: Read targeted `60-180` line slices covering the entire enclosing function or class rather than tiny `15`-line fragments or blind full-file dumps.
4. **Query structured data structurally (`jq`, schema headers)**: On large `.json` or `.jsonl` files (`> 50 KB`), inspect top-level keys/schema first (`jq 'keys'`, `head -n 5`, or `read_slice` schema preview) instead of running `cat`.
5. **Verify cross-file callers before finishing**: After editing or renaming any function, constant, exception, or signature, run `grep` or `ast_search(kind="call")` across the package and `__init__.py` re-exports to ensure zero callers were missed.
