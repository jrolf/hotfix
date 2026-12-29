# Lantern architecture

`lantern.cli` parses arguments and calls the other modules. `lantern.storage` reads and writes the JSON store. `lantern.models` holds one task. `lantern.filters` and `lantern.search` narrow a list. `lantern.schedule` answers due-day questions. `lantern.reports` and `lantern.formatting` turn tasks into text. `lantern.export` writes CSV. `lantern.config` finds the store path and the reset hour. `lantern.validate` checks CLI input. `lantern.errors` names the failures. `lantern.archive` can split done tasks from the rest, and the CLI does not call it yet.

The store is a JSON object with a `tasks` list. A missing file is an empty list. A broken file raises `StoreError`. Ids are `T1`, `T2`, and so on. `next_id` looks at the highest numbered id and adds one. The sample file is `data/sample_tasks.json`.

A task has `id`, `title`, `status`, `priority`, `due`, `tags`, and `notes`. Status is `open`, `doing`, or `done`. Priority is 1, 2, or 3. Due is an ISO day or empty. Tags are unique, stripped strings.

Due-day comparison is lexical on `YYYY-MM-DD`. `due_today` is equality. `upcoming` is an open task whose due day is after today. `overdue` is an open task whose due day is on or before today in the current code. The intended rule is strictly before today.

Reports print a heading and one line per task. The list report sorts by due day, with empty due days last. The summary report counts the three statuses and, when `--today` is set, the overdue count.

The CLI catches `LanternError` and prints the message. It does not print a traceback. Tests call `cli.run` with an argument list and a temporary store.

`python -m lantern` runs `lantern.__main__`, which calls `cli.main`. The package root is the fixture folder, so `python -m lantern` works when the working directory is that folder.

`cli.command_names` lists the eight commands. `cli.describe_command` returns the one-line help for one of them. `models.titles` and `models.ids` are small projections used by tests and by any later report that wants names without the rest of the record.

Storage writes through a temporary folder only in tests. The live CLI writes the store path in place. `save_tasks` creates the parent folder when it is missing, so a new `--store` path does not need a pre-made directory.

The history module is not on the CLI. It can record add and done notes in memory. A later command could print that history. Until then it is unused by `python -m lantern`.
