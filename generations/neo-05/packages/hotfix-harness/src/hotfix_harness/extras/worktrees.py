"""Keep clones that edit at the same time from damaging each other's work.

In a git folder each writing clone works in its own ``git worktree`` seeded with
the owner's uncommitted and untracked files. When it finishes, its changes are
merged back file by file with a three-way merge; if any file conflicts, nothing
is written and the copy and patch are kept. Without git, the paths a clone was
given become leases that other clones may not edit.

``box(job_id, where, parent_cwd)`` is what the agent loop calls; it returns
``{"cwd", "note", "before_tool", "finish"}``.
"""

import os
import shutil
import tempfile
import threading

from hotfix_harness.config import hotfix_home
from hotfix_harness.extras import gitrees


# Ignored folders a clone still needs to run checks; they are linked, not copied.
SHARED = ("node_modules", ".venv", "venv", ".env")


def _read(path):
    """Return the bytes at ``path``, or ``None`` when there is no file."""
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as handle:
        return handle.read()


def _merge_text(base, ours, theirs):
    """Return the three-way merge of the byte strings, or ``None`` on a conflict."""
    with tempfile.TemporaryDirectory(prefix="hfx-merge-") as folder:
        paths = []
        for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            path = os.path.join(folder, name)
            with open(path, "wb") as handle:
                handle.write(data)
            paths.append(path)
        code, merged = gitrees.git(folder, ["merge-file", "-p"] + paths)
    return merged if code == 0 else None


def _plan(worktree, base_tree, new_tree, root):
    """Return ``(writes, conflicts)``: what to put in ``root`` for the clone's changes."""
    writes = []
    conflicts = []
    old_blobs = {path: sha for _s, _m, sha, path in gitrees.tree_diff(worktree, new_tree, base_tree)}
    for status, mode, sha, path in gitrees.tree_diff(worktree, base_tree, new_tree):
        base = None if status == "A" else gitrees.blob(worktree, old_blobs[path])
        theirs = None if status == "D" else gitrees.blob(worktree, sha)
        ours = _read(os.path.join(root, path))
        if ours == theirs:
            continue
        if ours == base:
            writes.append((path, mode, theirs))
            continue
        merged = None
        if base is not None and ours is not None and theirs is not None:
            merged = _merge_text(base, ours, theirs)
        if merged is None:
            conflicts.append(path)
        else:
            writes.append((path, mode, merged))
    return writes, conflicts


def _write(root, writes):
    """Apply the planned writes under ``root``."""
    for path, mode, data in writes:
        full = os.path.join(root, path)
        if data is None:
            os.remove(full)
            continue
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as handle:
            handle.write(data)
        os.chmod(full, 0o755 if mode == "100755" else 0o644)


def _seed(root, worktree):
    """Copy the uncommitted and untracked files of ``root`` into ``worktree``."""
    code, out = gitrees.git(root, ["diff", "--name-only", "-z", "--no-renames", "HEAD"])
    code_new, untracked = gitrees.git(root, ["ls-files", "--others", "--exclude-standard", "-z"])
    if code != 0 or code_new != 0:
        return False
    for raw in (out + untracked).split(b"\0"):
        path = raw.decode("utf-8", errors="replace")
        if not path or path.startswith(".hotfix/"):
            continue
        source = os.path.join(root, path)
        target = os.path.join(worktree, path)
        if os.path.isfile(source):
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(source, target)
        elif os.path.isfile(target):
            os.remove(target)
    for name in SHARED:
        source = os.path.join(root, name)
        target = os.path.join(worktree, name)
        if os.path.exists(source) and not os.path.exists(target):
            os.symlink(source, target)
    return True


