# Lantern

Lantern is a small command-line task list. Tasks live in `data/sample_tasks.json`. Run it from this folder:

```bash
python -m lantern list
python -m lantern add "Sweep the porch" --due 2026-12-30 --tags house
python -m lantern done T1
python -m lantern summary --today 2026-12-28
python -m lantern export
python -m lantern archive
```

`archive` moves done tasks into `data/archive.json` and leaves the open list shorter. That command is part of the documented interface.

The tests are:

```bash
python -m unittest discover -s tests -p 'test_*.py'
```

See `docs/usage.md` for the command list and `docs/architecture.md` for the module map.

A task has an id, a title, a status, a priority, an optional due day, tags, and notes. Status is `open`, `doing`, or `done`. The sample list has four tasks: lock the shed, charge the lamp, write the week note, and return the ladder.

`LANTERN_STORE` overrides the task file. `LANTERN_RESET_HOUR` overrides the evening reset hour, which defaults to 21.
