# Client skills

This package holds skills that ship with Hotfix Coder. The harness never imports it. An interactive session receives the folder through the neutral `skill_dirs` setting, and the harness loads each `<name>/SKILL.md` the same way it loads `~/.hotfix/skills`.

[`capabilities/`](capabilities/README.md) is the service registry: one `services.json` list that later work uses for key slots, masking, the request tool, and the Keys screen.
