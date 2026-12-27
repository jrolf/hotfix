"""The one door: every run of a routine starts here, whatever asked for it.

A schedule, a person, an agent, another routine, and the command line all call
``invoke``. It decides whether the run may start, writes the first ledger line, and
starts a detached process that does the work. It never waits for that process.
"""

from datetime import datetime
import json
import os
import signal
import subprocess
import sys
import time

from hotfix_harness.routines import store


# A chain of routines starting routines stops here.
CHAIN_LIMIT = 5
STOP_WAIT_S = 12.0
# A lock with no process id belongs to an ``invoke`` that is still starting its process.
LOCK_START_S = 30.0


def process_alive(pid):
    """Return True while process ``pid`` is running."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform.startswith("win"):
        listing = subprocess.run(
            ["tasklist", "/FI", "PID eq %d" % pid, "/NH"], capture_output=True, text=True,
        )
        return str(pid) in (listing.stdout or "")
    try:
        # A finished child of this very process stays visible until it is collected.
        os.waitpid(pid, os.WNOHANG)
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# ------------------------------------------------------------------ locks


def _lock_path(routine_id, home_dir):
    """Return the file that marks a routine as running."""
    return os.path.join(store.routines_home(home_dir), "locks", "%s.lock" % routine_id)


def lock_holder(routine_id, home_dir=None):
    """Return the live lock of a routine as a dict, or ``None``. A dead run's lock is removed."""
    path = _lock_path(routine_id, home_dir)
    if not os.path.exists(path):
        return None
    try:
        age = time.time() - os.path.getmtime(path)
    except OSError:
        return None
    holder = store.read_json(path, {}) or {}
    if holder.get("pid"):
        if process_alive(holder["pid"]):
            return holder
    elif age < LOCK_START_S:
        return holder
    release_lock(routine_id, home_dir)
    return None


def take_lock(routine_id, run_id, home_dir):
    """Claim a routine for one run. Return False when another run holds it."""
    if lock_holder(routine_id, home_dir) is not None:
        return False
    path = _lock_path(routine_id, home_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        handle_no = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(handle_no, "w", encoding="utf-8") as handle:
        json.dump({"run_id": run_id, "pid": 0}, handle)
    return True


def set_lock_pid(routine_id, run_id, pid, home_dir=None):
    """Record which process owns a routine's lock."""
    store.write_json(_lock_path(routine_id, home_dir), {"run_id": run_id, "pid": pid})


def release_lock(routine_id, home_dir=None):
    """Free a routine for its next run."""
    try:
        os.remove(_lock_path(routine_id, home_dir))
    except OSError:
        pass


# ------------------------------------------------------------------ starting


def runner_argv():
    """Return the command that carries out a run; the run's id is added to the end.

    The tick, the command line, and the interface all run on the Python this install
    lives in, so the same Python carries out the run.
    """
    return [sys.executable, "-m", "hotfix_coder", "routines", "exec"]


def _start_process(argv, log_path):
    """Start ``argv`` detached from this process, with its output in ``log_path``."""
    options = {}
    if sys.platform.startswith("win"):
        options["creationflags"] = 0x08000000 | 0x00000200  # no window, own process group
    else:
        options["start_new_session"] = True
    with open(log_path, "ab") as log:
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)


def _refuse(record, reason, home_dir):
    """Record a run that never started and return the answer for the caller."""
    record.update({"state": "skipped", "reason": reason, "summary": reason, "ended_at": record["started_at"]})
    store.append_run_event(record, home_dir)
    return {"ok": False, "reason": reason, "run_id": record["run_id"], "state": "skipped"}


