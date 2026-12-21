# Role Prompts, Scoped Rules, and Minimalist Skills (`tfc/prompt/`)

TFC V2 replaces V1's single global prompt stack with **role-partitioned, cache-aligned prompt layers** so Zone 1 remains 100% project-independent across runs while Zone 2 and tool results carry project-specific rules and progressive skills.

## Modules and Directories

- [`assemble.py`](assemble.py): Layered role disposition loader (`tfc/prompt/roles/<role>.md` -> `<HOTFIX_HOME>/prompt/roles/<role>.md` -> `<cwd>/.tfc/prompt/roles/<role>.md`, where a 0-byte override file disables the shipped section) plus Zone 2 `AGENTS.md` / `CLAUDE.md` project context loader.
- [`skills.py`](skills.py): Loads each Specialist's `<=250`-word built-in starter playbook from [`skills_builtin/`](skills_builtin) and builds a progressive 1-line `name: trigger` catalog for role-tagged custom skills in `<HOTFIX_HOME>/skills/`, `<cwd>/.hotfix/skills/`, and the legacy `<cwd>/.tfc/skills/`. Session config `skill_dirs` adds client skill roots with the same `<name>/SKILL.md` layout.
- [`rules.py`](rules.py): Cache-safe glob rule matcher injecting matching `.tfc/rules/*.md` or `.cursor/rules/*.md` instructions once per run on `read_slice`, avoiding Zone 1 and Zone 2 prefix invalidation.
- [`identity/`](identity/README.md): Hotfix's identity layer for interactive sessions. `SOUL.md` is appended to `roles/strategist_interactive.md` in Zone 1 by `load_interactive_strategist_disposition`; `ORIGIN.md`, `NATURE.md`, `CRAFT.md`, and `COLLABORATION.md` are reference documents read on demand. `load_identity_doc` checks `<HOTFIX_HOME>/prompt/identity/<name>` before the shipped file (no project layer, so Zone 1 stays project-independent). Eval sessions never load any of it.
- [`identity_router.py`](identity_router.py): Plain-regex matcher that attaches the matching identity reference document to the conversation as a hidden `identity_context` control record (Zone 3) when the person asks who Hotfix is, who built it, whether it is conscious, or what it believes, at most once per document per session.
- [`modes/`](modes/README.md): Per-mode prompt cards delivered in the Zone 4 live tail.
- [`roles/`](roles): Shipped system dispositions for `strategist`, `scout`, `researcher`, `architect`, `builder`, `debugger`, and `verifier`.
- [`skills_builtin/`](skills_builtin): Six minimalist role-scoped starter `SKILL.md` playbooks plus the shared `filesystem-recon` skill.
