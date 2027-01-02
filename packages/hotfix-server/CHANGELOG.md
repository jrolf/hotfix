# Changelog (`hotfix-server`)

## [Unreleased]

### Fixed

- Status now reports the real queue depth. A bot stays warm while one of its turns is running. `GET /v1/events` long-polls the audit trail.

### Added

- Ingress listener, API key registry, webhooks, and `hotfix server send`.
- Lease, release, and reply routes so a Coder window can take a conversation.
- Disk cap of 500 MB, Windows process sampling, and `scripts/server_soak.py`.
- First package. `hotfix-server` ships with Hotfix and does nothing until a person turns the server on.
- Data and rules: store, settings, keys, bots, chats, and admission, with no process yet.
- Process: keeper, core, loopback control API, launcher, and the `hotfix server` command.
- Governor: memory ladder, worker caps, core recycle, and log rotation.
- Telegram: Bot API client, pairing, cold and warm watching, and bot commands.
- Turns: headless workers, the queue, result handling, and conversation commands.
