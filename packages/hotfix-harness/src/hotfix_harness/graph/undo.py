"""~30 ms throwaway-index git worktree snapshot & restore, plus file-bytes non-git fallback.

Before any mutating Specialist (``builder`` or ``debugger``) runs on a git checkout, the gateway
copies the real git index to a temporary ``GIT_INDEX_FILE``, runs ``git add -A`` and
``git write-tree``, and records the resulting tree SHA on the task in ``work_graph.json``. The
user's real staged index and ``HEAD`` remain untouched, while 1-click task undo restores tracked
edits, untracked creations, executable bits, and symlinks in ~30 milliseconds.
"""

import os
import subprocess
import tempfile


def _git(cwd, args, env_extra=None):
    """Execute ``git <args>`` inside ``cwd`` and return ``(returncode, stdout_bytes)``."""
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    completed = subprocess.run(["git"] + list(args), cwd=cwd, env=env, capture_output=True)
    return completed.returncode, completed.stdout


def git_root(cwd):
    """Return the top-level git worktree path containing ``cwd``, or ``None`` outside git."""
    try:
        code, out = _git(cwd, ["rev-parse", "--show-toplevel"])
    except OSError:
        return None
    if code != 0:
        return None
    return out.decode("utf-8", errors="replace").strip()


def snapshot_tree(cwd):
    """Snapshot the working tree (tracked + untracked, excluding ignored) via throwaway index."""
    root = git_root(cwd)
    if root is None:
        return None

    code, out = _git(root, ["rev-parse", "--git-path", "index"])
    if code != 0:
        return None
    real_index = out.decode("utf-8", errors="replace").strip()
    if not os.path.isabs(real_index):
        real_index = os.path.join(root, real_index)

    fd, temp_index = tempfile.mkstemp(prefix="tfc2-idx-")
    os.close(fd)
    try:
        if os.path.exists(real_index):
            with open(real_index, "rb") as src, open(temp_index, "wb") as dst:
                dst.write(src.read())
        else:
            os.remove(temp_index)

        env = {"GIT_INDEX_FILE": temp_index}
        # Exclude internal .hotfix/ and .tfc/ runtime directories and transient Python bytecode caches
        # from workspace code snapshots so undo and completion gates never treat traces or .pyc files as edits.
        code, _ = _git(
            root,
            [
                "add", "-A", "--", ".",
                ":!.hotfix", ":!**/.hotfix/**",
                ":!.tfc", ":!**/.tfc/**",
                ":!**/__pycache__/**", ":!**/*.pyc",
            ],
            env,
        )
        if code != 0:
            code, _ = _git(root, ["add", "-A"], env)
            if code != 0:
                return None
        code, tree_out = _git(root, ["write-tree"], env)
        if code != 0:
            return None
        return tree_out.decode("utf-8", errors="replace").strip()
    finally:
        if os.path.exists(temp_index):
            try:
                os.remove(temp_index)
            except OSError:
                pass


def _parse_raw_diff(out_bytes):
    """Parse ``git diff-tree --raw -z`` bytes into ``(status, mode, sha, rel_path)`` tuples."""
    fields = out_bytes.split(b"\0")
    changes = []
    idx = 0
    while idx + 1 < len(fields) and fields[idx]:
        header_parts = fields[idx].decode("utf-8", errors="replace").lstrip(":").split()
        rel_path = fields[idx + 1].decode("utf-8", errors="replace")
        if (
            len(header_parts) >= 5
            and not (rel_path in (".tfc", ".hotfix") or rel_path.startswith((".tfc/", ".hotfix/")))
            and "__pycache__/" not in rel_path
            and not rel_path.endswith(".pyc")
        ):
            changes.append((header_parts[4][0], header_parts[1], header_parts[3], rel_path))
        idx += 2
    return changes


