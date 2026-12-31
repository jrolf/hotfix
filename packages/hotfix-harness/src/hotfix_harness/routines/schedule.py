"""When a trigger fires, and how to say it in words. Pure functions: every one is given the time.

A schedule trigger holds exactly one of these, plus optional ``start`` and ``end``
times and a ``skip`` list of dates::

    {"kind": "schedule", "cron": "0 8 * * 1-5"}
    {"kind": "schedule", "every_minutes": 45, "start": "2026-12-28T09:00"}
    {"kind": "schedule", "at": "2026-12-28T16:05"}
    {"kind": "schedule", "in_minutes": 10}

``in_minutes`` is a one-shot delay from the moment the routine is saved. Saving
writes ``at`` as that moment plus the delay, and keeps ``in_minutes`` so the
card can still say "In 10 minutes".

A chain trigger fires when another routine finishes. ``delay_minutes`` waits
that long after the first run actually ends::

    {"kind": "routine", "after": "scan-news", "on": "relevant"}
    {"kind": "routine", "after": "scan-news", "on": "succeeded", "delay_minutes": 120}

Times are naive local wall-clock times. "9 AM" therefore stays 9 AM when the clocks
change, and a time the change skips fires at the first minute after it.
"""

from datetime import datetime, timedelta


WEEKDAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
RESULT_WORDS = ("always", "succeeded", "failed")

# A trigger that should not run late still fires when the tick is only a little behind.
ON_TIME = timedelta(minutes=5)
GRACE = timedelta(hours=24)


def _moment(text):
    """Return a naive local ``datetime`` for an ISO time, or ``None``."""
    from hotfix_harness.routines.store import read_time

    return read_time(text) if text else None


def whole_minutes(value):
    """Return ``value`` as a whole number of minutes, or ``None`` when it is not one.

    ``10``, ``"10"``, and ``10.0`` all count. ``10.5``, ``True``, and ``"soon"`` do not.
    """
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    try:
        if float(value) != number:
            return None
    except (TypeError, ValueError):
        return None
    return number


def check_trigger(trigger):
    """Return what is wrong with a trigger in plain words, or ``""``."""
    from thoughtflow.chron import parse_cron

    if not isinstance(trigger, dict):
        return "A trigger must be an object."
    if trigger.get("kind") == "routine":
        if not trigger.get("after"):
            return "A routine trigger needs the id of the routine it follows (after)."
        if trigger.get("delay_minutes") not in (None, ""):
            minutes = whole_minutes(trigger.get("delay_minutes"))
            if minutes is None or minutes < 1:
                return "delay_minutes must be 1 or more."
        return ""
    if trigger.get("kind") != "schedule":
        return "A trigger is a schedule or a routine, not %r." % trigger.get("kind")

    given = [key for key in ("cron", "every_minutes", "at", "in_minutes") if trigger.get(key)]
    # Saving an in_minutes trigger writes ``at`` and keeps ``in_minutes`` for display.
    if "in_minutes" in given and "at" in given and "cron" not in given and "every_minutes" not in given:
        given = ["in_minutes"]
    if len(given) != 1:
        return "A schedule needs exactly one of cron, every_minutes, at, or in_minutes."
    if given[0] == "cron":
        try:
            parse_cron(str(trigger["cron"]))
        except ValueError as exc:
            return "The schedule %r is not valid: %s" % (trigger["cron"], exc)
    if given[0] == "every_minutes":
        try:
            minutes = int(trigger["every_minutes"])
        except (TypeError, ValueError):
            minutes = 0
        if minutes < 1:
            return "every_minutes must be 1 or more."
    if given[0] == "in_minutes":
        minutes = whole_minutes(trigger.get("in_minutes"))
        if minutes is None or minutes < 1:
            return "in_minutes must be 1 or more."
    for key in ("at", "start", "end"):
        if trigger.get(key) and _moment(trigger[key]) is None:
            return "%s must look like 2026-12-28T16:05." % key
    for date in trigger.get("skip") or []:
        if _moment(date) is None:
            return "Each skip date must look like 2026-12-28."
    return ""


def resolve_in_minutes(trigger, now):
    """Return a copy of ``trigger`` with ``at`` set from ``in_minutes`` and ``now``.

    A trigger that is not a one-shot delay is returned unchanged. Seconds are
    dropped so the saved time matches the clock the person sees.
    """
    trigger = dict(trigger or {})
    if trigger.get("kind") != "schedule" or not trigger.get("in_minutes"):
        return trigger
    minutes = whole_minutes(trigger.get("in_minutes")) or 0
    moment = (now + timedelta(minutes=minutes)).replace(second=0, microsecond=0)
    trigger["at"] = moment.isoformat()
    return trigger


