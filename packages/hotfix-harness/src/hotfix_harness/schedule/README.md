# Scheduling & Crash-Safe Suspension Inbox (`tfc/schedule/`)

This package wraps `thoughtflow.CHRON` for unattended recurring coding tasks and provides a crash-safe file-backed suspension inbox (`InboxStore`) so paused `ask_user` / capability-approval sessions survive process restarts cleanly.

## Modules

- [`inbox.py`](inbox.py): `InboxStore` persisting suspended `MEMORY` JSON snapshots and closing inbox items (`status = "resolved"`) **strictly after** durable post-resume session persistence succeeds.
- [`chron_runner.py`](chron_runner.py): `ChronService` loading global (`<HOTFIX_HOME>/chron.json`) and trusted workspace (`.tfc/chron.json`) job definitions into `thoughtflow.CHRON`, executing due jobs via `StrategistSession`, and routing suspended runs into `InboxStore`.
