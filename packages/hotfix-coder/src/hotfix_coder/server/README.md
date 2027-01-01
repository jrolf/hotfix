# `hotfix_coder.server`

The `hotfix server` command and the headless worker. This folder may import `hotfix_server` and `engine_client`. It never imports Textual.

- [`cli.py`](cli.py): `status`, `up`, `down`, `restart`, `logs`, and `doctor`. Consent and start confirmation happen in the terminal.