def preview_trigger(trigger, now):
    """Return a trigger a card can ask for next times, filling ``at`` from ``in_minutes``.

    An unsaved draft has ``in_minutes`` and no ``at`` yet. The preview uses ``now``
    so the card can say when it would run if the person approved this moment.
    """
    if trigger.get("kind") == "schedule" and trigger.get("in_minutes") and not trigger.get("at"):
        return resolve_in_minutes(trigger, now)
    return trigger


def _next_raw(trigger, after):
    """Return the next time from the trigger's rule alone, ignoring end and skip dates."""
    if trigger.get("at"):
        moment = _moment(trigger["at"])
        return moment if moment and moment > after else None

    start = _moment(trigger.get("start"))
    if trigger.get("every_minutes"):
        step = timedelta(minutes=int(trigger["every_minutes"]))
        # Without a start the count runs from midnight, so "every 15 minutes" lands on
        # the quarter hour.
        anchor = start or after.replace(hour=0, minute=0, second=0, microsecond=0)
        if anchor > after:
            return anchor
        steps = (after - anchor) // step + 1
        return anchor + step * steps

    from thoughtflow.chron import next_cron_match, parse_cron

    if start is not None and start > after:
        after = start - timedelta(minutes=1)
    return next_cron_match(parse_cron(str(trigger["cron"])), after)


def next_time(trigger, after):
    """Return the first time after ``after`` that a schedule trigger fires, or ``None``."""
    if trigger.get("kind") != "schedule":
        return None
    end = _moment(trigger.get("end"))
    skipped = {str(date)[:10] for date in trigger.get("skip") or []}
    moment = _next_raw(trigger, after)
    # Bounded, because a rule whose every day is skipped has no next time.
    for _ in range(2000):
        if moment is None or (end is not None and moment > end):
            return None
        if moment.date().isoformat() not in skipped:
            return moment
        if trigger.get("at"):
            return None
        moment = _next_raw(trigger, moment)
    return None


def next_times(trigger, after, count=3):
    """Return up to ``count`` upcoming times for a trigger."""
    found = []
    moment = next_time(trigger, after)
    while moment is not None and len(found) < count:
        found.append(moment)
        moment = next_time(trigger, moment)
    return found


def due(trigger, baseline, now, missed_run="run_once"):
    """Decide whether a trigger should fire at ``now``.

    ``baseline`` is the time up to which the trigger is already handled. The result is
    ``("fire", scheduled time)``, ``("missed", scheduled time)`` when a time passed too
    long ago to run, or ``("", None)``. However many times were missed, one run covers
    them.
    """
    first = next_time(trigger, baseline)
    if first is None or first > now:
        return "", None
    window = GRACE if missed_run == "run_once" else ON_TIME
    recent = next_time(trigger, max(baseline, now - window))
    if recent is not None and recent <= now:
        return "fire", recent
    return "missed", first


def upcoming(routines, baselines, now):
    """Return ``[(routine, trigger, next time)]`` for every live schedule trigger.

    A time at or before ``now`` means the trigger is due and has not been handled yet.
    """
    found = []
    for routine in routines:
        if not routine["enabled"]:
            continue
        for trigger in routine["triggers"]:
            if trigger["kind"] != "schedule" or not trigger["enabled"]:
                continue
            baseline = _moment(baselines.get("%s/%s" % (routine["id"], trigger["id"]))) or now
            moment = next_time(trigger, baseline)
            if moment is not None:
                found.append((routine, trigger, moment))
    return found


# ------------------------------------------------------------------ words


def clock_text(moment):
    """Return ``"8:05 AM"``."""
    hour = moment.hour % 12 or 12
    return "%d:%02d %s" % (hour, moment.minute, "AM" if moment.hour < 12 else "PM")


def day_text(moment):
    """Return ``"Mon Dec 28"``."""
    return "%s %d" % (moment.strftime("%a %b"), moment.day)


def when_text(moment, now):
    """Return a short label for a time near ``now``: ``"4:00 PM"``, ``"Mon 8:00 AM"``, or a date."""
    if moment.date() == now.date():
        return clock_text(moment)
    if timedelta(0) <= moment - now < timedelta(days=6):
        return "%s %s" % (moment.strftime("%a"), clock_text(moment))
    return "%s, %s" % (day_text(moment), clock_text(moment))


