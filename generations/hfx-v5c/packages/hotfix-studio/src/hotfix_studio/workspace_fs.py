"""Path-jailed workspace filesystem, git helpers, and checkpoints."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time


IGNORE_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".next",
    "target",
    ".hotfix-studio-trash",
}

MAX_FILE_BYTES = 1_500_000


def safe_path(path, roots):
    """Return resolved real path when inside one of roots, else raise PermissionError."""
    if not path:
        raise PermissionError("No path given.")
    real = os.path.realpath(os.path.expanduser(path))
    for root in roots:
        root_real = os.path.realpath(root)
        if real == root_real:
            return real
        try:
            common = os.path.commonpath([real, root_real])
        except ValueError:
            continue
        if common == root_real:
            return real
    raise PermissionError("Path is outside allowed roots: %s" % path)


def resolve_jailed_path(workspace_dir, rel_path):
    """Resolve rel_path strictly inside workspace_dir or raise ValueError on escape."""
    return safe_path(
        os.path.join(os.path.abspath(workspace_dir), str(rel_path or "").strip().lstrip("/")),
        [os.path.abspath(workspace_dir)],
    )


def list_file_tree(workspace_dir, max_entries=1200):
    root = Path(workspace_dir).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("Workspace directory does not exist: %s" % workspace_dir)
    counter = [0]

    def _walk(dir_path, depth):
        entries = []
        if depth > 8 or counter[0] >= max_entries:
            return entries
        try:
            children = sorted(dir_path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return entries
        for child in children:
            if counter[0] >= max_entries:
                break
            name = child.name
            if name in IGNORE_DIRS or name.startswith(".DS_Store"):
                continue
            rel = child.relative_to(root).as_posix()
            counter[0] += 1
            if child.is_dir() and not child.is_symlink():
                entries.append(
                    {"name": name, "path": rel, "type": "dir", "children": _walk(child, depth + 1)}
                )
            elif child.is_file():
                try:
                    size = child.stat().st_size
                except OSError:
                    size = 0
                entries.append({"name": name, "path": rel, "type": "file", "size": size})
        return entries

    return {
        "root": str(root),
        "name": root.name,
        "truncated": counter[0] >= max_entries,
        "entries": _walk(root, 0),
    }


def extract_outline(rel_path, content):
    symbols = []
    ext = Path(rel_path).suffix.lower()
    lines = str(content or "").splitlines()
    py_re = re.compile(r"^\s*(async\s+def|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)")
    for line_no, line in enumerate(lines[:3000], start=1):
        if ext == ".py":
            m = py_re.match(line)
            if m:
                kind = "class" if m.group(1) == "class" else "fn"
                symbols.append({"kind": kind, "name": m.group(2), "line": line_no})
        if len(symbols) >= 120:
            break
    return symbols


def read_file(workspace_dir, rel_path):
    target = resolve_jailed_path(workspace_dir, rel_path)
    if not os.path.isfile(target):
        raise FileNotFoundError("File not found: %s" % rel_path)
    size = os.path.getsize(target)
    if size > MAX_FILE_BYTES:
        raise ValueError("File is too large to open in editor (%d bytes)." % size)
    raw = Path(target).read_bytes()
    if b"\x00" in raw[:4096]:
        raise ValueError("Binary files cannot be opened in the text editor.")
    text = raw.decode("utf-8", errors="replace")
    root = Path(workspace_dir).expanduser().resolve()
    return {
        "path": str(Path(target).relative_to(root).as_posix()),
        "abs_path": str(target),
        "size": size,
        "content": text,
        "outline": extract_outline(rel_path, text),
    }


def write_file(workspace_dir, rel_path, content):
    target = resolve_jailed_path(workspace_dir, rel_path)
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    text = str(content if content is not None else "")
    Path(target).write_text(text, encoding="utf-8")
    root = Path(workspace_dir).expanduser().resolve()
    return {
        "ok": True,
        "path": str(Path(target).relative_to(root).as_posix()),
        "size": os.path.getsize(target),
        "outline": extract_outline(rel_path, text),
    }


def create_entry(workspace_dir, rel_path, entry_type="file", initial_content=""):
    target = resolve_jailed_path(workspace_dir, rel_path)
    if os.path.exists(target):
        raise FileExistsError("Already exists: %s" % rel_path)
    if entry_type == "dir":
        os.makedirs(target, exist_ok=False)
    else:
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_text(str(initial_content or ""), encoding="utf-8")
    root = Path(workspace_dir).expanduser().resolve()
    return {
        "ok": True,
        "path": str(Path(target).relative_to(root).as_posix()),
        "type": entry_type,
    }


def rename_entry(workspace_dir, old_rel, new_rel):
    src = resolve_jailed_path(workspace_dir, old_rel)
    dst = resolve_jailed_path(workspace_dir, new_rel)
    if not os.path.exists(src):
        raise FileNotFoundError("Source not found: %s" % old_rel)
    if os.path.exists(dst):
        raise FileExistsError("Target already exists: %s" % new_rel)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    os.rename(src, dst)
    root = Path(workspace_dir).expanduser().resolve()
    return {
        "ok": True,
        "old_path": str(Path(src).relative_to(root).as_posix()),
        "new_path": str(Path(dst).relative_to(root).as_posix()),
    }


def delete_entry(workspace_dir, rel_path):
    target = resolve_jailed_path(workspace_dir, rel_path)
    root = Path(workspace_dir).expanduser().resolve()
    if Path(target).resolve() == root:
        raise ValueError("Cannot delete the workspace root.")
    if not os.path.exists(target):
        raise FileNotFoundError("Not found: %s" % rel_path)
    trash_root = Path(tempfile.gettempdir()) / "hotfix_studio_trash"
    trash_root.mkdir(parents=True, exist_ok=True)
    token = "del_%d_%s" % (int(time.time() * 1000), Path(target).name.replace("/", "_"))
    trash_dst = trash_root / token
    shutil.move(str(target), str(trash_dst))
    return {"ok": True, "path": str(Path(target).relative_to(root).as_posix()), "undo_token": token}


def restore_deleted_entry(workspace_dir, rel_path, undo_token):
    clean_tok = Path(str(undo_token or "")).name
    trash_src = Path(tempfile.gettempdir()) / "hotfix_studio_trash" / clean_tok
    if not clean_tok or not trash_src.exists():
        raise FileNotFoundError("Trash entry expired or not found.")
    dst = resolve_jailed_path(workspace_dir, rel_path)
    if os.path.exists(dst):
        raise FileExistsError("Cannot restore: path already exists (%s)." % rel_path)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(trash_src), str(dst))
    return {"ok": True, "path": rel_path}


def _run_git(workspace_dir, args, timeout_sec=10):
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(workspace_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
        return res.returncode, res.stdout, res.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, "", str(exc)


def is_git_repo(workspace_dir):
    rc, out, _ = _run_git(workspace_dir, ["rev-parse", "--is-inside-work-tree"])
    return rc == 0 and out.strip() == "true"


def get_git_status(workspace_dir):
    if not is_git_repo(workspace_dir):
        return {"is_git": False, "branch": "", "files": []}
    _, br_out, _ = _run_git(workspace_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = br_out.strip() or "HEAD"
    rc, st_out, _ = _run_git(workspace_dir, ["status", "--porcelain=v1", "-uall"])
    files = []
    if rc == 0:
        for line in st_out.splitlines():
            if len(line) < 4:
                continue
            code = line[:2]
            path = line[3:].strip()
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            status_letter = code.strip() or "M"
            if code == "??":
                status_letter = "U"
            files.append({"path": path, "code": code, "status": status_letter})
    return {"is_git": True, "branch": branch, "files": files}


def get_file_diff(workspace_dir, rel_path):
    if not is_git_repo(workspace_dir):
        return {"path": rel_path, "diff": "", "is_git": False}
    target = resolve_jailed_path(workspace_dir, rel_path)
    root = Path(workspace_dir).expanduser().resolve()
    clean_rel = Path(target).relative_to(root).as_posix()
    rc, diff_out, _ = _run_git(workspace_dir, ["diff", "HEAD", "--", clean_rel])
    if rc == 0 and diff_out.strip():
        return {"path": clean_rel, "diff": diff_out, "is_git": True}
    _, diff_wt, _ = _run_git(workspace_dir, ["diff", "--", clean_rel])
    if diff_wt.strip():
        return {"path": clean_rel, "diff": diff_wt, "is_git": True}
    if os.path.isfile(target):
        _, ls_out, _ = _run_git(workspace_dir, ["ls-files", "--error-unmatch", clean_rel])
        if not ls_out.strip():
            lines = Path(target).read_text(encoding="utf-8", errors="replace").splitlines()
            header = ["--- /dev/null", "+++ b/" + clean_rel, "@@ -0,0 +1,%d @@" % len(lines)]
            body = ["+" + ln for ln in lines[:1000]]
            return {"path": clean_rel, "diff": "\n".join(header + body), "is_git": True}
    return {"path": clean_rel, "diff": "", "is_git": True}


def create_checkpoint(workspace_dir, label="turn"):
    if not is_git_repo(workspace_dir):
        return ""
    rc_head, head_out, _ = _run_git(workspace_dir, ["rev-parse", "HEAD"])
    if rc_head != 0:
        return ""
    rc_stash, stash_out, _ = _run_git(workspace_dir, ["stash", "create", "hotfix-studio:" + str(label)])
    if rc_stash == 0 and stash_out.strip():
        return "stash:" + stash_out.strip()
    return "head:" + head_out.strip()


def restore_checkpoint(workspace_dir, checkpoint_id):
    if not checkpoint_id or not is_git_repo(workspace_dir):
        raise ValueError("No valid git checkpoint available to restore.")
    if checkpoint_id.startswith("head:"):
        ref = checkpoint_id.split(":", 1)[1]
        rc, _, err = _run_git(workspace_dir, ["checkout", ref, "--", "."])
        if rc != 0:
            raise RuntimeError("Failed to restore HEAD checkpoint: " + err.strip())
        return {"ok": True, "restored": checkpoint_id}
    if checkpoint_id.startswith("stash:"):
        ref = checkpoint_id.split(":", 1)[1]
        _run_git(workspace_dir, ["checkout", "HEAD", "--", "."])
        rc, _, err = _run_git(workspace_dir, ["stash", "apply", "--index", ref])
        if rc != 0:
            rc2, _, err2 = _run_git(workspace_dir, ["stash", "apply", ref])
            if rc2 != 0:
                raise RuntimeError("Failed to apply stash checkpoint: " + (err2 or err).strip())
        return {"ok": True, "restored": checkpoint_id}
    raise ValueError("Unrecognized checkpoint format: %s" % checkpoint_id)


def create_scratch_sandbox():
    """Fresh git sandbox under the system temp dir for tests and demos."""
    base = Path(tempfile.gettempdir()) / "hotfix_studio_sandboxes"
    base.mkdir(parents=True, exist_ok=True)
    ws = base / ("sandbox_" + time.strftime("%Y%m%d_%H%M%S"))
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "README.md").write_text("# Hotfix Studio Scratch Sandbox\n", encoding="utf-8")
    (ws / "app.py").write_text(
        'def add(a, b):\n    return a + b\n\n\ndef multiply(a, b):\n    return a * b\n',
        encoding="utf-8",
    )
    (ws / "test_app.py").write_text(
        "from app import add, multiply\n\n\n"
        "def test_add():\n    assert add(2, 3) == 5\n\n\n"
        "def test_multiply():\n    assert multiply(4, 5) == 20\n",
        encoding="utf-8",
    )
    _run_git(ws, ["init", "-q"])
    _run_git(ws, ["config", "user.email", "hotfix-studio@local"])
    _run_git(ws, ["config", "user.name", "Hotfix Studio"])
    _run_git(ws, ["add", "."])
    _run_git(ws, ["commit", "-q", "-m", "Initial scratch sandbox"])
    return str(ws.resolve())