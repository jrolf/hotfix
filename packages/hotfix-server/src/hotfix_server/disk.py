"""Keep the server folder under 500 MB by dropping the oldest inbox and logs."""

import os

from hotfix_server import store


DISK_CAP_BYTES = 500 * 1024 * 1024


def folder_size(path):
    """Return the total size of files under ``path``."""
    total = 0
    if not os.path.isdir(path):
        return 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


def _oldest_files(folder):
    """Return files in ``folder`` oldest first."""
    rows = []
    if not os.path.isdir(folder):
        return rows
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        rows.append((mtime, path))
    rows.sort()
    return [path for _mtime, path in rows]


def enforce_disk_cap(home_dir=None, cap=DISK_CAP_BYTES):
    """Delete oldest inbox files, then oldest logs, until the folder fits.

    Returns the number of files removed.
    """
    root = store.server_home(home_dir)
    removed = 0
    inbox = os.path.join(root, "inbox")
    logs = os.path.join(root, "logs")
    while folder_size(root) > cap:
        candidates = _oldest_files(inbox) or _oldest_files(logs)
        if not candidates:
            break
        try:
            os.remove(candidates[0])
            removed += 1
        except OSError:
            break
    return removed
