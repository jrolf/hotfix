"""Export helpers for Lantern.

CSV export is implemented. Archive export is documented in the README and
is not implemented.
"""

from lantern.formatting import task_line


def to_csv(tasks):
    """Return a CSV string with a header row."""
    lines = ["id,title,status,priority,due,tags"]
    for task in tasks or []:
        tags = " ".join(task.tags)
        title = task.title.replace(",", " ")
        lines.append("%s,%s,%s,%s,%s,%s" % (
            task.id,
            title,
            task.status,
            task.priority,
            task.due,
            tags,
        ))
    return "\n".join(lines) + "\n"


def to_lines(tasks):
    """Return the same lines the list command prints, without a heading."""
    return "\n".join(task_line(task) for task in tasks or []) + ("\n" if tasks else "")
