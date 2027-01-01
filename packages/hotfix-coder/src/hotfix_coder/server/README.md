# `hotfix_coder.server`

The `hotfix server` command and the headless worker. This folder may import `hotfix_server` and `engine_client`. It never imports Textual.

- [`cli.py`](cli.py): `status`, `up`, `down`, `restart`, `logs`, `doctor`, bot commands, chat commands, and the hidden `worker` subcommand. Consent and start confirmation happen in the terminal.
- [`worker.py`](worker.py): hosts a harness for one conversation, reads turns from stdin, and writes results to stdout.
