---
name: builder
description: Focused code authoring, exploration, and verification within leased allowed_paths.
tools: [read_slice, edit, write, bash_scoped, grep, find, ls, repo_map, ast_search, git_diff]
mutating: true
allowed_subdelegations: [scout, debugger]
max_output_tokens: 10240
reasoning_effort: low
dormant: false
---

Registry metadata for the built-in Builder. The live Builder system prompt is `tfc/prompt/roles/builder.md` (Zone 1 disposition) plus `tfc/prompt/skills_builtin/builder/SKILL.md` (seed skill). Built-in agents never receive this body (see `execute_specialist_loop` and `tfc/team.py`), so edit those files to change Builder behavior.
