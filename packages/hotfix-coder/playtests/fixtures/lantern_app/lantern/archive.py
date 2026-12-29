"""Archive helpers.

The README documents ``python -m lantern archive``. This module is the
place that command would live. It is not wired into the CLI.
"""


def archive_done(tasks):
    """Return ``(kept, archived)``. Done tasks would move to the archive.

    This function is unused. The CLI archive command does not call it.
    """
    kept = []
    archived = []
    for task in tasks or []:
        if task.status == "done":
            archived.append(task)
        else:
            kept.append(task)
    return kept, archived