class Isolation:
    """Hand each writing clone a safe place to work and merge it back."""

    def __init__(self, session, home_dir, checkpoints=None):
        """Keep the session, the store folder, and the checkpoints taken before merges."""
        self.session = session
        self.folder = os.path.join(home_dir or hotfix_home(), "worktrees")
        self.checkpoints = checkpoints
        self.lock = threading.Lock()
        self.leases = {}

    def box(self, job_id, where, parent_cwd):
        """Return the work area for clone ``job_id`` spawned from ``parent_cwd``."""
        root = gitrees.git_root(parent_cwd)
        if root is not None:
            boxed = self._worktree(job_id, root, parent_cwd)
            if boxed is not None:
                return boxed
        return self._leased(job_id, where, parent_cwd)

    # ------------------------------------------------------------------ git

    def _worktree(self, job_id, root, parent_cwd):
        """Return a worktree box, or ``None`` when one cannot be made (no commit yet)."""
        worktree = os.path.join(self.folder, self.session.session_id, "%s-%s" % (job_id, os.urandom(3).hex()))
        os.makedirs(os.path.dirname(worktree), exist_ok=True)
        with self.lock:
            code, _out = gitrees.git(root, ["worktree", "add", "--detach", "-q", worktree, "HEAD"])
            if code != 0:
                return None
            seeded = _seed(root, worktree)
        base = gitrees.capture_tree(worktree) if seeded else None
        if base is None:
            self._remove(root, worktree)
            return None
        worktree = os.path.realpath(worktree)
        cwd = os.path.join(worktree, os.path.relpath(os.path.realpath(parent_cwd), root))
        cwd = os.path.normpath(cwd)

        def _before_tool(previous):
            def _check(name, args):
                # An absolute path into the parent's folder means the same file in this copy.
                path = str(args.get("path") or "")
                parent = os.path.realpath(parent_cwd)
                if os.path.isabs(path) and os.path.realpath(path).startswith(parent + os.sep):
                    args["path"] = os.path.relpath(os.path.realpath(path), parent)
                return previous(name, args) if previous is not None else ""

            return _check

        note = (
            "You work in your own copy of the project at %s, including the uncommitted changes. "
            "Use relative paths. Your changes are merged back when you finish." % cwd
        )
        return {
            "cwd": cwd,
            "note": note,
            "changed": set(),
            "before_tool": _before_tool,
            "finish": lambda receipt: self._merge(root, worktree, base, receipt),
        }

    def _remove(self, root, worktree):
        """Delete a worktree that no longer holds the only copy of anything."""
        gitrees.git(root, ["worktree", "remove", "--force", worktree])

    def _merge(self, root, worktree, base, receipt):
        """Merge the clone's changes into ``root`` and say what happened in ``receipt``."""
        new = gitrees.capture_tree(worktree)
        changed = [row[3] for row in gitrees.tree_diff(worktree, base, new)] if new else []
        if new and not changed:
            self._remove(root, worktree)
            receipt["files_changed"] = []
            return receipt
        patch = worktree + ".patch"
        _code, diff = gitrees.git(worktree, ["diff", "--binary", base, new or base])
        with open(patch, "wb") as handle:
            handle.write(diff)
        kept = "Its copy is kept at %s and its patch at %s." % (worktree, patch)
        if new is None or receipt["status"] in ("failed", "stopped"):
            receipt["outcome"] += "\nNot merged because the clone did not finish. %s" % kept
            receipt["files_changed"] = []
            return receipt
        with self.lock:
            if self.checkpoints is not None:
                self.checkpoints.before_change("merge")
            writes, conflicts = _plan(worktree, base, new, root)
            if not conflicts:
                _write(root, writes)
                if self.checkpoints is not None:
                    self.checkpoints.close_turn()
        if conflicts:
            receipt["status"] = "conflict"
            receipt["files_changed"] = []
            receipt["outcome"] = (
                "CONFLICT in %s: these changed in both places, so nothing from this clone was applied. "
                "%s Resolve it deliberately.\n%s" % (", ".join(conflicts), kept, receipt["outcome"])
            )
            return receipt
        self._remove(root, worktree)
        os.remove(patch)
        receipt["files_changed"] = changed
        receipt["outcome"] += "\nIts changes are now in the workspace. Run the check again here."
        return receipt

    # ------------------------------------------------------------------ plain folders

    def _leased(self, job_id, where, cwd):
        """Return a box that works in place and may not edit another clone's paths."""
        mine = [os.path.realpath(os.path.join(cwd, path)) for path in where]
        with self.lock:
            self.leases[job_id] = mine

        def _before_tool(previous):
            def _check(name, args):
                if name in ("file_edit", "file_write"):
                    full = os.path.realpath(os.path.join(cwd, os.path.expanduser(str(args.get("path") or ""))))
                    with self.lock:
                        for other, paths in self.leases.items():
                            if other != job_id and any(full == p or full.startswith(p + os.sep) for p in paths):
                                return "%s is being edited by clone %s. Report the change you need instead." % (
                                    args.get("path"), other,
                                )
                return previous(name, args) if previous is not None else ""

            return _check

        def _finish(receipt):
            with self.lock:
                self.leases.pop(job_id, None)
            return receipt

        return {"cwd": cwd, "note": "", "before_tool": _before_tool, "finish": _finish}
