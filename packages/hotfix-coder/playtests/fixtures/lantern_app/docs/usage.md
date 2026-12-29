# Using Lantern

`python -m lantern list` prints every task. `--status`, `--tag`, `--priority`, and `--due` narrow the list. The default store is `data/sample_tasks.json`. `--store PATH` or `LANTERN_STORE` points at another file.

`python -m lantern add TITLE` creates the next `T` id. `--due` is `YYYY-MM-DD`. `--priority` is 1, 2, or 3. `--tags` is a comma-separated list. `--notes` stores a short note that `show` prints under the task line.

`python -m lantern done ID` marks one task done. `show ID` prints one task and its notes. `search NEEDLE` looks in titles, notes, and tags.

`python -m lantern summary --today YYYY-MM-DD` prints counts, including overdue tasks. A task due today is not overdue. A task due yesterday is overdue if it is still open. A done task is never overdue.

`python -m lantern export` writes CSV to stdout. `--out FILE` writes a file. The header is `id,title,status,priority,due,tags`. Commas in a title are replaced with spaces so the row stays one line.

`python -m lantern archive` is documented as the way to move done tasks into `data/archive.json`. After archive, `list` should show only tasks that are still open or doing.

The reset hour defaults to 21. `LANTERN_RESET_HOUR` changes it. The hour is used when a later report wants to know whether the evening list has rolled over. It is not used by `list`.

Errors go to stderr. A missing task id exits 1. A blank title exits 1. An unknown command exits 2.

Examples:

```bash
python -m lantern list --status open
python -m lantern list --tag evening
python -m lantern search lamp
python -m lantern show T1
python -m lantern summary --today 2026-12-28
```

`list` with no filter prints every task, including done tasks. `list --status done` prints only done tasks. `search` with an empty needle prints every task, because an empty needle matches everything.

A due day that is not `YYYY-MM-DD` is refused before the store is written. A priority outside 1, 2, 3 is refused the same way. Tags are split on commas, stripped, and kept unique in the order they first appear.

`show` prints the one-line form and, when notes exist, a second line `notes: ...`. `done` prints the task after the status change. `add` prints the new task, including the id Lantern chose.

The sample store is committed with the fixture. A playtest copies the whole folder into a fresh workspace, so a session can edit files without touching the checked-in copy.

