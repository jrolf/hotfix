"""Path-jailed workspace filesystem, git helpers, and checkpoints."""

import difflib
import json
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


_PY_SYMBOL_RE = re.compile(r"^\s*(async\s+def|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)")
_JS_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:function\*?|class)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_GO_SYMBOL_RE = re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)")
_RS_SYMBOL_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|trait)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_SYMBOL_BY_EXT = {
    ".js": _JS_SYMBOL_RE,
    ".jsx": _JS_SYMBOL_RE,
    ".ts": _JS_SYMBOL_RE,
    ".tsx": _JS_SYMBOL_RE,
    ".mjs": _JS_SYMBOL_RE,
    ".go": _GO_SYMBOL_RE,
    ".rs": _RS_SYMBOL_RE,
}
_SOURCE_EXTENSIONS = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".go", ".rs", ".md", ".css", ".html", ".json"}


def extract_outline(rel_path, content):
    """Return symbol rows ``{kind, name, line}`` for one source file.

    Python keeps ``fn`` / ``class``. Other languages report ``symbol``. The
    scan stops at 120 symbols so a generated file cannot flood the outline.
    """
    symbols = []
    ext = Path(rel_path).suffix.lower()
    lines = str(content or "").splitlines()
    pattern = _SYMBOL_BY_EXT.get(ext)
    for line_no, line in enumerate(lines[:3000], start=1):
        if ext == ".py":
            match = _PY_SYMBOL_RE.match(line)
            if match:
                kind = "class" if match.group(1) == "class" else "fn"
                symbols.append({"kind": kind, "name": match.group(2), "line": line_no, "path": rel_path})
        elif pattern is not None:
            match = pattern.match(line)
            if match:
                symbols.append({"kind": "symbol", "name": match.group(1), "line": line_no, "path": rel_path})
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


def _checkpoint_store_path():
    """Return the Studio checkpoint ledger under the Hotfix home.

    The ledger is not inside the workspace, so a snapshot of the user's repo
    does not record the IDE's own timeline.
    """
    from hotfix_harness.config import hotfix_home

    folder = os.path.join(hotfix_home(), "studio")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return os.path.join(folder, "checkpoints.json")


def _load_checkpoint_ledger():
    path = _checkpoint_store_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_checkpoint_ledger(ledger):
    path = _checkpoint_store_path()
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(ledger, handle, indent=2)
    os.replace(temp, path)


def record_checkpoint(workspace_dir, checkpoint_id, label="turn"):
    """Append one checkpoint id to the timeline for ``workspace_dir``.

    Empty ids (a folder that is not a git repo) are ignored. The list is
    capped at 40 entries, oldest dropped first, so the scrubber stays short.
    """
    clean_id = str(checkpoint_id or "").strip()
    if not clean_id:
        return []
    key = os.path.realpath(os.path.abspath(workspace_dir))
    ledger = _load_checkpoint_ledger()
    rows = list(ledger.get(key) or [])
    rows.append({
        "id": clean_id,
        "label": str(label or "turn"),
        "ts": time.time(),
    })
    ledger[key] = rows[-40:]
    _save_checkpoint_ledger(ledger)
    return list_checkpoints(workspace_dir)


def list_checkpoints(workspace_dir):
    """Return the recorded checkpoint timeline for ``workspace_dir``, oldest first."""
    key = os.path.realpath(os.path.abspath(workspace_dir))
    rows = _load_checkpoint_ledger().get(key) or []
    return [row for row in rows if isinstance(row, dict) and row.get("id")]


def search_workspace(workspace_dir, query, max_hits=80):
    """Search text files inside the workspace jail.

    ``query`` is a literal substring unless it begins with ``re:``, in which
    case the remainder is a Python regular expression. Binary files and the
    usual dependency directories are skipped. Each hit is ``path``, ``line``,
    and a short ``text`` preview.
    """
    needle = str(query or "")
    if not needle.strip():
        return []
    use_regex = needle.startswith("re:")
    pattern = None
    if use_regex:
        try:
            pattern = re.compile(needle[3:])
        except re.error as exc:
            raise ValueError("Invalid search pattern: %s" % exc)
    root = Path(workspace_dir).expanduser().resolve()
    hits = []
    cap = max(1, min(200, int(max_hits or 80)))
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in IGNORE_DIRS and not name.startswith(".")]
        for name in filenames:
            if len(hits) >= cap:
                return hits
            ext = Path(name).suffix.lower()
            if ext and ext not in _SOURCE_EXTENSIONS and ext not in (".txt", ".toml", ".ini", ".cfg"):
                continue
            full = Path(dirpath) / name
            try:
                if full.stat().st_size > 400_000:
                    continue
                raw = full.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:1024]:
                continue
            text = raw.decode("utf-8", errors="replace")
            rel = full.relative_to(root).as_posix()
            for line_no, line in enumerate(text.splitlines(), start=1):
                matched = pattern.search(line) if pattern is not None else (needle in line)
                if not matched:
                    continue
                hits.append({"path": rel, "line": line_no, "text": line.strip()[:240]})
                if len(hits) >= cap:
                    return hits
    return hits


