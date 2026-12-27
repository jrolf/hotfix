---
name: filesystem-recon
description: How to get just enough context from a large or unfamiliar codebase before changing it.
---

# Filesystem reconnaissance

Gather the least context that lets you act correctly.

1. Orient shallowly: `file_read` the project root and the README. Never walk `/`, `~`, `.git`, `.venv`, or `node_modules`.
2. Find before reading: `file_search` for the symbol, error text, or test name to get paths and line numbers. Issue independent searches and reads together so they run in parallel.
3. Read whole scopes: use `file_read` with `start` and `limit` to take in the entire enclosing function or class, not fifteen lines of it.
4. Query large data by shape: for big `.json` or `.jsonl` files, look at keys or the first lines with a `shell` command instead of reading everything.
5. Check the callers: after renaming or changing a function, constant, exception, or signature, `file_search` the whole package for every use before you finish.
