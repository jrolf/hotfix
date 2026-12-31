"""What the routines card and dashboard say: store data in, rows and strings out.

Every decision about words, order, and which facts are shown is here, in functions that
take the data and the time and touch no widget and no file. ``routines_screen.py`` and
``routines_ui.py`` only draw the result.

A row is a dict: ``{"key", "cells", "state"}``, or ``{"heading"}`` for a section title.
``key`` names what Enter opens: ``routine:<id>``, ``run:<id>``, ``trigger:<id>``,
``setting:<name>``, ``version:<n>``, or ``""`` for a line that only informs.
"""

import difflib
import json
import os
from datetime import timedelta

from rich.cells import cell_len, set_cell_size

from hotfix_coder.neo_v7.i18n import mark, t
from hotfix_harness.routines import schedule, store


PAGES = ("overview", "routines", "runs", "schedule")
PAGE_NAMES = {
    "overview": mark("Overview"), "routines": mark("Routines"),
    "runs": mark("Runs"), "schedule": mark("Schedule"),
}
# No tab may share a name with a page, because one function opens both.
TABS = ("prompt", "triggers", "settings", "history", "versions")
TAB_NAMES = {
    "prompt": mark("Prompt"), "triggers": mark("Triggers"), "settings": mark("Settings"),
    "history": mark("Runs"), "versions": mark("Versions"),
}
STATE_WORDS = {
    "starting": mark("starting"), "waiting": mark("waiting"), "running": mark("running"),
    "succeeded": mark("succeeded"), "failed": mark("failed"), "stopped": mark("stopped"),
    "skipped": mark("skipped"), "interrupted": mark("interrupted"), "needs_you": mark("needs you"),
}
SOURCE_WORDS = {
    "schedule": mark("schedule"), "person": mark("you"), "cli": mark("terminal"),
    "agent": mark("Hotfix"), "routine": mark("routine"),
}
FILTERS = ("all", "problems", "succeeded")
FILTER_WORDS = {"all": mark("All runs"), "problems": mark("Problems"), "succeeded": mark("Succeeded")}

# What a slash word opens. Singular and plural are the same, so a forgotten S never errors.
SLASH_PAGES = {
    "/routine": "overview", "/routines": "overview",
    "/schedule": "schedule", "/schedules": "schedule",
    "/run": "runs", "/runs": "runs",
}

VALUE_WORDS = {
    "problems": mark("Problems"), "always": mark("Always"), "never": mark("Never"),
    "allowed": mark("Allowed"), "ask": mark("Ask"), "run_once": mark("Run once"), "skip": mark("Skip"),
}

# (key, label, kind, choices). ``text`` and ``number`` open a field; ``choice`` steps on Enter.
SETTINGS = (
    ("name", mark("Name"), "text", ()),
    ("cwd", mark("Folder"), "text", ()),
    ("model", mark("Model"), "text", ()),
    ("notify", mark("Notify"), "choice", store.NOTIFY_VALUES),
)
ADVANCED = (
    ("agent_start", mark("Agent start"), "choice", store.AGENT_START_VALUES),
    ("time_limit_minutes", mark("Time limit"), "number", ()),
    ("spend_limit_dollars", mark("Spend limit"), "number", ()),
    ("missed_run", mark("Missed run"), "choice", store.MISSED_VALUES),
    ("thinking", mark("Thinking"), "choice", store.THINKING_VALUES),
    ("transcripts", mark("Transcripts"), "number", ()),
)
LATER = (mark("Write folders"), mark("Read only"), mark("Harness"))
SETTING_HELP = {
    "name": mark("What this routine is called."),
    "cwd": mark("The folder the routine works in."),
    "model": mark("As provider/model. Empty means the model in use when a run starts."),
    "notify": mark("When to post a desktop notification."),
    "agent_start": mark("Whether Hotfix and other routines may start this one without a click."),
    "time_limit_minutes": mark("Minutes before a run is stopped. 0 means no limit."),
    "spend_limit_dollars": mark("Dollars before a run is stopped. 0 means no limit."),
    "missed_run": mark("What happens when the computer was asleep at the scheduled time."),
    "thinking": mark("How hard the model thinks. Default follows the model."),
    "transcripts": mark("How many full transcripts to keep. Older runs keep one line."),
}


