"""Summary reports for a Lantern task list."""

from lantern.filters import by_status, open_tasks
from lantern.formatting import count_line, heading, join_lines, task_line
from lantern.schedule import overdue_tasks, sort_by_due


def status_counts(tasks):
    """Return ``{status: count}`` for the three statuses."""
    counts = {"open": 0, "doing": 0, "done": 0}
    for task in tasks or []:
        if task.status in counts:
            counts[task.status] += 1
    return counts


def summary_report(tasks, today=""):
    """Return a short summary of the list."""
    counts = status_counts(tasks)
    lines = [
        heading("Lantern summary"),
        count_line("open", counts["open"]),
        count_line("doing", counts["doing"]),
        count_line("done", counts["done"]),
        count_line("still open", len(open_tasks(tasks))),
    ]
    if today:
        lines.append(count_line("overdue", len(overdue_tasks(tasks, today))))
    return join_lines(lines)


def list_report(tasks):
    """Return every task as one line, ordered by due day."""
    lines = [heading("Tasks")]
    for task in sort_by_due(tasks):
        lines.append(task_line(task))
    return join_lines(lines)


def open_report(tasks):
    """Return the open and doing tasks."""
    lines = [heading("Open tasks")]
    for task in sort_by_due(open_tasks(tasks)):
        lines.append(task_line(task))
    return join_lines(lines)


def done_report(tasks):
    """Return the done tasks."""
    lines = [heading("Done")]
    for task in by_status(tasks, "done"):
        lines.append(task_line(task))
    return join_lines(lines)
