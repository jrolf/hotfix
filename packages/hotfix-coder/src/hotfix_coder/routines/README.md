# Routines runner and command (`hotfix_coder.routines`)

- [`runner.py`](runner.py): carries out one run. It is Neo without a screen: it hosts the pinned harness through `engine_client.open_engine`, sends one message, follows the events, enforces a stop request and the optional limits, and writes the record. The session is saved in the run's own folder, so runs never appear in chat History.
- [`cli.py`](cli.py): `hotfix routines`. People, scripts, agents, and the scheduler share it. `caller()` tells an agent from a person by `HOTFIX_CLIENT_ID` and `HOTFIX_RUN_ID`. From an agent, anything that would persist becomes a proposal the person clicks.
- [`launcher.py`](launcher.py): puts a `hotfix` that means this install first on an agent's `PATH`.

The card and dashboard are in `neo_v7/routines_ui.py`, `routines_screen.py`, and `routines_view.py`. The agent's guide is [`skills/routines/SKILL.md`](../skills/routines/SKILL.md).