# ------------------------------------------------------------------ small words


def one_line(text):
    """Return ``text`` with every run of whitespace as one space."""
    return " ".join(str(text or "").split())


def short_path(path):
    """Return a path with the home folder as ``~``."""
    home = os.path.expanduser("~")
    path = str(path or "")
    if path == home or path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def seconds_text(seconds):
    """Return ``"42s"``, ``"1m 05s"``, or ``"2h 10m"``."""
    whole = int(round(float(seconds or 0)))
    if whole < 60:
        return "%ds" % whole
    if whole < 3600:
        return "%dm %02ds" % (whole // 60, whole % 60)
    return "%dh %02dm" % (whole // 3600, whole % 3600 // 60)


def run_seconds(run, now):
    """Return how long a run took, or has been going."""
    if run.get("seconds") is not None:
        return run["seconds"]
    if run.get("state") in store.LIVE_STATES and run.get("started_ts"):
        return max(0, now.timestamp() - run["started_ts"])
    return 0


def runs_text(count):
    """Return ``"1 run"`` or ``"5 runs"``."""
    return t("1 run") if count == 1 else t("%(count)d runs", count=count)


def dollars_text(dollars):
    """Return a cost, or nothing when the price is not known."""
    return "" if dollars is None else "$%.4f" % dollars


def summary_text(run):
    """Return a run's summary as one plain line, without Markdown marks."""
    return one_line(run.get("summary")).replace("`", "").replace("**", "")


def model_name(model):
    """Return a model's short name: ``"qwen/qwen4-35b-a3b"`` reads as ``"qwen4-35b-a3b"``."""
    return str((model or {}).get("model") or "").rsplit("/", 1)[-1]


def model_text(model):
    """Return a routine's model as the person writes it, or ``""`` for the default."""
    if not model:
        return ""
    return "%s/%s" % (model.get("provider"), model.get("model"))


def does_text(routine):
    """Return one sentence that says what a routine does."""
    if routine["summary"]:
        return one_line(routine["summary"])
    text = one_line(routine["prompt"])
    return text if len(text) <= 160 else text[:157].rstrip() + "..."


# ------------------------------------------------------------------ the card


def _card_facts(routine, now):
    """Return every card line of a routine as ``[(label, value)]``, defaults left out."""
    facts = [(t("Does"), does_text(routine)), (t("When"), schedule.describe_all(routine))]
    moments = []
    for trigger in routine["triggers"]:
        if trigger["enabled"]:
            moments.extend(schedule.next_times(schedule.preview_trigger(trigger, now), now, 3))
    moments = sorted(set(moments))[:3]
    if moments:
        # Dates prove a weekly rule. A rule that fires today needs clock times.
        same_day = moments[0].date() == moments[-1].date()
        words = [schedule.clock_text(moment) if same_day else schedule.day_text(moment) for moment in moments]
        facts.append((t("Next"), ", ".join(words)))
    facts.append((t("Folder"), short_path(routine["cwd"])))
    facts.append((t("Model"), model_name(routine["model"]) or t("Default")))
    if routine["notify"] != "problems":
        facts.append((t("Notify"), t(VALUE_WORDS[routine["notify"]])))
    for key, label, _kind, _choices in ADVANCED:
        if routine["advanced"][key] != store.DEFAULT_ADVANCED[key]:
            facts.append((t(label), setting_value(routine, key)))
    return facts


def card_lines(routine, now, before=None):
    """Return the card's lines. With ``before``, only the lines an edit changes."""
    facts = _card_facts(routine, now)
    if before is None:
        return facts
    old = _card_facts(before, now)
    changed = [fact for fact in facts if fact not in old]
    if routine["name"] != before["name"]:
        changed.insert(0, (t("Name"), routine["name"]))
    if routine["prompt"] != before["prompt"] and not any(label == t("Does") for label, _value in changed):
        changed.insert(0, (t("Prompt"), t("Changed")))
    return changed


def text_diff(before, after):
    """Return two texts as the diff lines ``syntax.diff_content`` draws."""
    lines = []
    for line in difflib.ndiff(str(before or "").splitlines(), str(after or "").splitlines()):
        if not line.startswith("?"):
            lines.append(line)
    return lines


def version_diff(before, after):
    """Return every difference between two versions as diff lines."""
    lines = []
    for label, read in (
        (t("Name"), lambda routine: routine["name"]),
        (t("When"), schedule.describe_all),
        (t("Folder"), lambda routine: short_path(routine["cwd"])),
        (t("Model"), lambda routine: model_text(routine["model"]) or t("Default")),
    ):
        if read(before) != read(after):
            lines += ["- %s: %s" % (label, read(before)), "+ %s: %s" % (label, read(after))]
    settings = [("notify", "Notify")] + [(key, label) for key, label, _kind, _choices in ADVANCED]
    for key, label in settings:
        if setting_value(before, key) != setting_value(after, key):
            lines += ["- %s: %s" % (t(label), setting_value(before, key)), "+ %s: %s" % (t(label), setting_value(after, key))]
    if before["enabled"] != after["enabled"]:
        lines.append("+ %s" % (t("Resumed") if after["enabled"] else t("Paused")))
    if before["prompt"] != after["prompt"]:
        lines += ["  "] + text_diff(before["prompt"], after["prompt"])
    return lines


def since_text(runs, seen_ts):
    """Return the one line that says what ran while the person was away, or ``""``."""
    ended = [
        run for run in runs
        if (run.get("started_ts") or 0) > seen_ts and run.get("state") not in store.LIVE_STATES + ("skipped",)
    ]
    if not ended or not seen_ts:
        return ""
    good = len([run for run in ended if run["state"] == "succeeded"])
    bad = len([run for run in ended if run["state"] in store.PROBLEM_STATES])
    if bad:
        return t("Routines ran %(count)d times since your last visit: %(good)d succeeded, %(bad)d need a look.",
                 count=len(ended), good=good, bad=bad)
    return t("Routines ran %(count)d times since your last visit: %(good)d succeeded.", count=len(ended), good=good)


# ------------------------------------------------------------------ rows


def _named(data):
    """Return routine names by id."""
    return {routine["id"]: routine["name"] for routine in data["routines"]}


def _run_name(run, names):
    """Return the name a run is listed under."""
    return names.get(run["routine_id"]) or run.get("name") or run["routine_id"]


def _started(run, now):
    """Return when a run started, in a few words."""
    return schedule.when_text(store.read_time(run.get("started_at") or "") or now, now)


def _next_moment(routine, data):
    """Return a routine's next time, or ``None``."""
    baselines = data["scheduler"].get("baselines") or {}
    moments = [moment for _routine, _trigger, moment in schedule.upcoming([routine], baselines, data["now"])]
    return min(moments) if moments else None


def overview_rows(data):
    """Return the Overview: what is running, what needs the person, what is next, what just ran."""
    now = data["now"]
    names = _named(data)
    rows = []
    live = [run for run in data["runs"] if run.get("state") in store.LIVE_STATES]
    if live:
        rows.append({"heading": t("RUNNING")})
        for run in live:
            rows.append({"key": "run:" + run["run_id"], "state": run["state"], "cells": [
                _run_name(run, names), t("started %(time)s", time=_started(run, now)), seconds_text(run_seconds(run, now)),
            ]})
    needs = [run for run in data["runs"] if run.get("state") == "needs_you"][:5]
    if needs:
        rows.append({"heading": t("NEEDS YOU")})
        for run in needs:
            rows.append({"key": "run:" + run["run_id"], "state": "needs_you", "cells": [
                _run_name(run, names), summary_text(run),
            ]})

    if not data["scheduler"].get("paused"):
        baselines = data["scheduler"].get("baselines") or {}
        coming = sorted(schedule.upcoming(data["routines"], baselines, now), key=lambda item: item[2])[:5]
        if coming:
            rows.append({"heading": t("UPCOMING")})
            for routine, trigger, moment in coming:
                rows.append({"key": "routine:" + routine["id"], "state": "", "cells": [
                    schedule.when_text(moment, now), routine["name"], schedule.describe(trigger),
                ]})

    recent = [run for run in data["runs"] if run.get("state") not in store.LIVE_STATES + ("needs_you",)][:8]
    if recent:
        rows.append({"heading": t("RECENT")})
        for run in recent:
            rows.append(_recent_row(run, names, now))
    if not rows:
        rows.append({"key": "", "state": "", "cells": [t("No routines yet. Click New, or just ask in the chat, for example: Every weekday at 8, check CI and write me a summary.")]})
    return rows


def _recent_row(run, names, now):
    """Return one finished run as the Overview shows it."""
    return {"key": "run:" + run["run_id"], "state": run.get("state") or "", "cells": [
        _started(run, now), _run_name(run, names), t(STATE_WORDS.get(run.get("state"), "")),
        seconds_text(run_seconds(run, now)), summary_text(run),
    ]}


def routine_rows(data):
    """Return the Routines page: one row for each routine."""
    now = data["now"]
    week_ago = (now - timedelta(days=7)).timestamp()
    if not data["routines"]:
        return [{"key": "", "state": "", "cells": [t("No routines yet. Click New, or just ask in the chat, for example: Every weekday at 8, check CI and write me a summary.")]}]
    rows = [{"heading": "", "cells": [t("NAME"), t("WHEN"), t("LAST"), t("NEXT"), t("7 DAYS")]}]
    for routine in data["routines"]:
        mine = [run for run in data["runs"] if run["routine_id"] == routine["id"]]
        week = [run for run in mine if (run.get("started_ts") or 0) >= week_ago and run.get("state") != "skipped"]
        moment = _next_moment(routine, data)
        spent = sum(run.get("dollars") or 0 for run in week)
        usage = runs_text(len(week))
        if spent:
            usage += "  $%.2f" % spent if spent >= 0.01 else "  <$0.01"
        rows.append({"key": "routine:" + routine["id"], "state": mine[0].get("state") if mine else "", "cells": [
            routine["name"], schedule.describe_all(routine),
            t(STATE_WORDS.get(mine[0].get("state"), "")) if mine else "-",
            t("paused") if not routine["enabled"] else (schedule.when_text(moment, now) if moment else "-"),
            usage,
        ]})
    return rows


def run_rows(data, routine_id="", chosen="all"):
    """Return runs, newest first: all of them, one routine's, or only the chosen results."""
    now = data["now"]
    names = _named(data)
    rows = []
    for run in data["runs"]:
        if routine_id and run["routine_id"] != routine_id:
            continue
        if chosen == "problems" and run.get("state") not in store.PROBLEM_STATES:
            continue
        if chosen == "succeeded" and run.get("state") != "succeeded":
            continue
        cells = [_started(run, now)]
        if not routine_id:
            cells.append(_run_name(run, names))
        cells += [
            t(SOURCE_WORDS.get(run.get("source"), "")), t(STATE_WORDS.get(run.get("state"), "")),
            seconds_text(run_seconds(run, now)), dollars_text(run.get("dollars")), summary_text(run),
        ]
        rows.append({"key": "run:" + run["run_id"], "state": run.get("state") or "", "cells": cells})
    if not rows:
        return [{"key": "", "state": "", "cells": [t("No runs yet.")]}]
    head = [t("STARTED")] + ([] if routine_id else [t("ROUTINE")])
    head += [t("BY"), t("RESULT"), t("TIME"), t("COST"), t("SUMMARY")]
    return [{"heading": "", "cells": head}] + rows


def agenda_rows(data, days=7, most=60):
    """Return the Schedule page: what will run, day by day.

    A trigger that fires many times a day gets one line per day, with its count, so a
    routine that runs every 15 minutes does not bury the others.
    """
    now = data["now"]
    end = now + timedelta(days=days)
    per_day = {}
    for routine in data["routines"]:
        if not routine["enabled"]:
            continue
        for trigger in routine["triggers"]:
            if trigger["kind"] != "schedule" or not trigger["enabled"]:
                continue
            moment = schedule.next_time(trigger, now)
            while moment is not None and moment <= end:
                entry = per_day.setdefault(moment.date(), {}).setdefault(
                    (routine["id"], trigger["id"]), {"first": moment, "count": 0, "routine": routine, "trigger": trigger})
                entry["count"] += 1
                moment = schedule.next_time(trigger, moment)
    rows = []
    for day in sorted(per_day):
        rows.append({"heading": day.strftime("%A, %B ") + str(day.day)})
        for entry in sorted(per_day[day].values(), key=lambda item: item["first"]):
            words = schedule.describe(entry["trigger"])
            if entry["count"] > 1:
                words += "  " + runs_text(entry["count"])
            rows.append({"key": "routine:" + entry["routine"]["id"], "state": "", "cells": [
                schedule.clock_text(entry["first"]), entry["routine"]["name"], words,
            ]})
    if not rows:
        return [{"key": "", "state": "", "cells": [t("Nothing is scheduled in the next 7 days.")]}]
    return rows[:most]


def trigger_rows(routine, data):
    """Return a routine's triggers in words, each with its next times."""
    now = data["now"]
    if not routine["triggers"]:
        return [{"key": "", "state": "", "cells": [t("On demand. Click Edit to give it a schedule.")]}]
    names = _named(data)
    rows = [{"heading": "", "cells": [t("WHEN"), t("STATE"), t("NEXT")]}]
    for trigger in routine["triggers"]:
        shown = dict(trigger)
        if trigger["kind"] == "routine":
            shown["after"] = names.get(trigger["after"], trigger["after"])
        moments = [schedule.when_text(moment, now) for moment in schedule.next_times(schedule.preview_trigger(trigger, now), now, 3)]
        rows.append({"key": "trigger:" + trigger["id"], "state": "", "cells": [
            schedule.describe(shown), t("On") if trigger["enabled"] else t("Paused"), ", ".join(moments) or "-",
        ]})
    return rows


def setting_value(routine, key):
    """Return a setting's value as one short word."""
    if key == "model":
        return model_text(routine["model"]) or t("Default")
    if key == "cwd":
        return short_path(routine["cwd"])
    if key in ("name", "notify"):
        value = routine[key]
        return t(VALUE_WORDS[value]) if key == "notify" else value
    value = routine["advanced"][key]
    if key == "thinking":
        return value or t("Default")
    if key == "time_limit_minutes":
        return t("%(count)g minutes", count=float(value)) if float(value) else t("None")
    if key == "spend_limit_dollars":
        return "$%.2f" % float(value) if float(value) else t("None")
    if key == "transcripts":
        return t("Last %(count)d", count=int(value)) if int(value) else t("All")
    return t(VALUE_WORDS[value])


def setting_rows(routine, advanced_open=False):
    """Return the short settings list, then Advanced, folded unless ``advanced_open``."""
    rows = []
    for key, label, _kind, _choices in SETTINGS:
        rows.append({"key": "setting:" + key, "state": "", "cells": [t(label), setting_value(routine, key)]})
    fold = "-" if advanced_open else "+"
    rows.append({"key": "advanced:", "state": "", "cells": ["%s %s" % (fold, t("Advanced")), ""]})
    if advanced_open:
        for key, label, _kind, _choices in ADVANCED:
            rows.append({"key": "setting:" + key, "state": "", "cells": [t(label), setting_value(routine, key)]})
        for label in LATER:
            rows.append({"key": "", "state": "", "cells": [t(label), t("Later")]})
    return rows


def setting_kind(key):
    """Return ``(kind, choices)`` for a setting."""
    for name, _label, kind, choices in SETTINGS + ADVANCED:
        if name == key:
            return kind, choices
    return "", ()


def field_text(routine, key):
    """Return what the edit field starts with."""
    if key == "model":
        return model_text(routine["model"])
    if key in ("name", "cwd"):
        return str(routine[key])
    return "%g" % float(routine["advanced"][key])


def with_setting(routine, key, text=None):
    """Return a copy of a routine with one setting changed.

    A choice moves to its next value. A field takes ``text``. ``store.save_routine``
    checks the result.
    """
    changed = dict(routine, advanced=dict(routine["advanced"]))
    kind, choices = setting_kind(key)
    target = changed if key in ("name", "cwd", "model", "notify") else changed["advanced"]
    if kind == "choice":
        place = choices.index(target[key]) if target[key] in choices else -1
        target[key] = choices[(place + 1) % len(choices)]
    elif kind == "number":
        try:
            target[key] = float(text)
        except ValueError:
            raise ValueError(t("Enter a number."))
        if key == "transcripts":
            target[key] = int(target[key])
    else:
        target[key] = str(text).strip()
    return changed


def version_rows(versions, now):
    """Return a routine's versions, newest first, and who saved each."""
    who = {"agent": "Hotfix", "cli": t("terminal")}
    rows = [{"heading": "", "cells": [t("VERSION"), t("SAVED"), t("BY")]}]
    for version in reversed(versions):
        saved = store.read_time(version.get("saved_at") or "") or now
        rows.append({"key": "version:%d" % version["version"], "state": "", "cells": [
            str(version["version"]), schedule.when_text(saved, now), who.get(version.get("changed_by"), t("you")),
        ]})
    return rows


# ------------------------------------------------------------------ headers and keys


def scheduler_text(data):
    """Return the scheduler's health in a few words, for the top right corner."""
    if data["scheduler"].get("paused"):
        return t("Everything is paused")
    if not data["scheduler_on"]:
        return t("Runs only while Hotfix is open")
    age = data["last_check"]
    if age is None:
        return t("Scheduler on")
    if age > 180:
        return t("Scheduler on, last checked %(age)s ago", age=seconds_text(age))
    return t("Scheduler on")


def routine_header(routine):
    """Return the lines above a routine's tabs."""
    state = t("enabled") if routine["enabled"] else t("paused")
    facts = [schedule.describe_all(routine), short_path(routine["cwd"]), model_name(routine["model"]) or t("Default model")]
    return [
        "%s   %s" % (routine["name"], t("%(state)s, version %(number)d", state=state, number=routine.get("version") or 0)),
        does_text(routine),
        "  |  ".join(facts),
    ]


def run_header(run, data):
    """Return the lines above a run's transcript."""
    now = data["now"]
    names = _named(data)
    source = t(SOURCE_WORDS.get(run.get("source"), ""))
    if run.get("parent_run"):
        parent = next((item for item in data["runs"] if item["run_id"] == run["parent_run"]), None)
        source = _run_name(parent, names) if parent else source
    facts = [t("Started by %(who)s", who=source), t("version %(number)d", number=run.get("version") or 0)]
    if run.get("model"):
        facts.append(run["model"].rsplit("/", 1)[-1])
    facts.append(seconds_text(run_seconds(run, now)))
    if run.get("dollars") is not None:
        facts.append(dollars_text(run["dollars"]))
    lines = [
        "%s   %s   %s" % (_run_name(run, names), _started(run, now), t(STATE_WORDS.get(run.get("state"), ""))),
        "  |  ".join(facts),
    ]
    if run.get("note"):
        lines.append(run["note"])
    if run.get("summary"):
        lines += ["", summary_text(run)]
    if run.get("input"):
        lines.append(t("Input: %(text)s", text=one_line(run["input"])[:300]))
    if run.get("changed_files"):
        lines.append(t("Files: %(names)s", names=", ".join(short_path(name) for name in run["changed_files"][:6])))
    return lines


def key_line(page, tab="", live=False, paused=False, enabled=True):
    """Return ``[(key, label)]`` for one page. One action has one name and one key everywhere.

    Back is a filled button on the toolbar, not a key-line entry, and it is never
    labeled with Esc. Letter keys still run these actions as a second path.
    """
    if page == "overview":
        return [
            ("n", t("New")),
            ("s", t("Stop")),
            ("p", t("Resume All") if paused else t("Pause All")),
        ]
    if page == "routines":
        return [("n", t("New")), ("r", t("Run")), ("p", t("Pause"))]
    if page == "runs":
        return [("f", t("Filter")), ("r", t("Rerun")), ("s", t("Stop"))]
    if page == "schedule":
        return [("n", t("New")), ("p", t("Pause"))]
    if page == "schedule_off":
        return [("o", t("Turn On")), ("n", t("New")), ("p", t("Pause"))]
    if page == "routine":
        if tab == "version":
            return [("v", t("Restore"))]
        return [("r", t("Run")), ("e", t("Edit")), ("p", t("Pause") if enabled else t("Resume")), ("d", t("Delete"))]
    if page == "run":
        if live:
            return [("s", t("Stop"))]
        return [("c", t("Continue")), ("r", t("Rerun")), ("o", t("Folder")), ("y", t("Copy"))]
    if page == "delete":
        return [("d", t("Delete"))]
    return []


def back_label():
    """Return the always-visible Back button label. It is never named Esc."""
    return t("Back")


def trigger_json(routine):
    """Return the routine's trigger list as editable JSON text."""
    return json.dumps(routine.get("triggers") or [], indent=2)


def trigger_example():
    """Return the one-line example shown under the schedule field."""
    return t('Example: [{"kind": "schedule", "in_minutes": 10}]')


def edited_routine(routine, name, cwd, prompt, trigger_text):
    """Return a normalized routine built from the in-place editor fields.

    Raises ``ValueError`` with a plain sentence when the schedule is not JSON,
    a trigger is unsound, or the routine fails ``store.check_routine``.
    """
    try:
        triggers = json.loads(trigger_text)
    except ValueError:
        raise ValueError(t("The schedule must be a JSON list of triggers."))
    if not isinstance(triggers, list):
        raise ValueError(t("The schedule must be a JSON list of triggers."))
    changed = dict(routine or {})
    changed["name"] = str(name or "").strip()
    folder = str(cwd or "").strip()
    changed["cwd"] = os.path.abspath(os.path.expanduser(folder)) if folder else ""
    changed["prompt"] = str(prompt or "")
    changed["triggers"] = triggers
    normalized = store.normalize_routine(changed)
    for trigger in normalized["triggers"]:
        problem = schedule.check_trigger(trigger)
        if problem:
            raise ValueError(problem)
    problems = store.check_routine(normalized)
    if problems:
        raise ValueError(" ".join(problems))
    return normalized


# ------------------------------------------------------------------ layout


def fit(text, width):
    """Return ``text`` in exactly ``width`` cells, ending in ``...`` when it is cut."""
    if width <= 0:
        return ""
    if cell_len(text) > width:
        text = set_cell_size(text, max(0, width - 3)).rstrip() + "..."[:width]
    return set_cell_size(text, width)


def layout(rows, width):
    """Return one line of text per row, with the columns of each section lined up.

    Every column but the last is as wide as its widest value, up to a third of the
    width. The last column takes what is left.
    """
    lines = []
    start = 0
    while start < len(rows):
        end = start + 1
        while end < len(rows) and "cells" in rows[end] and not ("heading" in rows[end]):
            end += 1
        block = [row for row in rows[start:end] if row.get("cells")]
        columns = max([len(row["cells"]) for row in block] or [0])
        widths = []
        for column in range(columns):
            sizes = [cell_len(row["cells"][column]) for row in block if column < len(row["cells"]) - 1]
            widths.append(min(max(sizes or [0]), max(12, width // 3)))
        for row in rows[start:end]:
            if not row.get("cells"):
                lines.append(row["heading"])
                continue
            parts = []
            used = 0
            for column, cell in enumerate(row["cells"][:-1]):
                parts.append(fit(cell, widths[column]))
                used += widths[column] + 2
            last = row["cells"][-1]
            room = max(8, width - used)
            parts.append(last if cell_len(last) <= room else fit(last, room))
            lines.append("  ".join(parts))
        start = end
    return lines
