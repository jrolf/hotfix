"""V8A call-site sweep: find other places that mention what a patch changed, and hand them to the critic.

A Lane B patch can satisfy the task text and still break a caller it never opened: the
builder changes a function, a module three folders away still calls the old shape. V7G's Craft
Finish caught this class of miss with a sweep, but it also replaced the critic. V8A keeps the
sweep and keeps the critic. After Tier-1 passes, the symbols the diff touched are searched for
in the rest of the workspace (outside the changed lines, outside tests, outside vendored
folders), and the hits go into the critic's prompt as *breakage candidates*. A candidate is
a place worth a look, never an automatic failure: the critic decides whether the patch still
works there, and a real miss goes to the repair path V7C already has.

The sweep is bounded three ways so it can never become the slow part of a turn: at most
``v8a_sweep_max_symbols`` symbols, at most ``v8a_sweep_max_sites`` sites, and one
``v8a_sweep_wall_s`` second wall budget. Names that match too much to be useful (dunder
methods, ``main``, ``get``, ``__init__``, ``name``, ``value`` and friends) are filtered before
searching. Kill switch: ``enable_v8a_callsite_sweep``.

Ported from V7G ``craft.py`` (``changed_symbols_from_diff``, ``changed_line_ranges``,
``find_reference_sites``); the generic-name filter is new and the V7G reviewer call is not
imported.
"""

import fnmatch
import os
import re
import subprocess
import time

from hotfix_harness.graph.undo import diff_unified_since_tree
from hotfix_harness.relpath import normalize_rel_path

# Words that name too many unrelated things to be a useful reference-sweep key. V7G skipped
# seven; V8A adds the names that flood a sweep in ordinary codebases.
_SKIPPED_SYMBOLS = frozenset([
    "main", "test", "init", "run", "get", "set", "setup", "name", "value", "values", "data",
    "result", "results", "item", "items", "key", "keys", "path", "file", "text", "config",
    "args", "kwargs", "self", "cls", "new", "add", "remove", "update", "delete", "create",
    "read", "write", "load", "save", "start", "stop", "close", "open", "handle", "process",
    "helper", "utils", "util", "index", "type", "id", "len", "str", "int", "list", "dict",
])

# One regex per language family. Each captures the declared name in group 1.
_PYTHON_DEF_RE = re.compile(r"^\s*(?:async\s+def|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)")
_PYTHON_CONST_RE = re.compile(r"^([A-Z][A-Z0-9_]*)\s*=(?!=)")
_JS_FUNCTION_RE = re.compile(r"\bfunction\s*\*?\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*\(")
_JS_ARROW_RE = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:async\s*)?\(")
_GO_FUNC_RE = re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)")
_RUST_FN_RE = re.compile(r"\bfn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[(<]")
_SYMBOL_PATTERNS = (
    _PYTHON_DEF_RE,
    _PYTHON_CONST_RE,
    _JS_FUNCTION_RE,
    _JS_ARROW_RE,
    _GO_FUNC_RE,
    _RUST_FN_RE,
)

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@(.*)$")

# Directories that never hold code worth updating by hand.
_EXCLUDED_DIRS = frozenset(["node_modules", ".venv", "vendor", "dist", "build", ".git"])
_TEST_DIRS = frozenset(["test", "tests"])
_TEST_FILE_PATTERNS = ("test_*", "*_test.*", "*.spec.*")

# Largest file the no-git fallback walk will read, in bytes.
_WALK_MAX_FILE_BYTES = 1000000

def _strip_diff_prefix(line):
    """Return a diff body line without its leading ``+`` or ``-`` marker."""
    return line[1:] if line and line[0] in "+-" else line


def changed_symbols_from_diff(diff_text, max_symbols):
    """Collect the names of functions, classes, and constants a unified diff touches.

    Looks at every ``+`` and ``-`` line and at the context text after each ``@@`` hunk
    header (which names the enclosing definition). Recognized declarations: Python ``def``,
    ``async def``, ``class`` and top-level ``UPPER_NAME =``; JS/TS ``function NAME`` and
    ``const|let|var NAME = (async) (``; Go ``func (recv) NAME``; Rust ``fn NAME``.

    Names shorter than three characters, dunder names, and the generic words in
    ``_SKIPPED_SYMBOLS`` are skipped because they match too much to be worth sweeping. The result is
    de-duplicated in first-seen order and capped at ``max_symbols``.
    """
    names = []
    for raw_line in str(diff_text or "").splitlines():
        if raw_line.startswith("+++") or raw_line.startswith("---"):
            continue
        candidate_texts = []
        hunk = _HUNK_RE.match(raw_line)
        if hunk:
            candidate_texts.append(hunk.group(3).strip())
        elif raw_line.startswith("+") or raw_line.startswith("-"):
            candidate_texts.append(_strip_diff_prefix(raw_line))
        for text in candidate_texts:
            for pattern in _SYMBOL_PATTERNS:
                found = pattern.search(text)
                if not found:
                    continue
                name = found.group(1)
                if len(name) < 3:
                    continue
                if name.startswith("__") and name.endswith("__"):
                    continue
                if name in _SKIPPED_SYMBOLS:
                    continue
                if name not in names:
                    names.append(name)
    return names[: max(0, int(max_symbols))]


