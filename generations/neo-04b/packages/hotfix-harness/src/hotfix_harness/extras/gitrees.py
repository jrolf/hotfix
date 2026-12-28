"""Git tree capture and restore through a throwaway index.

Ported from Hotfix's ``graph/undo.py``. The person's index, staged changes, and
``HEAD`` are never touched: a copy of the index is used to write a tree object.
"""

import os
import shutil
import subprocess
import tempfile


def git(cwd, args, env_extra=None, data=None):
    """Run ``git <args>`` in ``cwd`` and return ``(returncode, stdout_bytes)``.

    Example::

        code, out = git(root, ["rev-parse", "HEAD"])
    """
    env = dict(os.environ)
    env.update(env_extra or {})
    try:
        done = subprocess.run(["git"] + list(args), cwd=cwd, env=env, input=data, capture_output=True)
    except OSError:
        return 1, b""
    return done.returncode, done.stdout


def git_root(cwd):
    """Return the top folder of the git worktree holding ``cwd``, or ``None``."""
    code, out = git(cwd, ["rev-parse", "--show-toplevel"])
    if code != 0:
        return None
    return os.path.realpath(out.decode("utf-8", errors="replace").strip())


def capture_tree(cwd):
    """Return the tree SHA of the working files (tracked and untracked, not ignored)."""
    root = git_root(cwd)
    if root is None:
        return None
    code, out = git(root, ["rev-parse", "--git-path", "index"])
    if code != 0:
        return None
    real_index = os.path.join(root, out.decode("utf-8", errors="replace").strip())
    handle, temp_index = tempfile.mkstemp(prefix="hfx-idx-")
    os.close(handle)
    try:
        if os.path.exists(real_index):
            # The copy must keep the index's own time: git compares it with file
            # times to decide whether a same-size edit needs to be re-read.
            shutil.copy2(real_index, temp_index)
        else:
            os.remove(temp_index)
        env = {"GIT_INDEX_FILE": temp_index}
        excluded = [":!.hotfix", ":!**/.hotfix/**", ":!**/__pycache__/**", ":!**/*.pyc"]
        code, _out = git(root, ["add", "-A", "--", "."] + excluded, env)
        if code != 0:
            code, _out = git(root, ["add", "-A"], env)
        if code != 0:
            return None
        code, tree = git(root, ["write-tree"], env)
        if code != 0:
            return None
        return tree.decode("utf-8", errors="replace").strip()
    finally:
        if os.path.exists(temp_index):
            os.remove(temp_index)


def tree_diff(root, from_tree, to_tree):
    """Return ``(status, mode, sha, path)`` rows that turn ``from_tree`` into ``to_tree``."""
    code, out = git(root, ["diff-tree", "-r", "--raw", "-z", "--no-renames", from_tree, to_tree])
    if code != 0:
        return []
    fields = out.split(b"\0")
    rows = []
    index = 0
    while index + 1 < len(fields) and fields[index]:
        header = fields[index].decode("utf-8", errors="replace").lstrip(":").split()
        path = fields[index + 1].decode("utf-8", errors="replace")
        internal = path.startswith(".hotfix/") or "__pycache__/" in path or path.endswith(".pyc")
        if len(header) >= 5 and not internal:
            rows.append((header[4][0], header[1], header[3], path))
        index += 2
    return rows


def blob(root, sha):
    """Return the bytes of blob ``sha``, or ``None``."""
    code, out = git(root, ["cat-file", "blob", sha])
    return out if code == 0 else None


def tree_changes(cwd, target):
    """Return ``[{path, action}]`` describing what restoring ``target`` would do."""
    root = git_root(cwd)
    current = capture_tree(cwd)
    if root is None or current is None or not target:
        return []
    actions = {"M": "restore", "T": "restore", "A": "recreate", "D": "remove"}
    rows = tree_diff(root, current, target)
    return [{"path": path, "action": actions.get(status, "restore")} for status, _mode, _sha, path in rows]


def restore_tree(cwd, target):
    """Make the working files match ``target`` and return what was done."""
    root = git_root(cwd)
    current = capture_tree(cwd)
    if root is None or current is None or not target:
        return []
    applied = []
    for status, mode, sha, path in tree_diff(root, current, target):
        full = os.path.join(root, path)
        if status == "D":
            if os.path.lexists(full):
                os.remove(full)
                parent = os.path.dirname(full)
                while parent != root and os.path.isdir(parent) and not os.listdir(parent):
                    os.rmdir(parent)
                    parent = os.path.dirname(parent)
            applied.append({"path": path, "action": "remove"})
            continue
        data = blob(root, sha)
        if data is None:
            continue
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if os.path.lexists(full):
            os.remove(full)
        if mode == "120000":
            os.symlink(data.decode("utf-8", errors="replace"), full)
        else:
            with open(full, "wb") as handle:
                handle.write(data)
            os.chmod(full, 0o755 if mode == "100755" else 0o644)
        applied.append({"path": path, "action": "restore" if status in ("M", "T") else "recreate"})
    return applied
