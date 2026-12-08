# Durable Work Graph, Artifact Store, Git Undo, and Worktrees (`tfc/graph/`)

This package manages durable project state outside model prose under `<cwd>/.tfc/`. Every data structure crossing module seams is a plain Python dict or list persisted atomically via temporary-file write plus `os.replace`.

## Modules

- [`artifacts.py`](artifacts.py): Content-addressed Plane B store (`.tfc/artifacts/`). Stores full oversized tool outputs (`obs_<sha12>.txt`), locked `architect` contracts, git diffs, and long specialist reports, supporting line-numbered slice reads (`read_lines`) and metadata inspection.
- [`undo.py`](undo.py): ~30 ms throwaway-index git worktree snapshot (`snapshot_tree`) and restore (`restore_tree`) using `GIT_INDEX_FILE`, plus non-git file-bytes fallback.
- [`work_graph.py`](work_graph.py): Atomic `.tfc/work_graph.json` holding `tasks`, `contracts`, `runs`, and `artifacts`, plus the deterministic Root Completion Gate check (`unverified_mutating_tasks`).
- [`worktree.py`](worktree.py): Opt-in Mode C contract-locked `git worktree` provisioner and integration merger for disjoint parallel `builder` runs.
