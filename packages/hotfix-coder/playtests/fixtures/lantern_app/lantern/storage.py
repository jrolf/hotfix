"""Read and write the Lantern task file.

The store is one JSON object with a ``tasks`` list. A missing file is an
empty list. A broken file raises ``StoreError``.
"""

import json
import os

from lantern.errors import StoreError, TaskNotFound
from lantern.models import task_from_dict


def load_tasks(path):
    """Return the tasks stored at ``path``.

    A missing file is an empty list. Each item is turned into a Task.
    """
    if not path or not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise StoreError("Could not read %s: %s" % (path, exc))
    rows = []
    if isinstance(data, dict):
        items = data.get("tasks") or []
    elif isinstance(data, list):
        items = data
    else:
        raise StoreError("The task file is not a list or an object.")
    for item in items:
        rows.append(task_from_dict(item))
    return rows


def save_tasks(path, tasks):
    """Write ``tasks`` to ``path`` as a JSON object."""
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    payload = {"tasks": [task.to_dict() for task in tasks or []]}
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
    except OSError as exc:
        raise StoreError("Could not write %s: %s" % (path, exc))
    return path


def find_task(tasks, task_id):
    """Return the task with ``task_id``, or raise ``TaskNotFound``."""
    wanted = str(task_id or "").strip()
    for task in tasks or []:
        if task.id == wanted:
            return task
    raise TaskNotFound("No task %s." % wanted)


def replace_task(tasks, task):
    """Return a new list with ``task`` replacing the same id."""
    found = False
    rows = []
    for item in tasks or []:
        if item.id == task.id:
            rows.append(task)
            found = True
        else:
            rows.append(item)
    if not found:
        raise TaskNotFound("No task %s." % task.id)
    return rows


def remove_task(tasks, task_id):
    """Return a new list without ``task_id``."""
    wanted = str(task_id or "").strip()
    rows = [task for task in tasks or [] if task.id != wanted]
    if len(rows) == len(tasks or []):
        raise TaskNotFound("No task %s." % wanted)
    return rows
