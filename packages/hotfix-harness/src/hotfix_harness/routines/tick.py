"""The per-minute check. The operating system runs this file by path::

    python .../hotfix_harness/routines/tick.py [--now 2026-12-28T09:00]

Most minutes nothing is due, so the first look uses only the standard library and two
small files. Hotfix itself is imported only when there is work.
"""

import os
import sys

# Run by path, Python puts this folder first on ``sys.path``, where ``schedule.py`` and
# ``store.py`` could shadow other modules. Point at the source root instead.
if __name__ == "__main__":
    _HERE = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:] = [entry for entry in sys.path if os.path.realpath(entry or os.curdir) != _HERE]
    sys.path.insert(0, os.path.dirname(os.path.dirname(_HERE)))

from datetime import datetime
import json


def _home():
    """Return the Hotfix home without importing Hotfix (the same rule as ``config.hotfix_home``)."""
    configured = os.environ.get("HOTFIX_HOME") or os.environ.get("TFC_HOME") or "~/.hotfix"
    return os.path.abspath(os.path.expanduser(configured))


def nothing_to_do(home_dir, now):
    """Return True when no trigger is due and no run needs a look."""
    folder = os.path.join(home_dir, "routines")
    try:
        if any(name.endswith(".lock") for name in os.listdir(os.path.join(folder, "locks"))):
            return False
    except OSError:
        pass
    try:
        with open(os.path.join(folder, "scheduler.json"), "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        return True
    if state.get("paused"):
        return True
    for entry in state.get("pending") or []:
        try:
            due = datetime.fromisoformat(str(entry.get("due") or ""))
        except ValueError:
            continue
        if due.tzinfo is not None:
            due = due.astimezone().replace(tzinfo=None)
        if due <= now:
            return False
    if not state.get("earliest_next"):
        return True
    return now < datetime.fromisoformat(state["earliest_next"])


def tick(now, home_dir=None, start=None):
    """Start every routine that is due and return the results of starting them.

    ``start`` replaces ``invoke.invoke`` in tests. A trigger is marked as handled before
    its run starts, so a tick that dies half way never starts the same run twice.
    """
    from hotfix_harness.routines import invoke, schedule, store

    start = start or invoke.invoke
    invoke.mark_interrupted(home_dir)
    state = store.load_scheduler(home_dir)
    if state.get("paused"):
        return []

    baselines = state.get("baselines") or {}
    results = []
    for routine in store.list_routines(home_dir):
        if not routine["enabled"]:
            continue
        for trigger in routine["triggers"]:
            if trigger["kind"] != "schedule" or not trigger["enabled"]:
                continue
            key = store.trigger_key(routine["id"], trigger["id"])
            baseline = store.read_time(baselines.get(key) or "")
            if baseline is None:
                # Hand-written routines have no baseline yet. Start counting now.
                store.set_baselines([key], now, home_dir)
                continue
            decision, moment = schedule.due(trigger, baseline, now, routine["advanced"]["missed_run"])
            if not decision:
                continue
            store.set_baselines([key], now, home_dir)
            if decision == "missed":
                store.append_run_event({
                    "run_id": "%s-%s-missed" % (routine["id"], moment.strftime("%Y%m%d-%H%M%S")),
                    "routine_id": routine["id"], "name": routine["name"], "version": routine.get("version") or 0,
                    "source": "schedule", "source_ref": trigger["id"], "state": "skipped",
                    "summary": "Missed %s. The computer was asleep or off." % schedule.when_text(moment, now),
                    "started_at": store.stamp(now), "started_ts": now.timestamp(), "ended_at": store.stamp(now),
                }, home_dir)
                continue
            note = ""
            if now - moment > schedule.ON_TIME:
                note = "Ran late. It was due %s." % schedule.when_text(moment, now)
            results.append(start(
                routine["id"], "schedule", source_ref=trigger["id"], note=note, now=now, home_dir=home_dir,
            ))
    results.extend(_start_pending(now, home_dir, start, schedule, store))
    store.refresh_next(now, home_dir)
    return results


def _start_pending(now, home_dir, start, schedule, store):
    """Start delayed chain followers that are due, and return those start results.

    Each due entry is removed from the scheduler state before its run starts, so a
    tick that dies half way never starts the same follower twice. ``missed_run``
    and the 24-hour grace work the same way they do for a schedule.
    """
    taken = []

    def _take(state):
        kept = []
        for entry in state.get("pending") or []:
            due = store.read_time(entry.get("due") or "")
            if due is not None and due <= now:
                taken.append(entry)
            else:
                kept.append(entry)
        state["pending"] = kept

    store.update_scheduler(_take, home_dir)
    results = []
    for entry in taken:
        routine = store.load_routine(entry.get("routine_id") or "", home_dir)
        due = store.read_time(entry.get("due") or "")
        if routine is None or not routine["enabled"] or due is None:
            continue
        missed_run = routine["advanced"]["missed_run"]
        late = now - due
        window = schedule.GRACE if missed_run == "run_once" else schedule.ON_TIME
        if late > window:
            store.append_run_event({
                "run_id": "%s-%s-missed" % (routine["id"], due.strftime("%Y%m%d-%H%M%S")),
                "routine_id": routine["id"], "name": routine["name"], "version": routine.get("version") or 0,
                "source": "routine", "source_ref": entry.get("trigger_id") or "", "state": "skipped",
                "summary": "Missed %s. The computer was asleep or off." % schedule.when_text(due, now),
                "started_at": store.stamp(now), "started_ts": now.timestamp(), "ended_at": store.stamp(now),
            }, home_dir)
            continue
        note = ""
        if late > schedule.ON_TIME:
            note = "Ran late. It was due %s." % schedule.when_text(due, now)
        results.append(start(
            routine["id"], "routine", source_ref=entry.get("trigger_id") or "",
            input_text=entry.get("input") or "", parent_run=entry.get("parent_run") or "",
            note=note, now=now, home_dir=home_dir,
        ))
    return results


def main(argv=None):
    """Run one check and return an exit code."""
    args = list(sys.argv[1:] if argv is None else argv)
    now = datetime.now()
    if len(args) == 2 and args[0] == "--now":
        now = datetime.fromisoformat(args[1])
        if now.tzinfo is not None:
            now = now.astimezone().replace(tzinfo=None)
    elif args:
        sys.stderr.write("Usage: hotfix routines tick [--now 2026-12-28T09:00]\n")
        return 2

    home_dir = _home()
    folder = os.path.join(home_dir, "routines")
    os.makedirs(folder, exist_ok=True)
    # The age of this file is the "checked 20s ago" the interface shows.
    with open(os.path.join(folder, "last_check"), "w", encoding="utf-8") as handle:
        handle.write(now.isoformat())
    if nothing_to_do(home_dir, now):
        return 0
    for result in tick(now, home_dir):
        print("%s %s" % (result.get("run_id") or "-", result.get("reason")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
