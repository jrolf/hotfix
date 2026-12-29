"""Due-day helpers for Lantern.

Days are ISO strings ``YYYY-MM-DD``. Comparison is lexical, which is safe
for that format. The overdue check is the planted bug: it treats a task
due today as overdue.
"""


def is_iso_day(text):
    """Return True when ``text`` looks like ``YYYY-MM-DD``."""
    raw = str(text or "")
    if len(raw) != 10:
        return False
    if raw[4] != "-" or raw[7] != "-":
        return False
    year, month, day = raw.split("-")
    return year.isdigit() and month.isdigit() and day.isdigit()


def overdue(task, today):
    """Return True when an open task is past due.

    The comparison uses ``<=`` instead of ``<``, so a task due today is
    reported as overdue. That is the planted bug.
    """
    if not task.is_open():
        return False
    if not task.due or not is_iso_day(task.due) or not is_iso_day(today):
        return False
    return task.due <= today


def due_today(task, today):
    """Return True when the task is due on ``today``."""
    return bool(task.due) and task.due == today


def upcoming(tasks, today):
    """Return open tasks due after ``today``."""
    rows = []
    for task in tasks or []:
        if task.is_open() and task.due and task.due > today:
            rows.append(task)
    return rows


def overdue_tasks(tasks, today):
    """Return open tasks the overdue check flags."""
    return [task for task in tasks or [] if overdue(task, today)]


def sort_by_due(tasks):
    """Return tasks ordered by due day, empty due days last."""
    def key(task):
        if task.due:
            return (0, task.due, task.id)
        return (1, "", task.id)

    return sorted(tasks or [], key=key)
