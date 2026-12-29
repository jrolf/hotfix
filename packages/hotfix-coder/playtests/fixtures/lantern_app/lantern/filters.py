"""Filter a task list by status, tag, priority, and due day."""


def by_status(tasks, status):
    """Return tasks whose status equals ``status``."""
    wanted = str(status or "").strip()
    return [task for task in tasks or [] if task.status == wanted]


def by_tag(tasks, tag):
    """Return tasks that carry ``tag``."""
    return [task for task in tasks or [] if task.has_tag(tag)]


def by_priority(tasks, priority):
    """Return tasks with this priority."""
    wanted = int(priority)
    return [task for task in tasks or [] if task.priority == wanted]


def open_tasks(tasks):
    """Return tasks that are not done."""
    return [task for task in tasks or [] if task.is_open()]


def due_on(tasks, day):
    """Return tasks whose due day equals ``day``."""
    wanted = str(day or "").strip()
    return [task for task in tasks or [] if task.due == wanted]


def by_ids(tasks, wanted):
    """Return tasks whose id is in ``wanted``."""
    ids = set(str(item) for item in wanted or [])
    return [task for task in tasks or [] if task.id in ids]


def without_done(tasks):
    """Return tasks that are not done. Same as ``open_tasks``."""
    return open_tasks(tasks)


def apply_filters(tasks, status="", tag="", priority=None, due=""):
    """Apply every named filter and return the remaining tasks."""
    rows = list(tasks or [])
    if status:
        rows = by_status(rows, status)
    if tag:
        rows = by_tag(rows, tag)
    if priority is not None and priority != "":
        rows = by_priority(rows, priority)
    if due:
        rows = due_on(rows, due)
    return rows
