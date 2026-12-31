"""Files behind routines: definitions, versions, the run ledger, proposals, and scheduler state.

Everything is JSON under ``<HOTFIX_HOME>/routines``::

    scheduler.json                 paused, earliest next time, baselines, unseen problems
    runs.jsonl                     the ledger: one line per state change, newest last
    defs/<id>/routine.json         the current version of a routine
    defs/<id>/versions/0001.json   every saved version, whole
    proposals/<id>.json            drafts waiting for a person's click
    runs/<id>/<run id>/            one run: its record, log, transcript, and session
    locks/<id>.lock                which run of a routine is going right now

A routine, a trigger, and a run are plain dicts. Functions that need the time take
it as ``now``, a naive local ``datetime``, because "9 AM" means the wall clock.
"""

from contextlib import contextmanager
from datetime import datetime
import json
import os
import re
import shutil
import tempfile
import time


# Values a person can choose. The interface shows these same words.
NOTIFY_VALUES = ("problems", "always", "never")
AGENT_START_VALUES = ("allowed", "ask")
MISSED_VALUES = ("run_once", "skip")
THINKING_VALUES = ("", "none", "low", "medium", "high", "xhigh", "max")

DEFAULT_ADVANCED = {
    "agent_start": "allowed",
    "time_limit_minutes": 0,
    "spend_limit_dollars": 0,
    "missed_run": "run_once",
    "thinking": "",
    "transcripts": 50,
}

LIVE_STATES = ("starting", "waiting", "running")
PROBLEM_STATES = ("failed", "needs_you", "interrupted")

# How much of the ledger a listing reads. A line is a few hundred bytes, so this
# covers thousands of recent runs without loading years of history.
LEDGER_TAIL_BYTES = 4 * 1024 * 1024


# ------------------------------------------------------------------ paths and files


def routines_home(home_dir=None):
    """Return ``<HOTFIX_HOME>/routines``."""
    if home_dir is None:
        from hotfix_harness.config import hotfix_home

        home_dir = hotfix_home()
    return os.path.join(home_dir, "routines")


def _path(home_dir, *parts):
    """Return a path inside the routines folder."""
    return os.path.join(routines_home(home_dir), *parts)


def read_json(path, default=None):
    """Return the JSON in ``path``, or ``default`` when it is missing or unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    """Write ``value`` so a reader sees the old file or the new one, never half of either."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    handle_no, temp_path = tempfile.mkstemp(prefix=".tmp-", dir=folder)
    try:
        with os.fdopen(handle_no, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temp_path, path)
    except BaseException:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


def stamp(now=None):
    """Return a local ISO time with its UTC offset, to the second."""
    moment = (now or datetime.now()).astimezone()
    return moment.isoformat(timespec="seconds")


def read_time(text):
    """Return the naive local ``datetime`` for an ISO time, or ``None``."""
    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def slug(name):
    """Return a file-safe id for a routine name: ``"CI briefing"`` becomes ``"ci-briefing"``."""
    text = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    return text[:48].strip("-") or "routine"


# ------------------------------------------------------------------ scheduler state


def load_scheduler(home_dir=None):
    """Return the scheduler state, empty when nothing has been saved yet."""
    return read_json(_path(home_dir, "scheduler.json"), {}) or {}


