"""``hotfix routines``: the same actions for a person, a script, an agent, and the scheduler.

An agent's shell carries ``HOTFIX_CLIENT_ID`` (the window it belongs to) or
``HOTFIX_RUN_ID`` (the run it is part of). From there, anything that would persist is
turned into a card the person clicks. A terminal and a script act directly.
"""

import argparse
from datetime import datetime, timedelta
import json
import os
import re
import sys
import time

from hotfix_harness.routines import invoke, schedule, store


SHOWN = "Shown to the person. Stop and wait for their answer."
AGENT_CWD_PROBLEM = (
    "Name the folder this routine works in (cwd). Use the folder the person named, "
    "or this project's folder."
)
NO_WINDOW = (
    "This needs the person's approval, and no Hotfix Coder window is open to show it. "
    "Ask them to make this change in Hotfix Coder or with `hotfix routines` in a terminal."
)


def caller(environ=None):
    """Return ``(source, reference, parent run)`` for whoever typed this command."""
    environ = os.environ if environ is None else environ
    if environ.get("HOTFIX_RUN_ID"):
        return "agent", environ["HOTFIX_RUN_ID"], environ["HOTFIX_RUN_ID"]
    if environ.get("HOTFIX_CLIENT_ID"):
        return "agent", environ["HOTFIX_CLIENT_ID"], ""
    return "cli", "", ""


def read_when(text, now):
    """Return an ISO time for ``--at``: ``+5m``, ``+2h``, or ``2026-12-28T16:05``."""
    match = re.fullmatch(r"\+(\d+)([mh])", str(text).strip())
    if match:
        amount = int(match.group(1))
        moment = now + (timedelta(minutes=amount) if match.group(2) == "m" else timedelta(hours=amount))
        return moment.replace(microsecond=0).isoformat()
    moment = store.read_time(text)
    if moment is None:
        raise ValueError("--at must look like +5m, +2h, or 2026-12-28T16:05.")
    return moment.isoformat()


def draft_from_args(args, now, base=None, require_cwd=False):
    """Return a draft routine from ``--file`` and flags, laid over ``base`` for an edit.

    A person who leaves ``cwd`` empty gets the current folder. An agent create
    with ``require_cwd`` must name the folder, so a silent default cannot put
    the card's Folder line on the wrong place.
    """
    draft = dict(base or {})
    if args.file:
        try:
            text = sys.stdin.read() if args.file == "-" else open(args.file, "r", encoding="utf-8").read()
            given = json.loads(text)
        except (OSError, ValueError) as exc:
            raise ValueError("Could not read %s: %s" % (args.file, exc))
        if not isinstance(given, dict):
            raise ValueError("The draft must be one JSON object.")
        if base and isinstance(given.get("advanced"), dict):
            given["advanced"] = dict(base.get("advanced") or {}, **given["advanced"])
        draft.update(given)
    for key in ("name", "summary", "prompt", "cwd", "model", "notify"):
        value = getattr(args, key)
        if value is not None:
            draft[key] = value
    triggers = []
    if args.cron:
        triggers.append({"kind": "schedule", "cron": args.cron})
    if args.every:
        triggers.append({"kind": "schedule", "every_minutes": args.every})
    if args.at:
        triggers.append({"kind": "schedule", "at": read_when(args.at, now)})
    if args.after:
        triggers.append({"kind": "routine", "after": args.after, "on": args.on})
    if triggers:
        draft["triggers"] = triggers
    if base:
        # The id names the history of runs and versions, so an edit never changes it.
        draft["id"] = base["id"]
    if not draft.get("cwd"):
        if require_cwd:
            raise ValueError(AGENT_CWD_PROBLEM)
        draft["cwd"] = os.getcwd()
    draft["cwd"] = os.path.abspath(os.path.expanduser(draft["cwd"]))
    return draft


def _need(text):
    """Return the named routine or raise ``ValueError``."""
    routine = store.find_routine(text)
    if routine is None:
        raise ValueError("There is no routine named %s. See `hotfix routines list`." % text)
    return routine


def _propose(kind, routine, extra=None):
    """Hand a change to the person's window as a card. Return an exit code."""
    client_id = os.environ.get("HOTFIX_CLIENT_ID") or ""
    if not client_id or client_id == "headless" or os.environ.get("HOTFIX_RUN_ID"):
        raise ValueError(NO_WINDOW)
    proposal = {"kind": kind, "client_id": client_id, "routine": routine}
    proposal.update(extra or {})
    store.save_proposal(proposal)
    print(SHOWN)
    return 0


