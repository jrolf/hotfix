# Role Prompts, Scoped Rules, and Minimalist Skills (`tfc/prompt/`)

TFC V2 replaces V1's single global prompt stack with **role-partitioned, cache-aligned prompt layers** so Zone 1 remains 100% project-independent across runs while Zone 2 and tool results carry project-specific rules and progressive skills.

## Modules and Directories

- [`assemble.py`](assemble.py): Layered role disposition loader (`tfc/prompt/roles/<role>.md` -> `<HOTFIX_HOME>/prompt/roles/<role>.md` -> `<cwd>/.tfc/prompt/roles/<role>.md`, where a 0-byte override file disables the shipped section) plus Zone 2 `AGENTS.md` / `CLAUDE.md` project context loader.
- [`skills.py`](skills.py): Loads each Specialist's `<=250`-word built-in starter playbook from [`skills_builtin/`](skills_builtin) and builds a progressive 1-line `name: trigger` catalog for role-tagged custom skills in `<HOTFIX_HOME>/skills/` and `<cwd>/.tfc/skills/`.
- [`rules.py`](rules.py): Cache-safe glob rule matcher injecting matching `.tfc/rules/*.md` or `.cursor/rules/*.md` instructions once per run on `read_slice`, avoiding Zone 1 and Zone 2 prefix invalidation.
- [`roles/`](roles): Shipped system dispositions for `strategist`, `scout`, `researcher`, `architect`, `builder`, `debugger`, and `verifier`.
- [`skills_builtin/`](skills_builtin): Six minimalist role-scoped starter `SKILL.md` playbooks.
