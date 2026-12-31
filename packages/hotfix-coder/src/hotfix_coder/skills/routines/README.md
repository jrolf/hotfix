# Routines skill

[`SKILL.md`](SKILL.md) teaches the agent to create, change, run, and chain routines through the `hotfix routines` command. It loads through `client_skill_dirs()`, like every folder beside it, and appears only in interactive sessions.

The skill is the agent's only knowledge of routines. When a command or a draft key changes in [`routines/cli.py`](../../routines/cli.py) or `hotfix_harness/routines/store.py`, change it here in the same commit. The skill tells the agent to name `cwd`, to turn desktop and similar names into real paths, and to use `in_minutes` and `delay_minutes` instead of guessing a clock time.