def _diff_between_trees(root, current_tree, target_tree):
    """Return raw changes required to transform ``current_tree`` back to ``target_tree``."""
    code, out = _git(root, ["diff-tree", "-r", "--raw", "-z", "--no-renames", current_tree, target_tree])
    if code != 0:
        return []
    return _parse_raw_diff(out)


def diff_unified_since_tree(cwd, base_tree=None, paths=None):
    """Return unified diff text between ``base_tree`` (or ``HEAD``) and the current working tree."""
    root = git_root(cwd)
    if root is None:
        return ""
    current = snapshot_tree(cwd)
    ref = base_tree or "HEAD"
    if current is None:
        return ""
    cmd = ["diff", ref, current, "--", ".", ":!.tfc", ":!.hotfix"]
    if paths:
        cmd = ["diff", ref, current, "--"] + list(paths)
    code, out = _git(root, cmd)
    if code != 0 and not base_tree:
        return ""
    return out.decode("utf-8", errors="replace")


def tree_changes(cwd, target_tree):
    """Preview ``{'path', 'action'}`` records that ``restore_tree(cwd, target_tree)`` would apply."""
    root = git_root(cwd)
    current = snapshot_tree(cwd)
    if root is None or current is None or not target_tree:
        return []
    action_map = {"M": "restore", "T": "restore", "A": "recreate", "D": "remove"}
    preview = []
    for status, _mode, _sha, rel_path in _diff_between_trees(root, current, target_tree):
        preview.append({"path": rel_path, "action": action_map.get(status, "restore")})
    return preview


def _prune_empty_dirs(folder, stop_root):
    """Remove empty parent directories up to ``stop_root``."""
    cur = folder
    while cur != stop_root and cur.startswith(stop_root + os.sep):
        if os.path.isdir(cur) and not os.listdir(cur):
            try:
                os.rmdir(cur)
            except OSError:
                break
            cur = os.path.dirname(cur)
        else:
            break


def restore_tree(cwd, target_tree):
    """Restore ``cwd``'s git worktree to match ``target_tree`` without touching ``.tfc/``."""
    root = git_root(cwd)
    current = snapshot_tree(cwd)
    if root is None or current is None or not target_tree:
        return []

    applied = []
    for status, mode, sha, rel_path in _diff_between_trees(root, current, target_tree):
        target_path = os.path.join(root, rel_path)
        if status == "D":
            if os.path.lexists(target_path):
                os.remove(target_path)
                _prune_empty_dirs(os.path.dirname(target_path), root)
            applied.append({"path": rel_path, "action": "remove"})
            continue

        code, blob = _git(root, ["cat-file", "blob", sha])
        if code != 0:
            continue
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        if os.path.lexists(target_path):
            os.remove(target_path)
        if mode == "120000":
            os.symlink(blob.decode("utf-8", errors="replace"), target_path)
        else:
            with open(target_path, "wb") as handle:
                handle.write(blob)
            os.chmod(target_path, 0o755 if mode == "100755" else 0o644)
        action = "restore" if status in ("M", "T") else "recreate"
        applied.append({"path": rel_path, "action": action})
    return applied


def remember_file(snapshots, run_key, abs_path):
    """Record original bytes for ``abs_path`` before first mutation when outside a git repo."""
    bucket = snapshots.setdefault(run_key, {})
    if abs_path in bucket:
        return
    if os.path.isfile(abs_path):
        with open(abs_path, "rb") as handle:
            bucket[abs_path] = handle.read()
    else:
        bucket[abs_path] = None


def restore_files(snapshots, run_key):
    """Restore remembered files for ``run_key`` in non-git workspaces."""
    applied = []
    for abs_path, original in (snapshots.get(run_key) or {}).items():
        if original is None:
            if os.path.lexists(abs_path):
                os.remove(abs_path)
                applied.append({"path": abs_path, "action": "remove"})
        else:
            os.makedirs(os.path.dirname(abs_path), exist_ok=True)
            with open(abs_path, "wb") as handle:
                handle.write(original)
            applied.append({"path": abs_path, "action": "restore"})
    return applied
