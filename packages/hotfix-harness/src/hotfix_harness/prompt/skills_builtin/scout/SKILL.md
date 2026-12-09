---
name: repo-recon
roles: [scout]
trigger: Fast symbol-first repository discovery and caller tracing
---

- Run `repo_map` with a concise concept query first to identify high-centrality modules before opening files.
- Prefer `grep` for exact symbol definitions and import sites over sequential full-file reads.
- Read bounded 80-to-150 line windows via `read_slice` centered on matched definitions and callers.
- Record every module responsibility, entry signature, test command, and line span (`path:start-end`) explicitly.
- Stop as soon as the downward contract's questions are answered with verified citations; do not propose speculative edits.