def invoke(routine_id, source, source_ref="", input_text="", parent_run="", draft=None,
           note="", now=None, argv=None, home_dir=None):
    """Start one run of a routine and return ``{"ok", "reason", "run_id", "state"}``.

    Args:
        routine_id: the saved routine to run. Ignored when ``draft`` is given.
        source: ``schedule``, ``person``, ``cli``, ``agent``, or ``routine``.
        source_ref: the trigger, chat, or run behind the source.
        input_text: text handed to this run on top of the routine's prompt.
        parent_run: the run that asked for this one, which makes it part of a chain.
        draft: an unsaved routine to run once, for trying it before approving it.
        note: why this run is unusual, such as running late.
        now: the time, for tests.
        argv: the runner command, for tests.
    """
    now = now or datetime.now()
    routine = store.normalize_routine(draft) if draft else store.load_routine(routine_id, home_dir)
    if routine is None:
        return {"ok": False, "reason": "There is no routine named %s." % routine_id, "run_id": "", "state": ""}
    routine_id = routine["id"]
    by_hand = source in ("person", "cli")
    if source in ("agent", "routine") and routine["advanced"]["agent_start"] == "ask":
        return {"ok": False, "reason": "needs_approval", "run_id": "", "state": ""}

    parent = store.find_run(parent_run, home_dir) if parent_run else None
    chain = []
    if parent is not None:
        chain = list(parent.get("chain") or []) + [parent["routine_id"]]

    # Milliseconds keep two runs of one routine in the same second apart.
    run_id = "%s-%s" % (routine_id, now.strftime("%Y%m%d-%H%M%S-") + "%03d" % (now.microsecond // 1000))
    record = {
        "run_id": run_id,
        "routine_id": routine_id,
        "name": routine["name"],
        "version": routine.get("version") or 0,
        "source": source,
        "source_ref": source_ref,
        "parent_run": parent_run,
        "chain": chain,
        "input": str(input_text or ""),
        "note": note,
        "state": "starting",
        "started_at": store.stamp(now),
        "started_ts": now.timestamp(),
    }
    if store.load_scheduler(home_dir).get("paused") and not by_hand:
        return _refuse(record, "Everything is paused.", home_dir)
    if source == "schedule" and not routine["enabled"]:
        return _refuse(record, "The routine is paused.", home_dir)
    if routine_id in chain:
        return _refuse(record, "This routine already ran earlier in the same chain.", home_dir)
    if len(chain) >= CHAIN_LIMIT:
        return _refuse(record, "The chain reached its limit of %d routines." % CHAIN_LIMIT, home_dir)
    if not take_lock(routine_id, run_id, home_dir):
        return _refuse(record, "The previous run was still going.", home_dir)

    try:
        folder = store.run_dir(routine_id, run_id, home_dir)
        os.makedirs(folder, exist_ok=True)
        # The run keeps the exact definition it started with, so an edit while it
        # is going changes the next run and not this one.
        store.write_json(os.path.join(folder, "routine.json"), routine)
        store.write_json(os.path.join(folder, "run.json"), record)
        store.append_run_event(record, home_dir)
        command = list(argv or runner_argv()) + [run_id]
        process = _start_process(command, os.path.join(folder, "process.log"))
    except OSError as exc:
        release_lock(routine_id, home_dir)
        reason = "The run could not start: %s" % exc
        store.append_run_event(
            {"run_id": run_id, "state": "failed", "summary": reason, "ended_at": store.stamp(now)}, home_dir,
        )
        return {"ok": False, "reason": reason, "run_id": run_id, "state": "failed"}
    set_lock_pid(routine_id, run_id, process.pid, home_dir)
    return {"ok": True, "reason": "started", "run_id": run_id, "state": "starting"}


# ------------------------------------------------------------------ stopping


def _is_our_process(pid, run_id):
    """Return True when ``pid`` is still the process that carries out ``run_id``.

    A process id is reused after its owner ends, so the command line is checked
    before anything is ended by force.
    """
    if sys.platform.startswith("win"):
        return process_alive(pid)
    listing = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True)
    return run_id in (listing.stdout or "")


def _end_by_force(pid):
    """End a runner and what it started. Its harness exits when the runner's pipe closes."""
    if sys.platform.startswith("win"):
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass


def request_stop(run_id, home_dir=None):
    """Ask a run to stop and return at once. Return False when it is not going."""
    run = store.find_run(run_id, home_dir)
    if run is None or run.get("state") not in store.LIVE_STATES:
        return False
    folder = store.run_dir(run["routine_id"], run_id, home_dir)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "stop"), "w", encoding="utf-8") as handle:
        handle.write(store.stamp())
    return True


