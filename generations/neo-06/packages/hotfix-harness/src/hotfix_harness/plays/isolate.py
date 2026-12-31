"""An isolated copy of the workspace for one play branch.

In a git folder the copy is a worktree when that machinery can make one.
Otherwise the tree is copied. ``finish()`` returns the changed files and
their contents and never writes the real workspace.
"""

import os
import shutil
import tempfile

from hotfix_harness.neo.workspace_cache import CACHE_FILE_BYTES, oversized_record


SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache"}
SKIP_DIRS_WITH_GIT = {"node_modules", ".venv", "venv", "__pycache__", ".pytest_cache"}


def _walk_files(root, skip=None):
    """Return relative file paths under ``root``, skipping cache folders."""
    skip = set(skip or SKIP_DIRS)
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in skip]
        for name in filenames:
            full = os.path.join(dirpath, name)
            found.append(os.path.relpath(full, root))
    return found


def _read(path):
    """Return the bytes at ``path``, an oversized record, or ``None`` when missing.

    A file of ``CACHE_FILE_BYTES`` or more is never read into one bytes
    object. The record carries size and a streamed hash so two snapshots
    can still tell whether the file changed.
    """
    if not os.path.isfile(path):
        return None
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    if size >= CACHE_FILE_BYTES:
        return oversized_record(path, size)
    with open(path, "rb") as handle:
        return handle.read()


class IsolatedCopy:
    """One branch's private copy of the workspace."""

    def __init__(self, source, label="branch", include_git=False):
        """Copy ``source`` into a temporary folder named for ``label``."""
        self.source = os.path.realpath(source)
        self.label = str(label or "branch")
        self.include_git = bool(include_git)
        self._skip = SKIP_DIRS_WITH_GIT if self.include_git else SKIP_DIRS
        self._tmp = tempfile.TemporaryDirectory(prefix="hotfix-play-%s-" % self.label)
        self.cwd = self._tmp.name
        self._copy_tree()
        self._before = self._snapshot()

    def _copy_tree(self):
        """Copy the source tree. Git folders still get a plain copy in this first cut.

        A worktree would share the object store. The play contract only
        requires that one branch cannot see another branch's edits, which a
        full copy also guarantees. ``include_git`` copies ``.git`` so a
        second attempt can run the same git commands as the primary.
        """
        for name in os.listdir(self.source):
            if name in self._skip:
                continue
            src = os.path.join(self.source, name)
            dest = os.path.join(self.cwd, name)
            if os.path.isdir(src):
                shutil.copytree(
                    src,
                    dest,
                    ignore=shutil.ignore_patterns(*self._skip),
                    dirs_exist_ok=True,
                    symlinks=True,
                )
            else:
                shutil.copy2(src, dest)

    def _snapshot(self):
        """Return ``{label: bytes}`` for every file in the copy."""
        snap = {}
        skip = set(self._skip)
        skip.add(".git")
        for label in _walk_files(self.cwd, skip):
            snap[label] = _read(os.path.join(self.cwd, label))
        return snap

    def finish(self):
        """Return the files this branch changed, without writing the real workspace.

        Each item is ``{"path", "before", "after"}``. A deleted file has
        ``after`` of ``None``. A new file has ``before`` of ``None``.
        """
        after = self._snapshot()
        labels = sorted(set(self._before) | set(after))
        changed = []
        for label in labels:
            before = self._before.get(label)
            now = after.get(label)
            if before == now:
                continue
            changed.append({"path": label, "before": before, "after": now})
        return changed

    def close(self):
        """Remove the temporary copy."""
        self._tmp.cleanup()


def apply_winner(workspace, changed, source_cwd=None):
    """Write a winning branch's changes into the real workspace.

    This is the only moment a play may touch the owner's tree. An oversized
    file is copied from ``source_cwd`` rather than held as bytes.
    """
    for item in changed or []:
        path = os.path.join(workspace, item["path"])
        after = item.get("after")
        if after is None:
            if os.path.isfile(path):
                os.remove(path)
            continue
        os.makedirs(os.path.dirname(path) or workspace, exist_ok=True)
        if isinstance(after, dict) and after.get("oversized"):
            src = os.path.join(source_cwd or "", item["path"])
            if source_cwd and os.path.isfile(src):
                shutil.copy2(src, path)
            continue
        with open(path, "wb") as handle:
            handle.write(after)
