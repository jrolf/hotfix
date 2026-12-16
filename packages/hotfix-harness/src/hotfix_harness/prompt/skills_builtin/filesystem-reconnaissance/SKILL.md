---
name: filesystem-reconnaissance
description: Survey, prune, target - size the search space before searching it, cut what cannot hold the answer, then run literal searches on what remains.
user-invocable: true
---

# Survey, Prune, Target

Acquire the minimum sufficient context with maximum signal per token. Searching blind costs more than looking first, so every search over an unknown tree follows three steps.

1. **Survey (`ls(path, survey=true)`, `repo_map`)**: See the shape before you search it. A survey lists each folder biggest first with file counts and tags: `excluded`, `nested git repo`, `dependency cache`, `sync folder`, `home system folder`, `large`. Inside a known repository, `repo_map` is the survey.
2. **Prune**: Cut every folder that cannot hold the answer: dependency caches, sync folders, home system folders, build output, and anything the person excluded. Nested git repos are separate projects; search one only when the task names it. Say what you pruned and why in one line.
3. **Target (`grep`, `find`, `ast_search`)**: Search the remaining folders with literal strings first; `grep` matches literally when the pattern has no regex syntax. Start with `grep(mode="count")` or `mode="files_only"` across a folder, then narrow to the top files. When `grep` answers with a broad-search distribution instead of lines, follow its `Next:` suggestion rather than re-running the same search wider.

Then read and verify:

4. **Read complete enclosing scopes (`read_slice`)**: Read `60-180` line slices covering the whole function or class. Hydrated evidence slices in your brief are already read: edit or answer inside them instead of searching for them again.
5. **Query structured data structurally**: On `.json` or `.jsonl` files over `50 KB`, inspect keys or a schema preview first instead of reading the body.
6. **Verify cross-file callers before finishing**: After changing any function, constant, exception, or signature, check callers and `__init__.py` re-exports with `grep` or `ast_search(kind="call")`.

Batch independent read-only calls in one turn so they run at the same time.

## Example: "find my OpenAI key somewhere in my home folder"

- Survey: `ls(path="~", survey=true)` shows `Library/` (home system folder, large), `Dropbox/` (sync folder, large), `node_modules/` caches, `.venv/` caches, and `code/` with 14 nested git repos.
- Prune: skip `Library/`, caches, and anything excluded. Keep dotfiles that hold configuration (`.env`, `.zshrc`, `.config/`) and `code/`.
- Target, in one turn: `grep(pattern="OPENAI_API_KEY", path="~/.zshrc")`, `grep(pattern="OPENAI_API_KEY", path="~/.config", mode="files_only")`, `find(pattern=".env", path="~/code", max_depth=3)`.
- Then `grep(pattern="OPENAI_API_KEY", path=<each .env found>, mode="files_only")`. Report the paths that hold the key, never the key itself.