def _day_words(field):
    """Return words for a cron weekday field, or ``""`` when it needs the raw form."""
    if field == "*":
        return "Every day"
    if field == "1-5":
        return "Weekdays"
    if field in ("0,6", "6,0", "6,7"):
        return "Weekends"
    names = []
    for part in field.split(","):
        if not part.isdigit() or int(part) > 7:
            return ""
        names.append(WEEKDAYS[int(part) % 7] + "s")
    if len(names) == 1:
        return names[0]
    return "%s and %s" % (", ".join(names[:-1]), names[-1])


def _cron_words(expression):
    """Return plain words for the cron shapes people use, else the expression itself."""
    text = str(expression).strip()
    parts = text.split()
    raw = "On schedule %s" % text
    if len(parts) != 5:
        return raw
    minute, hour, day, month, weekday = parts
    any_day = day == "*" and month == "*" and weekday == "*"
    if any_day and hour == "*":
        if minute == "*":
            return "Every minute"
        if minute.startswith("*/") and minute[2:].isdigit():
            return "Every %s minutes" % minute[2:]
        if minute == "0":
            return "Every hour"
        if minute.isdigit():
            return "Every hour at %s past" % minute
    if any_day and minute == "0" and hour.startswith("*/") and hour[2:].isdigit():
        return "Every %s hours" % hour[2:]
    if not minute.isdigit() or month != "*":
        return raw

    clocks = []
    for item in hour.split(","):
        if not item.isdigit():
            return raw
        clocks.append(clock_text(datetime(2000, 1, 1, int(item), int(minute))))
    at = clocks[0] if len(clocks) == 1 else "%s and %s" % (", ".join(clocks[:-1]), clocks[-1])
    if day != "*":
        if weekday == "*" and day.isdigit():
            return "Monthly on day %s at %s" % (day, at)
        return raw
    days = _day_words(weekday)
    return "%s at %s" % (days, at) if days else raw


def _delay_words(minutes):
    """Return ``"1 minute"``, ``"10 minutes"``, ``"1 hour"``, or ``"2 hours"``."""
    minutes = int(minutes)
    if minutes % 60 == 0:
        hours = minutes // 60
        return "1 hour" if hours == 1 else "%d hours" % hours
    return "1 minute" if minutes == 1 else "%d minutes" % minutes


def describe(trigger):
    """Return a trigger in plain words, such as ``"Weekdays at 8:00 AM"``."""
    if trigger.get("kind") == "routine":
        result = str(trigger.get("on") or "always").lower()
        delay = whole_minutes(trigger.get("delay_minutes")) or 0
        after = trigger.get("after")
        if delay:
            wait = _delay_words(delay)
            if result == "always":
                return "%s after %s" % (wait, after)
            if result in ("succeeded", "failed"):
                return "%s after %s %s" % (wait, after, result)
            return "%s after %s, when %s" % (wait, after, result)
        ending = "" if result == "always" else ", when %s" % result
        return "After %s%s" % (after, ending)

    if trigger.get("in_minutes"):
        minutes = whole_minutes(trigger.get("in_minutes")) or 0
        words = "In %s" % _delay_words(minutes)
        moment = _moment(trigger.get("at"))
        if moment is not None:
            words += " (about %s)" % clock_text(moment)
        return words

    if trigger.get("at"):
        moment = _moment(trigger["at"])
        return "Once on %s at %s" % (day_text(moment), clock_text(moment))
    if trigger.get("every_minutes"):
        minutes = int(trigger["every_minutes"])
        if minutes % 60 == 0:
            words = "Every hour" if minutes == 60 else "Every %d hours" % (minutes // 60)
        else:
            words = "Every minute" if minutes == 1 else "Every %d minutes" % minutes
    else:
        words = _cron_words(trigger.get("cron"))

    start = _moment(trigger.get("start"))
    end = _moment(trigger.get("end"))
    if start is not None:
        words += ", from %s" % day_text(start)
    if end is not None:
        words += ", until %s" % day_text(end)
    skipped = [day_text(_moment(date)) for date in trigger.get("skip") or []]
    if skipped:
        words += ", except %s" % ", ".join(skipped)
    return words


def describe_all(routine):
    """Return every live trigger of a routine in one line, or ``"On demand"``."""
    words = [describe(trigger) for trigger in routine["triggers"] if trigger["enabled"]]
    return "; ".join(words) if words else "On demand"
