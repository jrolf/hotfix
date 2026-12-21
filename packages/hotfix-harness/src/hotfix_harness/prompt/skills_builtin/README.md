# Built-in Seed Skills (`prompt/skills_builtin`)

Compact Zone 1 starter skills (`<=250` words each) loaded automatically for each specialist role (`scout`, `researcher`, `architect`, `builder`, `debugger`, and `verifier`).

`filesystem-recon/` is a shared, user-invocable skill: the progressive context-acquisition protocol (orient shallowly, discover paths, localize lines, read bounded scopes, verify callers). It appears in the Strategist's skill catalog as `filesystem-recon` and is read on demand at `@self/prompt/skills_builtin/filesystem-recon/SKILL.md`.

`self-customize/` is the interactive playbook for making Hotfix one's own: Ring 1 hot-reload, Version Forge relaunch, and generation switching. Its frontmatter sets `interactive_only: true`, so eval catalogs never list it. Interactive sessions read it on demand at `@self/prompt/skills_builtin/self-customize/SKILL.md`.