def workspace_symbols(workspace_dir, query="", max_hits=200):
    """Return symbol rows across the workspace, optionally filtered by ``query``."""
    root = Path(workspace_dir).expanduser().resolve()
    needle = str(query or "").strip().lower()
    rows = []
    cap = max(1, min(400, int(max_hits or 200)))
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in IGNORE_DIRS and not name.startswith(".")]
        for name in filenames:
            if len(rows) >= cap:
                return rows
            if Path(name).suffix.lower() not in _SYMBOL_BY_EXT and not name.endswith(".py"):
                continue
            full = Path(dirpath) / name
            try:
                if full.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rel = full.relative_to(root).as_posix()
            for symbol in extract_outline(rel, text):
                if needle and needle not in symbol["name"].lower() and needle not in rel.lower():
                    continue
                rows.append(symbol)
                if len(rows) >= cap:
                    return rows
    return rows


def replace_line_range(workspace_dir, rel_path, start_line, end_line, replacement):
    """Replace inclusive 1-based lines and return the new file text.

    ``end_line`` may equal ``start_line`` for a single line. A replacement
    that is empty deletes the range. When ``end_line`` is less than
    ``start_line``, nothing is deleted and the replacement is inserted
    before ``start_line``. That is how a rejected deletion hunk puts the
    old lines back. The write is the caller's job when the person has not
    accepted the hunk yet; this function only computes text.
    """
    doc = read_file(workspace_dir, rel_path)
    lines = doc["content"].splitlines()
    start = max(1, int(start_line or 1))
    end = int(end_line if end_line is not None else start)
    if start > len(lines) + 1:
        raise ValueError("start_line is past the end of the file.")
    new_lines = str(replacement if replacement is not None else "").splitlines()
    # end_line < start_line means "insert before start_line". A pure deletion
    # hunk in a unified diff has a zero-width new range, and rejecting it has
    # to put the old lines back without deleting the line that follows.
    if end < start:
        merged = lines[: start - 1] + new_lines + lines[start - 1 :]
    else:
        end = max(start, end)
        merged = lines[: start - 1] + new_lines + lines[end:]
    text = "\n".join(merged)
    if doc["content"].endswith("\n") or text:
        text = text + "\n"
    return text


def unified_diff_text(rel_path, before, after):
    """Return a unified diff between two texts for ``rel_path``."""
    before_lines = str(before or "").splitlines(keepends=True)
    after_lines = str(after or "").splitlines(keepends=True)
    diff = difflib.unified_diff(
        before_lines,
        after_lines,
        fromfile="a/" + rel_path,
        tofile="b/" + rel_path,
    )
    return "".join(diff)


def apply_hunk(workspace_dir, rel_path, start_line, end_line, replacement):
    """Write an accepted line-range replacement and return the saved file row."""
    if not rel_path:
        raise ValueError("path is required.")
    new_text = replace_line_range(workspace_dir, rel_path, start_line, end_line, replacement)
    return write_file(workspace_dir, rel_path, new_text)


def _graph_file_order(work_graph):
    """Return file paths in work-graph node order, plus the nodes themselves."""
    nodes = []
    if isinstance(work_graph, dict):
        nodes = work_graph.get("nodes") or work_graph.get("tasks") or []
    elif isinstance(work_graph, list):
        nodes = work_graph
    ordered = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        for key in ("files", "paths", "allowed_paths", "outputs"):
            values = node.get(key) or []
            if isinstance(values, str):
                values = [values]
            for item in values:
                path = str(item or "").strip()
                if path and path not in ordered:
                    ordered.append(path)
    return ordered, [node for node in nodes if isinstance(node, dict)]


def _node_for_path(path, nodes):
    """Return the first graph node whose file list contains ``path``."""
    for node in nodes:
        blob = []
        for key in ("files", "paths", "allowed_paths", "outputs"):
            values = node.get(key) or []
            if isinstance(values, str):
                values = [values]
            blob.extend(str(item) for item in values)
        if path in blob:
            return node
    return None


def causal_diff(workspace_dir, work_graph=None, verifier_gates=None):
    """Return per-file diffs ordered by the work graph when one is present.

    Without a graph the order is alphabetical, which is the same list git
    status already has after a sort. Each row carries the matching task id
    and the latest verifier gate whose path or task id lines up, so the diff
    header can show the proof without a second request.
    """
    status = get_git_status(workspace_dir)
    changed = [item.get("path") for item in (status.get("files") or []) if item.get("path")]
    graph_order, nodes = _graph_file_order(work_graph)
    ordered = []
    for path in graph_order:
        if path in changed and path not in ordered:
            ordered.append(path)
    for path in sorted(changed):
        if path not in ordered:
            ordered.append(path)
    gates = verifier_gates if isinstance(verifier_gates, list) else []
    files = []
    for path in ordered:
        diff = get_file_diff(workspace_dir, path)
        node = _node_for_path(path, nodes)
        task_id = ""
        rationale = ""
        if node:
            task_id = str(node.get("id") or node.get("task_id") or "")
            rationale = str(node.get("rationale") or node.get("summary") or node.get("title") or "")
        proof = None
        for gate in gates:
            if not isinstance(gate, dict):
                continue
            gate_path = str(gate.get("path") or "")
            gate_task = str(gate.get("task_id") or gate.get("node_id") or "")
            if (gate_path and gate_path == path) or (task_id and gate_task == task_id):
                proof = gate
        files.append({
            "path": path,
            "diff": diff.get("diff") or "",
            "task_id": task_id,
            "rationale": rationale,
            "verifier": proof,
        })
    mode = "causal" if graph_order else "alpha"
    return {"order": mode, "files": files}