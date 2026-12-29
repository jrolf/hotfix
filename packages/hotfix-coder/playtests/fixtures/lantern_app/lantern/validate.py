"""Input checks used by the CLI before a task is stored."""

from lantern.errors import InvalidTask
from lantern.schedule import is_iso_day


def require_title(title):
    """Return a stripped title, or raise ``InvalidTask``."""
    text = str(title or "").strip()
    if not text:
        raise InvalidTask("A task needs a title.")
    if len(text) > 120:
        raise InvalidTask("A title must be 120 characters or fewer.")
    return text


def require_due(due):
    """Return a due day, or an empty string. A bad day raises."""
    text = str(due or "").strip()
    if not text:
        return ""
    if not is_iso_day(text):
        raise InvalidTask("Due day must be YYYY-MM-DD.")
    return text


def require_priority(priority):
    """Return priority 1, 2, or 3."""
    try:
        number = int(priority)
    except (TypeError, ValueError):
        raise InvalidTask("Priority must be 1, 2, or 3.")
    if number not in (1, 2, 3):
        raise InvalidTask("Priority must be 1, 2, or 3.")
    return number


def split_tags(text):
    """Split a comma-separated tag string."""
    tags = []
    for part in str(text or "").split(","):
        item = part.strip()
        if item and item not in tags:
            tags.append(item)
    return tags
