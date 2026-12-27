# Suspension inbox (`schedule/`)

[`inbox.py`](inbox.py) holds `InboxStore`, a crash-safe file-backed queue for a session that paused on a question or an approval. It saves the paused `MEMORY` as JSON and marks an item resolved **only after** the resumed session is safely on disk. `hotfix-harness inbox list` and `inbox reply` read it.

Scheduled work used to live here as `ChronService`. It is now [`routines/`](../routines/README.md), run with `hotfix routines`.
