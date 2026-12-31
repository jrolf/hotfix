# Hyperlog

Hyperlog is the opt-in flight recorder for Hotfix Coder. Ordinary launches record nothing. When a person turns it on, Hotfix writes one local zip they can review and send.

## Modules

- [`platforms.py`](platforms.py): process table, resident memory, footprint, machine memory, and open files. macOS uses `ps` and `proc_pid_rusage`. Linux uses `/proc`. Other platforms record a named failure and continue.
- [`recorder.py`](recorder.py): the sidecar. It samples the Hotfix process tree, tails session events from byte zero, takes snapshots on a worker thread, and applies the safety stop. It imports nothing from Hotfix.
- [`probe.py`](probe.py): in-process evidence. The engine host loads this file by path. It dumps Python stacks on `SIGUSR1`, records crashes, and audits opens, process starts, and connects. Paths only, never file bytes.
- [`bundle.py`](bundle.py): analysis, the facts-only README, fail-closed redaction, the zip, and `hotfix hyperlog`.

## Record

Records live under `<HOTFIX_HOME>/hyperlog/`. The shareable artifact is `hyperlog-YYYYMMDD-HHMMSS-<id>-<version>.zip`. The format name is `hotfix-hyperlog/1`.

The user, support, and engineer notes are in [`docs/HYPERLOG.md`](../../../../../docs/HYPERLOG.md).
