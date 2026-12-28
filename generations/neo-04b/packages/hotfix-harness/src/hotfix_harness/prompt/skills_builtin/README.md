# Built-in skills

Skills shipped inside this harness. Each folder holds one `SKILL.md`. A skill marked `interactive_only: true` in its frontmatter is left out of eval sessions; the others are part of how the harness works there too, so changing one changes the eval prompt.

| Skill | Eval | Purpose |
|---|---|---|
| `filesystem-recon` | yes | Gather just enough context before acting |
| `self-customize` | no | Change how Hotfix works, from a skill to a whole custom version |
| `skill-author` | no | Find or write a new skill |
