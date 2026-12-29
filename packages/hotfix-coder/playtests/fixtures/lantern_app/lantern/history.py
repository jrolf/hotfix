"""A tiny in-memory history of task changes.

The CLI does not record history yet. The helpers are here so a later
command can show what changed without reading git.
"""


class History:
    """Keep a list of change notes, oldest first."""

    def __init__(self):
        self.rows = []

    def add(self, task_id, action, detail=""):
        """Append one change note."""
        self.rows.append({
            "id": str(task_id or ""),
            "action": str(action or ""),
            "detail": str(detail or ""),
        })
        return self.rows[-1]

    def for_task(self, task_id):
        """Return the notes for one task id."""
        wanted = str(task_id or "")
        return [row for row in self.rows if row["id"] == wanted]

    def last(self):
        """Return the latest note, or None."""
        if not self.rows:
            return None
        return self.rows[-1]

    def clear(self):
        """Drop every note."""
        self.rows = []
        return self


def format_history(rows):
    """Return history rows as plain lines."""
    lines = []
    for row in rows or []:
        lines.append("%s %s %s" % (row.get("id"), row.get("action"), row.get("detail")))
    return "\n".join(lines)
