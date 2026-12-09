# Filesystem Reconnaissance Playbook (`30-Command Progressive Context Acquisition`)

Canonical progressive context acquisition specification backing Pillar 2 of [`HOTFIX_V5_MASTER_PLAN.md`](HOTFIX_V5_MASTER_PLAN.md). Acquire the minimum sufficient context required to solve the current task by maximizing relevant information per token, tool invocation, and second of wall time: **orient shallowly -> discover candidate paths -> localize matching lines or AST nodes -> read bounded enclosing scopes -> verify cross-file relationships -> stop**.

## 1. Operating Principles

1. **Start with the objective**: Identify the symbol, behavior, file, configuration key, or caller relationship under investigation and pick the most selective operation that can falsify or confirm it.
2. **Scope before searching**: Prefer a known file, then a relevant package/directory, then the workspace root (`cwd` or `@self/`). Never scan `/`, `~`, `.git`, `.venv`, or `node_modules`.
3. **Prefer discovery over ingestion**: Retrieve file paths (`grep(mode="files_only")` / `rg -l`), match counts (`grep(mode="count")` / `rg -c`), and symbol locations (`ast_search` / `repo_map`) before reading full source bodies.
4. **Progress from coarse to fine**: Inventory -> candidate selection -> structural/line localization -> targeted `read_slice` (`40-150` lines covering full enclosing functions/classes) -> caller/export/test verification.
5. **Preserve provenance**: Record exact `path:start-end` citations and distinguish observed source facts from runtime hypotheses.
6. **Query structured data structurally**: Inspect `.json` and `.jsonl` files with `jq 'keys'` or bounded projections rather than dumping megabytes with `cat`.

## 2. The 30 Read-Only Reconnaissance Capabilities

| # | Capability | Primary Role | Recommended Form / Guardrail |
|---:|---|---|---|
| 1 | `pwd` | Confirm physical working directory | `pwd -P` |
| 2 | `ls` | Inspect immediate directory entries | `ls -la <dir>` (use `ls` tool first) |
| 3 | `tree` | Bounded visual hierarchy | `tree -L 2 -I 'node_modules|.git|.venv|__pycache__|dist|build'` |
| 4 | `glob` | Match predictable path patterns | Quote patterns passed to tools (`-g '*.py'`) |
| 5 | `find` | Filter paths by type, name, size, or age | Always `-prune` `.git`/`.venv`/`node_modules` or scope to `./src` |
| 6 | `fd` | Fast `.gitignore`-aware path discovery | `fd -t f -g '*agent*.py' src` |
| 7 | `realpath` | Resolve canonical target paths | `realpath ./src/module.py` |
| 8 | `rg` | Default recursive content & file search | `-l` (files only), `-F` (literal), `-c` (counts), `-n`, `-g`, `--max-columns 240` |
| 9 | `grep` | Stream filtering & POSIX fallback | Never run bare `grep -r .` without `--exclude-dir` |
| 10 | `ast-grep` | Syntax-aware structural code search | `ast-grep run -l python -p 'execute_agent($$$ARGS)' src` |
| 11 | `ctags` | Multi-language symbol definition index | `ctags -x -R src` (Universal Ctags; stdout `-x`, no tag files on disk) |
| 12 | `cat` | Read known tiny files (`< 200` lines) | Check `wc -l -c` and `file` first; use `read_slice` for code |
| 13 | `head` | Sample file headers or top-N pipe output | `head -n 50 file` or `head -c 4096 file` |
| 14 | `tail` | Inspect recent logs or file footers | `tail -n 60 file` (never `tail -f` in bounded agent turns) |
| 15 | `sed` | Exact line-range retrieval | `sed -n '120,180p;180q' file` (never `sed -i` for single-file code edits) |
| 16 | `nl` | Line-numbered source inspection | `nl -ba file \| sed -n '120,180p;180q'` |
| 17 | `strings` | Extract printable clues from opaque binaries | `strings -a -n 8 artifact.bin \| head -n 40` |
| 18 | `wc` | Measure line and byte volume before reading | `wc -l -c file` |
| 19 | `du` | Measure directory footprint | `du -sh ./src` |
| 20 | `file` | Detect text vs binary/archive/data format | `file ./artifact` |
| 21 | `stat` | Inspect byte size, mtime, and mode | macOS `stat -f '%z'`, Linux `stat -c '%s'` |
| 22 | `awk` | Column/predicate extraction and rollups | `awk '$3 > 100 {print $1, $3}'` |
| 23 | `cut` | Fixed-delimiter field projection | `cut -d: -f1` |
| 24 | `jq` | Query JSON and JSONL schemas/records | `jq 'keys' config.json`, `jq -c '.items[:20][] \| {id, name}'` |
| 25 | `yq` | Query structured config files when present on disk | Read-only inspection only (never author `.yaml`/`.yml` in Hotfix repos) |
| 26 | `sort` | Deterministic ordering for ranking or `comm` | `LC_ALL=C sort -u` |
| 27 | `uniq` | Frequency counting on sorted streams | `sort \| uniq -c \| sort -nr \| head -n 20` |
| 28 | `diff` | Unified file or directory comparison | `diff -u old new` (exit `1` means differences exist, not an error) |
| 29 | `comm` | Set intersection / difference on sorted lists | `LC_ALL=C comm -12 sorted_a sorted_b` |
| 30 | `xargs` | Safe batched execution over NUL-delimited paths | `find ./src -type f -name '*.py' -print0 \| xargs -0 -n 50 wc -l` |

## 3. Standardized Upward Evidence Handoff (`Scout` and `Architect`)

```text
Objective: <specific question or interface investigated>
Scope: <directories, globs, and tools searched>
Findings:
- <verified fact> - <relative/path:start-end>
- <verified fact> - <relative/path:start-end>
Cross-File Relationships: <callers, __init__.py exports, paired methods, test files>
Unverified Gaps: <unsearched paths or runtime-only behavior>
Recommended Next Action: <surgical edit or targeted probe>
```
