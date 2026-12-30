"""One Atlas per session, saved beside the session.

Tools are offered when ``plan_board`` is on. The board brief is injected as a
notice when the board changes. A clone receipt can complete the task it was
given.
"""

import os

from hotfix_harness.atlas import Atlas


def board_path(session_dir):
    """Return the save path for this session's board."""
    return os.path.join(session_dir, "plan_board.json")


def board_enabled(policy):
    """Return True when the session policy turns the plan board on."""
    return bool((policy or {}).get("plan_board"))


def open_board(session_dir, name="session"):
    """Load the board if it exists, else create an empty one."""
    path = board_path(session_dir)
    if os.path.isfile(path):
        return Atlas.load(path)
    return Atlas(name)


def save_board(atlas, session_dir):
    """Save ``atlas`` beside the session."""
    os.makedirs(session_dir, exist_ok=True)
    atlas.save(board_path(session_dir))


def brief_notice(atlas):
    """Return the board brief as a harness notice."""
    text = atlas.brief() if hasattr(atlas, "brief") else str(atlas)
    return "[Harness notice]\nPlan board:\n%s" % text


def complete_from_receipt(atlas, task_id, files_changed):
    """Mark ``task_id`` done with a receipt naming the files changed."""
    task = atlas.get_task(task_id) if hasattr(atlas, "get_task") else None
    if task is None:
        return False
    if hasattr(task, "complete"):
        task.complete(receipt={"files_changed": list(files_changed or [])})
        return True
    return False
