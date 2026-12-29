"""Task records for Lantern.

A task is a plain dict with a stable id, a title, a status, a priority,
an optional due day, and a list of tags. Helpers convert to and from
that dict and answer small questions about one task.
"""

from lantern.errors import InvalidTask


STATUSES = ("open", "doing", "done")
PRIORITIES = (1, 2, 3)


class Task:
    """One task on the evening list.

    ``due`` is an ISO date string or an empty string. ``tags`` is a list
    of short labels. The object does not talk to disk.
    """

    def __init__(self, task_id, title, status="open", priority=2, due="", tags=None, notes=""):
        self.id = str(task_id or "").strip()
        self.title = str(title or "").strip()
        self.status = str(status or "open").strip()
        self.priority = int(priority)
        self.due = str(due or "").strip()
        self.tags = list(tags or [])
        self.notes = str(notes or "")
        self.validate()

    def validate(self):
        """Raise ``InvalidTask`` when a required field is missing or unknown."""
        if not self.id:
            raise InvalidTask("A task needs an id.")
        if not self.title:
            raise InvalidTask("A task needs a title.")
        if self.status not in STATUSES:
            raise InvalidTask("Unknown status %r." % self.status)
        if self.priority not in PRIORITIES:
            raise InvalidTask("Priority must be 1, 2, or 3.")
        cleaned = []
        for tag in self.tags:
            text = str(tag or "").strip()
            if text and text not in cleaned:
                cleaned.append(text)
        self.tags = cleaned

    def to_dict(self):
        """Return the JSON-ready dict for this task."""
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "priority": self.priority,
            "due": self.due,
            "tags": list(self.tags),
            "notes": self.notes,
        }

    def is_open(self):
        """Return True when the task is not done."""
        return self.status != "done"

    def has_tag(self, tag):
        """Return True when ``tag`` is on this task, ignoring case."""
        wanted = str(tag or "").strip().lower()
        for item in self.tags:
            if item.lower() == wanted:
                return True
        return False

    def mark(self, status):
        """Set the status and validate it."""
        self.status = str(status or "").strip()
        self.validate()
        return self


def task_from_dict(data):
    """Build a ``Task`` from a stored dict."""
    data = data or {}
    return Task(
        data.get("id"),
        data.get("title"),
        status=data.get("status") or "open",
        priority=data.get("priority") or 2,
        due=data.get("due") or "",
        tags=data.get("tags") or [],
        notes=data.get("notes") or "",
    )


def titles(tasks):
    """Return the titles of ``tasks``, in order."""
    return [task.title for task in tasks or []]


def ids(tasks):
    """Return the ids of ``tasks``, in order."""
    return [task.id for task in tasks or []]


def next_id(tasks):
    """Return the next ``T`` id after the highest numbered task."""
    highest = 0
    for task in tasks or []:
        text = str(getattr(task, "id", "") or "")
        if text.startswith("T"):
            try:
                number = int(text[1:])
            except ValueError:
                continue
            if number > highest:
                highest = number
    return "T%d" % (highest + 1)