# ------------------------------------------------------------------ words


def _next_words(routine, now):
    """Return when a routine runs next, in a few words."""
    if not routine["enabled"]:
        return "paused"
    baselines = store.load_scheduler().get("baselines") or {}
    moments = [moment for _routine, _trigger, moment in schedule.upcoming([routine], baselines, now)]
    return schedule.when_text(min(moments), now) if moments else "-"


def run_line(run, now):
    """Return one ledger line of text for a run."""
    started = store.read_time(run.get("started_at") or "") or now
    parts = [run["run_id"], schedule.when_text(started, now), run.get("state") or ""]
    if run.get("seconds") is not None:
        parts.append("%ds" % round(run["seconds"]))
    if run.get("dollars") is not None:
        parts.append("$%.4f" % run["dollars"])
    if run.get("summary"):
        parts.append(" ".join(run["summary"].split())[:160])
    return "  ".join(parts)


def _show_routine(routine, now):
    """Print one routine in full."""
    model = routine["model"]
    print("%s (%s)" % (routine["name"], routine["id"]))
    print("State:    %s, version %s" % ("enabled" if routine["enabled"] else "paused", routine.get("version")))
    print("When:     %s" % schedule.describe_all(routine))
    print("Next:     %s" % _next_words(routine, now))
    print("Folder:   %s" % routine["cwd"])
    print("Model:    %s" % ("%s/%s" % (model["provider"], model["model"]) if model else "the default at run time"))
    print("Notify:   %s" % routine["notify"])
    changed = {k: v for k, v in routine["advanced"].items() if v != store.DEFAULT_ADVANCED.get(k)}
    if changed:
        print("Advanced: %s" % json.dumps(changed, sort_keys=True))
    print("\nPrompt:\n%s" % routine["prompt"])


def _show_run(run, now):
    """Print one run in full, with its whole final message."""
    print(run_line(dict(run, summary=""), now))
    if run.get("input"):
        print("\nInput:\n%s" % run["input"])
    folder = store.run_dir(run["routine_id"], run["run_id"])
    saved = store.read_json(os.path.join(folder, "run.json"), {}) or {}
    print("\nResult:\n%s" % (saved.get("reply") or run.get("summary") or "None yet."))
    if run.get("changed_files"):
        print("\nFiles:\n%s" % "\n".join(run["changed_files"]))
    print("\nFolder: %s" % folder)


# ------------------------------------------------------------------ commands


def _cmd_list(args, now):
    routines = store.list_routines()
    if args.json:
        print(json.dumps(routines, indent=2, sort_keys=True))
        return 0
    if not routines:
        print("No routines yet.")
        return 0
    if store.load_scheduler().get("paused"):
        print("Everything is paused. Start again with `hotfix routines resume`.\n")
    for routine in routines:
        print("%s  %s  %s  next: %s" % (
            routine["id"], routine["name"], schedule.describe_all(routine), _next_words(routine, now),
        ))
        if routine["summary"]:
            print("    %s" % routine["summary"])
    return 0


def _cmd_show(args, now):
    run = None
    routine = store.find_routine(args.name)
    if routine is None:
        run = store.find_run(args.name)
        if run is None:
            _need(args.name)
    if args.json:
        print(json.dumps(routine or run, indent=2, sort_keys=True))
    elif routine:
        _show_routine(routine, now)
    else:
        _show_run(run, now)
    return 0


def _cmd_log(args, now):
    routine_id = _need(args.name)["id"] if args.name else None
    runs = store.load_runs(routine_id, limit=args.limit)
    if args.json:
        print(json.dumps(runs, indent=2, sort_keys=True))
        return 0
    if not runs:
        print("No runs yet.")
    for run in runs:
        print(run_line(run, now))
    return 0


def wait_for_run(run_id, poll_s=0.5):
    """Wait for a run to end and return its last ledger record."""
    while True:
        run = store.find_run(run_id)
        if run["state"] not in store.LIVE_STATES:
            return run
        invoke.mark_interrupted()
        time.sleep(poll_s)


