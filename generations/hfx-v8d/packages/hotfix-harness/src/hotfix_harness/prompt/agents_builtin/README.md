# `tfc/prompt/agents_builtin/` - Built-in Data-Driven Specialist Definitions

Every built-in specialist role in ThoughtFlow Coder V3 is declared here as a Markdown file with plain frontmatter (`name`, `description`, `tools`, `mutating`, `allowed_subdelegations`, `max_output_tokens`, `reasoning_effort`, `dormant`, and since V4a the optional `budget_share`, a fraction in `(0, 1)` of the cooperative turn budget that the Stage Clock reserves for that role). Custom user/project agents placed in `~/.hotfix/agents/*.md` or `<cwd>/.tfc/agents/*.md` use the exact same schema and are loaded alongside these defaults by `tfc/roles/registry.py`.

## V4a Note: Built-in Bodies Do Not Reach the Model

For built-in roles, the system prompt comes from `tfc/prompt/roles/<role>.md` (Zone 1 disposition) plus `tfc/prompt/skills_builtin/<role>/SKILL.md` (seed skill). The Markdown body below the frontmatter in this folder is only used for custom (user, project) agents and for built-in roles that have no `roles/<role>.md` file. V3a through V3c shipped a Pre-Exit Craft Audit and a live-container playbook in `builder.md`'s body that therefore never reached the Builder; V4a replaced that body with a pointer. Edit `roles/` and `skills_builtin/` to change built-in behavior.
