# Routines engine (`hotfix_harness.routines`)

Saved agent work: what it is, when it starts, and what each run did. Standard library plus ThoughtFlow's cron parser. The half that hosts a harness is [`hotfix_coder/routines/`](../../../../hotfix-coder/src/hotfix_coder/routines/README.md). The guide for people is [`docs/ROUTINES.md`](../../../../../docs/ROUTINES.md).

- [`store.py`](store.py): the files. Routines and their versions, the run ledger, proposals, and scheduler state. `check_routine` is the one place that says what is wrong with a routine.
- [`schedule.py`](schedule.py): when a trigger fires and how it reads in words. Pure functions that are given the time. A schedule is a cron, an interval, one absolute time, or `in_minutes`. A chain may carry `delay_minutes`.
- [`invoke.py`](invoke.py): the one door. Every run starts through `invoke`, whatever asked for it. Also stopping, Pause All, and closing runs whose process died. A new kind of trigger is one more caller of `invoke`.
- [`tick.py`](tick.py): the per-minute check. The operating system runs it by path. It imports Hotfix only when something is due, including a delayed chain start waiting in the scheduler state.
- [`waker.py`](waker.py): the one entry in the operating system: launchd, systemd or crontab, or Task Scheduler.
- [`notify.py`](notify.py): one desktop notification.

`__init__.py` imports nothing on purpose, so the tick stays cheap.