def _cmd_run(args, now):
    routine = _need(args.name)
    source, reference, parent = caller()
    result = invoke.invoke(routine["id"], source, reference, args.input or "", parent)
    if result["reason"] == "needs_approval":
        return _propose("run", routine, {"input": args.input or ""})
    if not result["ok"]:
        raise ValueError(result["reason"])
    if not args.wait:
        print("Started %s" % result["run_id"])
        return 0
    run = wait_for_run(result["run_id"])
    print("%s: %s" % (run["run_id"], run["state"]))
    print(run.get("summary") or "")
    return 0 if run["state"] == "succeeded" else 1


def _cmd_stop(args, now):
    run_id = args.name
    routine = store.find_routine(args.name)
    if routine is not None:
        live = [run for run in invoke.live_runs() if run["routine_id"] == routine["id"]]
        if not live:
            raise ValueError("%s is not running." % routine["name"])
        run_id = live[0]["run_id"]
    if store.find_run(run_id) is None:
        raise ValueError("There is no run named %s." % args.name)
    print("%s: %s" % (run_id, invoke.stop_run(run_id, force=args.force)))
    return 0


def _checked(draft):
    """Return a normalized draft, raising ``ValueError`` with every problem it has."""
    routine = store.normalize_routine(draft)
    problems = store.check_routine(routine)
    if problems:
        raise ValueError(" ".join(problems))
    return routine


def _refuse_agent():
    """Send an agent to ``propose`` when it tries to save a routine itself."""
    if caller()[0] == "agent":
        raise ValueError("Saving a routine needs the person's approval. Use `hotfix routines propose --file draft.json`.")


def _cmd_add(args, now):
    _refuse_agent()
    draft = draft_from_args(args, now)
    draft["id"] = store.free_id(draft.get("name"))
    routine = store.save_routine(draft, "cli", now)
    print("Saved %s. %s. Next: %s" % (routine["id"], schedule.describe_all(routine), _next_words(routine, now)))
    return 0


def _cmd_edit(args, now):
    _refuse_agent()
    routine = store.save_routine(draft_from_args(args, now, _need(args.name_or_id)), "cli", now)
    print("Saved %s, version %d. Next: %s" % (routine["id"], routine["version"], _next_words(routine, now)))
    return 0


def _cmd_propose(args, now):
    base = _need(args.edit) if args.edit else None
    # An agent create must name the folder. An edit keeps the saved folder when
    # the file leaves cwd out.
    require_cwd = caller()[0] == "agent" and base is None
    draft = draft_from_args(args, now, base, require_cwd=require_cwd)
    if base is None:
        draft["id"] = store.free_id(draft.get("name"))
    routine = _checked(draft)
    if caller()[0] == "agent":
        return _propose("edit" if base else "create", routine)
    if not sys.stdin.isatty():
        raise ValueError(NO_WINDOW)
    _show_routine(dict(routine, version=0), now)
    if input("\nApprove? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Not saved.")
        return 1
    print("Saved %s." % store.save_routine(routine, "person", now)["id"])
    return 0


def _cmd_remove(args, now):
    routine = _need(args.name)
    if caller()[0] == "agent":
        return _propose("remove", routine)
    store.remove_routine(routine["id"], now)
    print("Removed %s. Its runs are still in the log." % routine["id"])
    return 0


def _cmd_pause(args, now):
    if args.name:
        store.set_enabled(_need(args.name)["id"], False, caller()[0], now)
        print("Paused %s." % args.name)
        return 0
    print("Everything is paused. Runs asked to stop: %d." % invoke.pause_all())
    return 0


def _cmd_resume(args, now):
    if args.name:
        routine = store.set_enabled(_need(args.name)["id"], True, caller()[0], now)
        print("Resumed %s. Next: %s" % (args.name, _next_words(routine, now)))
        return 0
    invoke.resume_all(now)
    print("Routines can run again.")
    return 0


def _cmd_scheduler(args, now):
    from hotfix_harness.routines import waker

    if args.action == "on":
        if caller()[0] == "agent":
            raise ValueError("Only the person can turn the scheduler on, in Hotfix Coder or a terminal.")
        waker.turn_on()
    elif args.action == "off":
        waker.turn_off()
    age = waker.last_check()
    state = store.load_scheduler()
    print("Scheduler: %s" % ("on" if waker.is_on() else "off. Routines run only while Hotfix is open."))
    print("Checked:   %s" % ("%ds ago" % age if age is not None else "never"))
    print("Next:      %s" % (state.get("earliest_next") or "nothing scheduled"))
    if state.get("paused"):
        print("Everything is paused.")
    return 0


