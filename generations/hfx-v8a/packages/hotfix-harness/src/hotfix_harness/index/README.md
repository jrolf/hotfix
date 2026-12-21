# Semantic & Structural Index (`tfc/index/`)

Under a `50,000`-token per-agent ceiling, agents cannot dump dozens of files or 100 KB logs into attention just to locate one function. `tfc/index/` provides sub-millisecond retrieval over repository symbols, offloaded Plane B artifacts, and archived history epochs.

## Modules

- [`symbols.py`](symbols.py): Extracts top-level classes, functions, line spans, first-line docstrings, and import edges across Python (`ast` with regex fallback), TypeScript/JavaScript, Go, and Rust, computing normalized `import_centrality` for `repo_map`.
- [`vectors.py`](vectors.py): Pairs `thoughtflow.EMBED` with a contiguous `numpy` `float32` L2-normalized matrix (`scores = matrix @ q`) persisted to `.npz` cache on disk, and automatically degrades to a pure-Python BM25 lexical + AST symbol ranker (plus `thoughtflow.embed.cosine_retrieve`) whenever no embedding endpoint is configured.
