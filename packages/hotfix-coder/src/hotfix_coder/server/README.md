# `hotfix_coder.server`

The `hotfix server` command and the headless worker. This folder may import `hotfix_server` and `engine_client`. It never imports Textual.

- [`cli.py`](cli.py): `status`, `up`, `down`, `restart`, `logs`, `doctor`, bot commands, chat commands, and the hidden `worker` subcommand. Consent and start confirmation happen in the terminal. An agent with an open Coder window writes a proposal instead.
- [`worker.py`](worker.py): hosts a harness for one conversation, reads turns from stdin, and writes results to stdout.
- [`proposals.py`](proposals.py): proposal files under the server home, taken by the Coder window that should show the card.
