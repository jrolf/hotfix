# Plays

A play is an orchestration pattern the harness runs: scout, draft, split, race, review. The model may call one, or a profile may start one. The kernel stays the loop, the job table, the notice queue, and the status render.

This folder holds the shared machinery every play uses:

- `isolate.py` copies the workspace for one branch and never writes the real tree until a winner is applied.
- `budget.py` gives each branch a share of the remaining tokens and seconds and records what it spent.
- `runner.py` starts branches as jobs, waits for the quorum, stops the rest, and emits one `hotfix_play` event.

Later files add the plays themselves, the specialists, and the plan board.