@contextmanager
def _scheduler_lock(home_dir):
    """Hold the scheduler file for one read-change-write.

    The tick, a run that just ended, the command line, and the interface can all
    change this file. A lock older than ten seconds belongs to a process that died.
    """
    path = _path(home_dir, "scheduler.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    deadline = time.monotonic() + 3.0
    while True:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            try:
                stale = time.time() - os.path.getmtime(path) > 10.0
            except OSError:
                continue
            if stale or time.monotonic() > deadline:
                try:
                    os.remove(path)
                except OSError:
                    pass
                continue
            time.sleep(0.02)
    try:
        yield
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def update_scheduler(change, home_dir=None):
    """Apply ``change(state)`` to the scheduler state under its lock and return the result."""
    with _scheduler_lock(home_dir):
        state = load_scheduler(home_dir)
        change(state)
        write_json(_path(home_dir, "scheduler.json"), state)
    return state


def refresh_next(now, home_dir=None):
    """Recompute the earliest next time across every trigger, which the tick reads first.

    Pending chain starts count too, so a delayed follower wakes the tick even when
    no schedule is due.
    """
    from hotfix_harness.routines import schedule

    routines = list_routines(home_dir)

    def _change(state):
        upcoming = []
        for _routine, _trigger, moment in schedule.upcoming(routines, state.get("baselines") or {}, now):
            upcoming.append(moment)
        for entry in state.get("pending") or []:
            moment = read_time(entry.get("due") or "")
            if moment is not None:
                upcoming.append(moment)
        state["earliest_next"] = min(upcoming).isoformat() if upcoming else ""

    return update_scheduler(_change, home_dir)


def queue_pending_start(entry, home_dir=None):
    """Append one delayed chain start to the scheduler state and return the state.

    ``entry`` names the routine, the trigger, the due time, the input text, and
    the parent run. The tick starts it when the due time arrives.
    """
    def _change(state):
        pending = list(state.get("pending") or [])
        pending.append(dict(entry))
        state["pending"] = pending

    return update_scheduler(_change, home_dir)


def set_baselines(keys, now, home_dir=None):
    """Mark triggers as handled up to ``now``, so earlier times are never treated as missed."""
    def _change(state):
        baselines = state.setdefault("baselines", {})
        for key in keys:
            baselines[key] = now.isoformat()

    return update_scheduler(_change, home_dir)


def trigger_key(routine_id, trigger_id):
    """Return the key a trigger's baseline is stored under."""
    return "%s/%s" % (routine_id, trigger_id)


# ------------------------------------------------------------------ routines


def normalize_routine(raw):
    """Return a complete routine built from a draft, with defaults for everything left out.

    A trigger without an id gets the next free one. Unknown keys are kept, so a file
    written by a newer Hotfix survives an edit by this one.
    """
    routine = dict(raw or {})
    routine["name"] = str(routine.get("name") or "").strip()
    routine["id"] = str(routine.get("id") or slug(routine["name"]))
    routine["prompt"] = str(routine.get("prompt") or "").strip()
    routine["summary"] = str(routine.get("summary") or "").strip()
    routine["cwd"] = str(routine.get("cwd") or "").strip()
    routine["notify"] = str(routine.get("notify") or "problems").lower()
    routine["enabled"] = routine.get("enabled") is not False

    model = routine.get("model")
    if not isinstance(model, dict):
        # "openrouter/qwen/qwen4" names the provider first, as the model picker does.
        provider, _slash, model_id = str(model or "").partition("/")
        model = {"provider": provider, "model": model_id} if model_id else {}
    routine["model"] = model

    triggers = []
    taken = {str(item.get("id")) for item in routine.get("triggers") or [] if isinstance(item, dict)}
    for item in routine.get("triggers") or []:
        if not isinstance(item, dict):
            triggers.append(item)
            continue
        trigger = dict(item)
        trigger["kind"] = str(trigger.get("kind") or "schedule")
        trigger["enabled"] = trigger.get("enabled") is not False
        if not trigger.get("id"):
            number = 1
            while "t%d" % number in taken:
                number += 1
            trigger["id"] = "t%d" % number
            taken.add(trigger["id"])
        triggers.append(trigger)
    routine["triggers"] = triggers

    advanced = dict(DEFAULT_ADVANCED)
    advanced.update(routine.get("advanced") or {})
    routine["advanced"] = advanced
    return routine


def _number(value):
    """Return ``value`` as a float, or ``None`` when it is not a number."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def check_routine(routine):
    """Return plain-words problems with a normalized routine, or an empty list when it is sound."""
    from hotfix_harness.routines import schedule

    problems = []
    if not routine["name"]:
        problems.append("The routine needs a name.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", routine["id"]):
        problems.append("The id may only use lowercase letters, digits, and hyphens.")
    if not routine["prompt"]:
        problems.append("The routine needs a prompt.")
    if not routine["cwd"]:
        problems.append("The routine needs a folder (cwd).")
    elif not os.path.isdir(os.path.expanduser(routine["cwd"])):
        problems.append("The folder %s does not exist." % routine["cwd"])
    if routine["notify"] not in NOTIFY_VALUES:
        problems.append("Notify is one of: %s." % ", ".join(NOTIFY_VALUES))
    for trigger in routine["triggers"]:
        problem = schedule.check_trigger(trigger)
        if problem:
            problems.append(problem)

    advanced = routine["advanced"]
    if advanced["agent_start"] not in AGENT_START_VALUES:
        problems.append("Agent start is one of: %s." % ", ".join(AGENT_START_VALUES))
    if advanced["missed_run"] not in MISSED_VALUES:
        problems.append("Missed run is one of: %s." % ", ".join(MISSED_VALUES))
    if advanced["thinking"] not in THINKING_VALUES:
        problems.append("Thinking is one of: %s." % ", ".join(value for value in THINKING_VALUES if value))
    for key, label in (
        ("time_limit_minutes", "Time limit"),
        ("spend_limit_dollars", "Spend limit"),
        ("transcripts", "Transcripts"),
    ):
        number = _number(advanced[key])
        if number is None or number < 0:
            problems.append("%s must be a number." % label)
    return problems


def list_routines(home_dir=None):
    """Return every saved routine, sorted by name."""
    folder = _path(home_dir, "defs")
    if not os.path.isdir(folder):
        return []
    found = []
    for routine_id in os.listdir(folder):
        routine = load_routine(routine_id, home_dir)
        if routine is not None:
            found.append(routine)
    return sorted(found, key=lambda routine: routine["name"].lower())


def load_routine(routine_id, home_dir=None):
    """Return one saved routine, or ``None``."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(routine_id or "")):
        return None
    raw = read_json(_path(home_dir, "defs", routine_id, "routine.json"))
    return normalize_routine(raw) if isinstance(raw, dict) else None


def find_routine(text, home_dir=None):
    """Return the routine whose id or name is ``text``, ignoring case, or ``None``."""
    direct = load_routine(str(text or "").strip().lower(), home_dir)
    if direct is not None:
        return direct
    wanted = str(text or "").strip().lower()
    for routine in list_routines(home_dir):
        if routine["name"].lower() == wanted:
            return routine
    return None


def free_id(name, home_dir=None):
    """Return an id for ``name`` that no saved routine uses."""
    base = slug(name)
    candidate = base
    number = 2
    while os.path.isdir(_path(home_dir, "defs", candidate)):
        candidate = "%s-%d" % (base, number)
        number += 1
    return candidate


def schedule_resolve(trigger, now):
    """Fill ``at`` on an ``in_minutes`` trigger. Imported late so store stays cheap."""
    from hotfix_harness.routines.schedule import resolve_in_minutes

    return resolve_in_minutes(trigger, now)


def save_routine(routine, changed_by="person", now=None, home_dir=None):
    """Save a new version of ``routine`` and return it.

    The version is written whole before it becomes current. A trigger that is new or
    changed starts counting from ``now``, so saving "daily at 9" at 10 waits for
    tomorrow and is not treated as a missed run.

    Raises ``ValueError`` with every problem when the routine is not sound.
    """
    now = now or datetime.now()
    routine = normalize_routine(routine)
    before = load_routine(routine["id"], home_dir)
    # Resolve "in 10 minutes" at save time, so a card that waited for a click
    # does not keep a clock time that was already guessed when the draft was written.
    old_triggers = {}
    if before is not None:
        for trigger in before["triggers"]:
            old_triggers[trigger["id"]] = trigger
    resolved = []
    for trigger in routine["triggers"]:
        if trigger.get("kind") == "schedule" and trigger.get("in_minutes"):
            previous = old_triggers.get(trigger.get("id"))
            stale = (
                previous is None
                or previous.get("in_minutes") != trigger.get("in_minutes")
                or not trigger.get("at")
            )
            if stale:
                trigger = schedule_resolve(trigger, now)
        resolved.append(trigger)
    routine["triggers"] = resolved
    problems = check_routine(routine)
    if problems:
        raise ValueError(" ".join(problems))
    versions = list_versions(routine["id"], home_dir)
    routine["version"] = (versions[-1]["version"] if versions else 0) + 1
    routine["saved_at"] = stamp(now)
    routine["changed_by"] = str(changed_by)

    was_enabled = False
    if before is not None:
        was_enabled = before["enabled"]
    fresh = []
    for trigger in routine["triggers"]:
        if trigger != old_triggers.get(trigger["id"]) or (routine["enabled"] and not was_enabled):
            fresh.append(trigger_key(routine["id"], trigger["id"]))

    folder = _path(home_dir, "defs", routine["id"])
    write_json(os.path.join(folder, "versions", "%04d.json" % routine["version"]), routine)
    write_json(os.path.join(folder, "routine.json"), routine)
    if fresh:
        set_baselines(fresh, now, home_dir)
    refresh_next(now, home_dir)
    return routine


def set_enabled(routine_id, enabled, changed_by="person", now=None, home_dir=None):
    """Pause or resume one routine, saved as a version like any other change."""
    routine = load_routine(routine_id, home_dir)
    if routine is None:
        raise ValueError("There is no routine named %s." % routine_id)
    if routine["enabled"] == bool(enabled):
        return routine
    routine["enabled"] = bool(enabled)
    return save_routine(routine, changed_by, now, home_dir)


def remove_routine(routine_id, now=None, home_dir=None):
    """Delete a routine and its versions. Its runs stay in the ledger."""
    if load_routine(routine_id, home_dir) is None:
        return False
    shutil.rmtree(_path(home_dir, "defs", routine_id))
    refresh_next(now or datetime.now(), home_dir)
    return True


def list_versions(routine_id, home_dir=None):
    """Return every saved version of a routine, oldest first."""
    folder = _path(home_dir, "defs", str(routine_id), "versions")
    if not os.path.isdir(folder):
        return []
    found = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json") or name.startswith("."):
            continue
        version = read_json(os.path.join(folder, name))
        if isinstance(version, dict):
            found.append(version)
    return found


# ------------------------------------------------------------------ runs


def run_dir(routine_id, run_id, home_dir=None):
    """Return the folder of one run."""
    return _path(home_dir, "runs", routine_id, run_id)


def append_run_event(record, home_dir=None):
    """Append one state change of a run to the ledger.

    A record repeats the run's id and carries only what changed. ``load_runs`` folds
    the lines of one run back together.
    """
    path = _path(home_dir, "runs.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = json.dumps(record, sort_keys=True) + "\n"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)


def load_runs(routine_id=None, limit=200, home_dir=None):
    """Return recent runs, newest first, optionally for one routine."""
    path = _path(home_dir, "runs.jsonl")
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            start = max(0, size - LEDGER_TAIL_BYTES)
            handle.seek(start)
            raw = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    lines = raw.splitlines()
    if start:
        # The first line of a tail is usually half a record.
        lines = lines[1:]

    runs = {}
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or not record.get("run_id"):
            continue
        runs.setdefault(record["run_id"], {}).update(record)

    found = []
    for run in reversed(list(runs.values())):
        if routine_id and run.get("routine_id") != routine_id:
            continue
        found.append(run)
        if len(found) >= limit:
            break
    return found


def find_run(run_id, home_dir=None):
    """Return one run from the ledger, or ``None``."""
    for run in load_runs(limit=100000, home_dir=home_dir):
        if run["run_id"] == run_id:
            return run
    return None


def trim_transcripts(routine_id, keep, home_dir=None):
    """Delete the folders of a routine's older runs. Their ledger lines stay."""
    folder = _path(home_dir, "runs", routine_id)
    if not os.path.isdir(folder) or keep <= 0:
        return
    names = []
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if os.path.isdir(path):
            names.append((os.path.getmtime(path), path))
    names.sort(reverse=True)
    for _modified, path in names[int(keep):]:
        shutil.rmtree(path, ignore_errors=True)


# ------------------------------------------------------------------ proposals


def save_proposal(proposal, home_dir=None):
    """Write a proposal for the interface to show and return it with its id."""
    proposal = dict(proposal)
    proposal["id"] = proposal.get("id") or "p%d-%d" % (time.time_ns() // 1000000, os.getpid())
    write_json(_path(home_dir, "proposals", "%s.json" % proposal["id"]), proposal)
    return proposal


def take_proposals(client_id, home_dir=None):
    """Remove and return the proposals waiting for one Hotfix window, oldest first."""
    folder = _path(home_dir, "proposals")
    if not os.path.isdir(folder):
        return []
    found = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json") or name.startswith("."):
            continue
        path = os.path.join(folder, name)
        proposal = read_json(path)
        if isinstance(proposal, dict) and proposal.get("client_id") == client_id:
            os.remove(path)
            found.append(proposal)
    return found