def rewritten_definitions_from_diff(diff_text, max_symbols):
    """Return definitions whose declaration line the diff removed or rewrote.

    Only lines starting with ``-`` (not ``---``) are searched, and only the declaration
    patterns that name a callable or a class. A name that appears only on a ``+`` line is
    a new definition, and a name that appears only in an ``@@`` hunk header is the enclosing
    function. Neither is a symbol, because nothing can be calling an old shape of either.
    A rename or a signature change shows as a removed ``def`` line and is returned.

    The same length, dunder, and generic-name filters as ``changed_symbols_from_diff`` apply.
    """
    declaration_patterns = tuple(pattern for pattern in _SYMBOL_PATTERNS if pattern is not _PYTHON_CONST_RE)
    names = []
    for raw_line in str(diff_text or "").splitlines():
        if raw_line.startswith("---") or raw_line.startswith("+++"):
            continue
        if not raw_line.startswith("-"):
            continue
        text = _strip_diff_prefix(raw_line)
        for pattern in declaration_patterns:
            found = pattern.search(text)
            if not found:
                continue
            name = found.group(1)
            if len(name) < 3:
                continue
            if name.startswith("__") and name.endswith("__"):
                continue
            if name in _SKIPPED_SYMBOLS:
                continue
            if name not in names:
                names.append(name)
    return names[: max(0, int(max_symbols))]


def changed_line_ranges(diff_text):
    """Return ``{path: [(start, end), ...]}`` in new-file line numbers from a unified diff.

    Built from the ``@@ -a,b +c,d @@`` hunk headers. Pure deletions (``d == 0``) add no
    range because no new-file line changed, and deleted files (``+++ /dev/null``) are skipped.
    """
    ranges = {}
    current_path = None
    for raw_line in str(diff_text or "").splitlines():
        if raw_line.startswith("+++ "):
            target = raw_line[4:].split("\t", 1)[0].strip()
            if target == "/dev/null":
                current_path = None
            else:
                current_path = target[2:] if target.startswith("b/") else target
            continue
        hunk = _HUNK_RE.match(raw_line)
        if not hunk or current_path is None:
            continue
        start = int(hunk.group(1))
        count = int(hunk.group(2)) if hunk.group(2) is not None else 1
        if count <= 0:
            continue
        ranges.setdefault(current_path, []).append((start, start + count - 1))
    return ranges


def _is_excluded_site(rel_path):
    """Return True when a reference hit is in a test, vendored, or generated location."""
    normalized = normalize_rel_path(rel_path)
    parts = normalized.split("/")
    for folder in parts[:-1]:
        if folder in _EXCLUDED_DIRS or folder in _TEST_DIRS:
            return True
    base = parts[-1].lower()
    for pattern in _TEST_FILE_PATTERNS:
        if fnmatch.fnmatch(base, pattern):
            return True
    return False


def _inside_changed_range(rel_path, line_no, changed_ranges):
    """Return True when ``rel_path:line_no`` falls inside a changed hunk."""
    for start, end in (changed_ranges or {}).get(rel_path) or []:
        if start <= line_no <= end:
            return True
    return False


def _git_grep_hits(cwd, name, timeout_s):
    """Return ``(path, line, text)`` hits of whole-word ``name`` from ``git grep``, or None on failure."""
    command = ["git", "grep", "-n", "-w", "-I", "-F", "--no-color", "-e", name]
    try:
        proc = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=max(0.5, timeout_s),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode not in (0, 1):
        return None
    hits = []
    for raw_line in (proc.stdout or "").splitlines():
        pieces = raw_line.split(":", 2)
        if len(pieces) < 3 or not pieces[1].isdigit():
            continue
        hits.append((pieces[0], int(pieces[1]), pieces[2]))
    return hits


def _walk_hits(cwd, name, deadline):
    """Return whole-word hits of ``name`` from a bounded ``os.walk`` (used when there is no git)."""
    word = re.compile(r"(?<![A-Za-z0-9_$])%s(?![A-Za-z0-9_$])" % re.escape(name))
    hits = []
    for folder, dirs, files in os.walk(cwd):
        dirs[:] = [d for d in dirs if d not in _EXCLUDED_DIRS and not d.startswith(".")]
        for filename in files:
            if time.monotonic() > deadline:
                return hits
            full = os.path.join(folder, filename)
            try:
                if os.path.getsize(full) > _WALK_MAX_FILE_BYTES:
                    continue
                with open(full, "r", encoding="utf-8") as handle:
                    for line_no, text in enumerate(handle, start=1):
                        if word.search(text):
                            hits.append((os.path.relpath(full, cwd), line_no, text.rstrip("\n")))
            except (OSError, UnicodeDecodeError):
                continue
    return hits