def stop_run(run_id, force=False, wait_s=STOP_WAIT_S, home_dir=None):
    """Stop a run and return its final state, using force when it does not answer."""
    if not request_stop(run_id, home_dir):
        run = store.find_run(run_id, home_dir)
        return (run or {}).get("state") or ""

    deadline = time.monotonic() + (0 if force else wait_s)
    while time.monotonic() < deadline:
        run = store.find_run(run_id, home_dir)
        if run["state"] not in store.LIVE_STATES:
            return run["state"]
        time.sleep(0.2)

    run = store.find_run(run_id, home_dir)
    if run["state"] not in store.LIVE_STATES:
        return run["state"]
    holder = lock_holder(run["routine_id"], home_dir) or {}
    pid = holder.get("pid")
    if holder.get("run_id") == run_id and pid and _is_our_process(pid, run_id):
        _end_by_force(pid)
    if holder.get("run_id") == run_id:
        release_lock(run["routine_id"], home_dir)
    store.append_run_event(
        {"run_id": run_id, "state": "stopped", "summary": "Stopped by force.", "ended_at": store.stamp()}, home_dir,
    )
    return "stopped"


def live_runs(home_dir=None):
    """Return the runs that are going right now."""
    return [run for run in store.load_runs(home_dir=home_dir) if run.get("state") in store.LIVE_STATES]


def pause_all(home_dir=None):
    """Stop every run and keep new ones from starting on their own. Return how many were stopped."""
    store.update_scheduler(lambda state: state.update({"paused": True}), home_dir)
    stopped = 0
    for run in live_runs(home_dir):
        if request_stop(run["run_id"], home_dir):
            stopped += 1
    return stopped


def resume_all(now=None, home_dir=None):
    """Let routines start again. Times that passed while paused are not made up."""
    now = now or datetime.now()
    keys = []
    for routine in store.list_routines(home_dir):
        for trigger in routine["triggers"]:
            keys.append(store.trigger_key(routine["id"], trigger["id"]))
    store.set_baselines(keys, now, home_dir)
    store.update_scheduler(lambda state: state.update({"paused": False}), home_dir)
    store.refresh_next(now, home_dir)


def mark_interrupted(home_dir=None):
    """Close the ledger entry of every run whose process is gone, and return those runs."""
    found = []
    for run in live_runs(home_dir):
        holder = lock_holder(run["routine_id"], home_dir)
        if holder is not None and holder.get("run_id") == run["run_id"]:
            continue
        # A run writes its result before it frees its lock, so look once more.
        if store.find_run(run["run_id"], home_dir)["state"] not in store.LIVE_STATES:
            continue
        change = {
            "run_id": run["run_id"],
            "state": "interrupted",
            "summary": "The run ended without finishing. The computer may have slept or restarted.",
            "ended_at": store.stamp(),
        }
        store.append_run_event(change, home_dir)
        found.append(dict(run, **change))
    if found:
        add_attention(len(found), home_dir)
    return found


def add_attention(count=1, home_dir=None):
    """Count problems the person has not seen yet. The top bar shows a mark while it is not zero."""
    def _change(state):
        state["attention"] = int(state.get("attention") or 0) + count

    store.update_scheduler(_change, home_dir)


def clear_attention(home_dir=None):
    """Mark every problem as seen."""
    store.update_scheduler(lambda state: state.update({"attention": 0}), home_dir)
