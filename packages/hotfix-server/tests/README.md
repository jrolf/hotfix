# hotfix-server tests

Hermetic unit tests for the Hotfix server. Run them with `python -m unittest discover -s tests -p 'test_*.py'` from this package. They do not call Telegram, a model, or a painted screen.

The governing rule for Hotfix unit tests is [`docs/TESTING.md`](../../../docs/TESTING.md).

- [`test_package.py`](test_package.py): the package version is a non-empty string.
- [`test_store.py`](test_store.py): home path, atomic JSON, line logs, rotation, secrets read, and events.
- [`test_settings.py`](test_settings.py): defaults, budget validation, save refusal, and consent.
- [`test_keys.py`](test_keys.py): key mint, shape-check order, and digest.
- [`test_bots.py`](test_bots.py): token shape, registry files, the mode step, and pairing.
- [`test_chats.py`](test_chats.py): chat files, queues, leases, reply splitting, and pipe messages.
- [`test_admit.py`](test_admit.py): the memory ladder, admission reasons, and worker picks.
- [`test_import_wall.py`](test_import_wall.py): importing the server modules loads no other Hotfix package, NumPy, Textual, or Rich.
- [`test_listener.py`](test_listener.py): each HTTP refusal, with a real server on a free port.
- [`test_routes.py`](test_routes.py): control routes with a fake `do`.
- [`test_launcher.py`](test_launcher.py): plist and systemd command text.
- [`test_keeper.py`](test_keeper.py): backoff and the next-step decision.
- [`test_client.py`](test_client.py): a stale heartbeat reads as not running.
- [`test_governor.py`](test_governor.py): `ps` parsing, tree memory, each decide rule, and ending a child that allocated 60 MB.
- [`test_telegram.py`](test_telegram.py): fake transport, error classification, token redaction, and `read_update`.
- [`test_core_updates.py`](test_core_updates.py): pairing, strangers, duplicates, stale messages, groups, commands, and the warm-cool sequence.
- [`server_fixtures.py`](server_fixtures.py): shared bot, state, and transport fakes. Not a test module.
- [`smoke_server.py`](smoke_server.py): loopback smoke against a fake Bot API. Not collected by the unit runner.
- [`test_core_turns.py`](test_core_turns.py): queue, dispatch, results, pause, spend, and interrupted workers.
- [`test_ingress.py`](test_ingress.py): identical 401s, a hook that stores and answers 202, a routine hook, and the peer stub.
- [`test_disk.py`](test_disk.py): the 500 MB cap drops the oldest inbox file first.
- [`stub_worker.py`](stub_worker.py): a tiny worker that echoes each turn. Used by the smoke. Not a test module.