def find_reference_sites(cwd, names, changed_ranges, max_sites, wall_s):
    """Find other places in the repository that mention the changed symbols.

    For each name this runs ``git grep -n -w -I`` (a bounded ``os.walk`` when ``cwd`` has no
    ``.git``) and drops hits that are inside the changed hunks (the builder already wrote
    those), under ``test`` or ``tests`` directories or in ``test_*``, ``*_test.*``, and
    ``*.spec.*`` files (tests are not call sites to hand-edit), and under ``node_modules``,
    ``.venv``, ``vendor``, ``dist``, ``build``, and ``.git``.

    Returns up to ``max_sites`` dicts ``{"path", "line", "text", "symbol"}``. The whole call
    respects one wall budget of ``wall_s`` seconds.
    """
    deadline = time.monotonic() + float(wall_s)
    sites = []
    seen = set()
    has_git = os.path.exists(os.path.join(cwd, ".git"))
    for name in names or []:
        if len(sites) >= int(max_sites) or time.monotonic() >= deadline:
            break
        hits = None
        if has_git:
            hits = _git_grep_hits(cwd, name, deadline - time.monotonic())
        if hits is None:
            hits = _walk_hits(cwd, name, deadline)
        for rel_path, line_no, text in hits:
            if len(sites) >= int(max_sites):
                break
            if _is_excluded_site(rel_path):
                continue
            if _inside_changed_range(rel_path, line_no, changed_ranges):
                continue
            key = (rel_path, line_no)
            if key in seen:
                continue
            seen.add(key)
            sites.append({"path": rel_path, "line": line_no, "text": text.strip()[:200], "symbol": name})
    return sites


def run_callsite_sweep(cwd, base_tree, config=None):
    """Run the sweep for the work done since ``base_tree`` and return a plain result dict.

    Returns ``{"symbols": [...], "sites": [...], "elapsed_s": float}``. Both lists are empty
    when the diff names no sweepable symbol or the sweep finds no outside reference. Never
    raises: any failure yields the empty result, because a sweep that cannot run must not
    block a build that already passed Tier-1.

    Example: after a patch that renames the signature of ``parse_row`` in ``a.py``, a result
    such as ``{"symbols": ["parse_row"], "sites": [{"path": "b.py", "line": 12,
    "text": "parse_row(line)", "symbol": "parse_row"}], "elapsed_s": 0.04}``.
    """
    cfg = config or {}
    started = time.monotonic()
    signature = (
        bool(cfg.get("enable_v8e_signature_sweep", True))
        and str(cfg.get("v8e_sweep_mode") or "signature") == "signature"
    )
    mode = "signature" if signature else "mention"
    empty = {"symbols": [], "sites": [], "elapsed_s": 0.0, "mode": mode}
    if not bool(cfg.get("enable_v8a_callsite_sweep", True)):
        return empty
    try:
        diff_text = diff_unified_since_tree(cwd, base_tree=base_tree)
        cap = int(cfg.get("v8a_sweep_max_symbols", 8))
        if signature:
            symbols = rewritten_definitions_from_diff(diff_text, cap)
        else:
            symbols = changed_symbols_from_diff(diff_text, cap)
        if not symbols:
            return empty
        sites = find_reference_sites(
            cwd,
            symbols,
            changed_line_ranges(diff_text),
            int(cfg.get("v8a_sweep_max_sites", 40)),
            float(cfg.get("v8a_sweep_wall_s", 10)),
        )
    except Exception:
        return {"symbols": [], "sites": [], "elapsed_s": round(time.monotonic() - started, 3), "mode": mode}
    return {
        "symbols": symbols,
        "sites": sites,
        "elapsed_s": round(time.monotonic() - started, 3),
        "mode": mode,
    }


def format_breakage_candidates(sweep):
    """Render a sweep result as the critic-prompt section, or ``""`` when it found no sites.

    The wording says "candidates" on purpose. The critic is told these are places to look at,
    that most of them will already be fine, and that only a site the patch really breaks is a
    gap.
    """
    sites = (sweep or {}).get("sites") or []
    if not sites:
        return ""
    rows = "\n".join("- %s:%d  `%s`  (%s)" % (s["path"], s["line"], s["text"], s["symbol"]) for s in sites)
    return (
        "## Possible Breakage Candidates (call-site sweep)\n"
        "The patch changed these symbols: %s.\n"
        "These other places mention them and were not part of the patch. They are candidates, "
        "not failures: most will already work. Report a gap only for a site the patch really "
        "breaks, and name its path in missing_callers.\n%s\n\n"
        % (", ".join(sweep.get("symbols") or []), rows)
    )