def _cmd_exec(args, now):
    from hotfix_coder.routines import launcher, runner

    # A run's agent has no window, so a proposal from it is refused with a reason.
    launcher.prepare_agent_shell("headless")
    record = runner.run(args.run_id)
    return 0 if record["state"] == "succeeded" else 1


def _add_draft_flags(parser):
    """Add the flags that describe a routine."""
    parser.add_argument("--file", help="A JSON draft, or - for standard input.")
    parser.add_argument("--name")
    parser.add_argument("--summary", help="One sentence that says what it does.")
    parser.add_argument("--prompt")
    parser.add_argument("--cwd", help="The folder it works in. Default: this one.")
    parser.add_argument("--model", help="provider/model. Default: whatever is in use at run time.")
    parser.add_argument("--notify", choices=store.NOTIFY_VALUES)
    parser.add_argument("--cron", help='For example "0 8 * * 1-5".')
    parser.add_argument("--every", type=int, metavar="MINUTES")
    parser.add_argument("--at", help="Once: +5m, +2h, or 2026-12-28T16:05.")
    parser.add_argument("--after", help="Run when this routine finishes.")
    parser.add_argument("--on", default="always", help="With --after: always, succeeded, failed, or an outcome.")


def build_parser():
    """Return the parser for ``hotfix routines``."""
    parser = argparse.ArgumentParser(prog="hotfix routines", description="Saved agent work that runs on demand or on a schedule.")
    commands = parser.add_subparsers(dest="command", metavar="command")

    def _add(name, handler, text, aliases=()):
        sub = commands.add_parser(name, help=text, description=text, aliases=list(aliases))
        sub.set_defaults(handler=handler)
        return sub

    _add("list", _cmd_list, "Every routine.").add_argument("--json", action="store_true")
    show = _add("show", _cmd_show, "One routine, or one run with its full result.")
    show.add_argument("name")
    show.add_argument("--json", action="store_true")
    log = _add("log", _cmd_log, "Past runs, newest first.", aliases=("logs",))
    log.add_argument("name", nargs="?")
    log.add_argument("--limit", type=int, default=20)
    log.add_argument("--json", action="store_true")
    run = _add("run", _cmd_run, "Run a routine now.")
    run.add_argument("name")
    run.add_argument("--input", help="Extra instructions for this run only.")
    run.add_argument("--wait", action="store_true", help="Wait for the result and print it.")
    stop = _add("stop", _cmd_stop, "Stop a run.")
    stop.add_argument("name", help="A run, or a routine that is running.")
    stop.add_argument("--force", action="store_true", help="Do not wait for it to wind down.")
    _add_draft_flags(_add("add", _cmd_add, "Save a new routine."))
    edit = _add("edit", _cmd_edit, "Change a routine. Every version is kept.")
    edit.add_argument("name_or_id")
    _add_draft_flags(edit)
    propose = _add("propose", _cmd_propose, "Show a new or changed routine to the person for approval.")
    propose.add_argument("--edit", metavar="ID", help="The routine this draft changes.")
    _add_draft_flags(propose)
    _add("remove", _cmd_remove, "Delete a routine.").add_argument("name")
    _add("pause", _cmd_pause, "Pause one routine, or everything.").add_argument("name", nargs="?")
    _add("resume", _cmd_resume, "Resume one routine, or everything.").add_argument("name", nargs="?")
    _add("scheduler", _cmd_scheduler, "Run routines while Hotfix is closed.").add_argument(
        "action", choices=("on", "off", "status"), nargs="?", default="status")
    _add("exec", _cmd_exec, "Internal: carry out one run.").add_argument("run_id")
    return parser


def main(argv):
    """Run one ``hotfix routines`` command and return its exit code."""
    if argv and argv[0] == "tick":
        from hotfix_harness.routines import tick

        return tick.main(argv[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        return args.handler(args, datetime.now())
    except (OSError, ValueError) as exc:
        sys.stderr.write("hotfix routines: %s\n" % exc)
        return 1
