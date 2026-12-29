"""Search task titles, notes, and tags."""


def matches(task, needle):
    """Return True when ``needle`` appears in the title, notes, or a tag."""
    wanted = str(needle or "").strip().lower()
    if not wanted:
        return True
    blob = " ".join([task.title, task.notes] + list(task.tags)).lower()
    return wanted in blob


def search_tasks(tasks, needle):
    """Return tasks that match ``needle``."""
    return [task for task in tasks or [] if matches(task, needle)]


def search_notes(tasks, needle):
    """Return tasks whose notes contain ``needle``."""
    wanted = str(needle or "").strip().lower()
    rows = []
    for task in tasks or []:
        if wanted and wanted in task.notes.lower():
            rows.append(task)
    return rows


def search_titles(tasks, needle):
    """Return tasks whose title contains ``needle``."""
    wanted = str(needle or "").strip().lower()
    rows = []
    for task in tasks or []:
        if wanted in task.title.lower():
            rows.append(task)
    return rows
