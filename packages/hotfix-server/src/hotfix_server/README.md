# `hotfix_server`

The resident Hotfix server. It imports only the Python standard library. It does nothing until a person turns the server on.

- [`__init__.py`](__init__.py): the package version. It imports nothing else.
- [`store.py`](store.py): every file under the server home: read, atomic write, append, rotate, secrets read, and the event log.
- [`settings.py`](settings.py): defaults, the memory-budget check, saved overrides, and the consent record.
- [`keys.py`](keys.py): mint, shape-check, and hash `hfx_key_` keys.
- [`bots.py`](bots.py): the bot registry, pairing, roles, and the per-bot cold and warm step.
- [`chats.py`](chats.py): conversations, message logs, queues, the lease, reply splitting, and pipe message shapes.
- [`admit.py`](admit.py): the admission step and the memory ladder, as pure functions.
- [`listener.py`](listener.py): the loopback HTTP adapter, with Origin, Host, body, token, and in-flight checks.
- [`routes.py`](routes.py): control routes as functions from a request dict to a response dict.
- [`client.py`](client.py): a small caller of the control API.
- [`launcher.py`](launcher.py): the launch entry for this login session, built as text and applied.
- [`keeper.py`](keeper.py): starts the core, watches the heartbeat, and restarts after a crash.
- [`core.py`](core.py): the resident process that holds the lock, the token, the watchers, and the dispatcher.
- [`governor.py`](governor.py): sample the process tree, decide budget actions, and end a tree.
- [`telegram.py`](telegram.py): the Telegram Bot API client on `http.client`.
- [`updates.py`](updates.py): update handling, pairing, and the cold sweeper and warm pollers.
- [`turns.py`](turns.py): the queue, the dispatcher, result handling, and worker supervision.
