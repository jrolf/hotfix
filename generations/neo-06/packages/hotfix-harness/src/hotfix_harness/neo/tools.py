"""The seven NEO tools: read, search, edit, write, shell, job, delegate.

``run_tool`` never raises. ``ctx`` carries cwd, policy, jobs, agent, env,
redact, protected, changed, denied, delegate, and cancel.
"""

import difflib
import json
import os
import re
import shutil
import subprocess

from hotfix_harness.neo.policy import PolicyError, eval_shell_escape, resolve_path

READ_DEFAULT_LIMIT = 400
READ_MAX_CHARS = 40000
LINE_MAX_CHARS = 2000
LISTING_MAX = 200
SEARCH_DETAIL_HITS = 40
SEARCH_DETAIL_FILES = 3
SEARCH_MAX_LINES = 150
SEARCH_MAX_CHARS = 20000
SHELL_DEFAULT_WAIT_S = 20
WAIT_CAP_S = 120
SKIP_DIRS = (".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache")
READ_TOOLS = ("file_read", "file_search")
_REGEX_CHARS = set(".^$*+?()[]{}|\\")
_LEADING_CD = re.compile(r"^\s*cd\s+(\"[^\"]+\"|'[^']+'|\S+)\s*&&\s*")

def _schema(name, description, properties, required):
    """Return one OpenAI function-calling tool declaration."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }

SCHEMAS = {
    "file_read": _schema(
        "file_read",
        "Read a file with line numbers, or list a directory. Use start and limit to page through long files.",
        {
            "path": {"type": "string", "description": "File or directory, relative to the workspace."},
            "start": {"type": "integer", "description": "First line to show (1-based). Default 1."},
            "limit": {"type": "integer", "description": "Maximum lines to show. Default 400."},
        },
        ["path"],
    ),
    "file_search": _schema(
        "file_search",
        "Search file contents (ripgrep). Plain text is matched literally; regex metacharacters make it a regex. "
        "More than 40 hits across more than 3 files returns per-file counts; narrow path or glob to see lines.",
        {
            "pattern": {"type": "string", "description": "Text or regular expression."},
            "path": {"type": "string", "description": "Directory or file to search. Default the workspace."},
            "glob": {"type": "string", "description": "Optional file filter, for example '*.py'."},
            "files_only": {"type": "boolean", "description": "Return matching file paths only."},
        },
        ["pattern"],
    ),
    "file_edit": _schema(
        "file_edit",
        "Replace exact text in a file. 'old' must match the file exactly, including indentation. "
        "count is how many occurrences you expect to replace (0 replaces all).",
        {
            "path": {"type": "string"},
            "old": {"type": "string", "description": "Exact existing text."},
            "new": {"type": "string", "description": "Replacement text."},
            "count": {"type": "integer", "description": "Expected occurrences. Default 1."},
        },
        ["path", "old", "new"],
    ),
    "file_write": _schema(
        "file_write",
        "Create or overwrite a whole file. Prefer file_edit for changes to existing files.",
        {"path": {"type": "string"}, "content": {"type": "string"}},
        ["path", "content"],
    ),
    "shell": _schema(
        "shell",
        "Run a bash command in the workspace. You wait up to wait_s seconds (default 20, max 120). "
        "A command still running after that is NOT killed: it continues as a job and you get a notice "
        "with its result when it finishes. Use job to wait for it or stop it.",
        {
            "command": {"type": "string"},
            "wait_s": {"type": "integer", "description": "Seconds to wait before it becomes a background job."},
        },
        ["command"],
    ),
    "job": _schema(
        "job",
        "Inspect your jobs. No id: list them. With id: show status and output, waiting up to wait_s "
        "seconds (max 120) for it to finish. stop=true stops it.",
        {
            "id": {"type": "string"},
            "wait_s": {"type": "integer"},
            "stop": {"type": "boolean"},
        },
        [],
    ),
    "delegate": _schema(
        "delegate",
        "Start a full clone of yourself on an independent slice. It runs in the background "
        "and its receipt arrives as a notice; keep working meanwhile. When a task has independent "
        "slices (modules, failing tests, directories), start them all together in parallel, "
        "before writing any of them yourself. "
        "Give each clone a precise goal, the files to start from, the check to run, and what a "
        "complete receipt contains, including files_changed.",
        {
            "goal": {"type": "string", "description": "The slice the clone must change and check."},
            "why": {"type": "string", "description": "Why this slice is independent."},
            "where": {"type": "array", "items": {"type": "string"}, "description": "Paths to start from."},
            "done_when": {"type": "string", "description": "What a complete receipt contains."},
        },
        ["goal"],
    ),
}

TOOL_ORDER = ("delegate", "shell", "job", "file_read", "file_search", "file_edit", "file_write")
# The NEO-03A order, shown to the model in the classic (eval) frame.
CLASSIC_ORDER = ("read", "search", "edit", "write", "shell", "job", "delegate")
# Names these tools had before. A model that uses one still succeeds.
TOOL_ALIASES = {"read": "file_read", "search": "file_search", "edit": "file_edit", "write": "file_write"}
# The reverse: the name the classic frame shows for each kernel tool.
CLASSIC_NAMES = {kernel: classic for classic, kernel in TOOL_ALIASES.items()}
# The NEO-03A wording of the two descriptions that changed in NEO-04A.
CLASSIC_DESCRIPTIONS = {
    "file_write": "Create or overwrite a whole file. Prefer edit for changes to existing files.",
    "delegate": (
        "Start a full clone of yourself on an independent slice. It runs in the background "
        "and its receipt arrives as a notice; keep working meanwhile. When a task has independent "
        "slices (files, failing tests, directories), start those slices together in parallel. "
        "Give each clone a precise goal, the files to start from, the check to run, and what a "
        "complete receipt contains, including files_changed."
    ),
}


def shown_name(kernel_name, frame):
    """Return the name the model sees for kernel tool ``kernel_name`` in ``frame``.

    Example::

        >>> shown_name("file_read", "classic"), shown_name("file_read", "delegate_first")
        ('read', 'file_read')
    """
    if frame in ("classic", "lean"):
        return CLASSIC_NAMES.get(kernel_name, kernel_name)
    return kernel_name

def canonical_name(name, agent=None):
    """Return the current tool name for ``name`` (old file tool names are accepted).

    An extra tool that really is called ``read`` or ``edit`` keeps its name.

    Example::

        >>> canonical_name("edit")
        'file_edit'
    """
    for entry in (agent or {}).get("extra_tools") or []:
        if entry["schema"]["function"]["name"] == name:
            return name
    return TOOL_ALIASES.get(name, name)


def _extra_entries(agent, denied):
    """Return the extra tool entries ``agent`` may use.

    ``agent["extra_tools"]`` holds ``{"schema", "run", "mutating", "parallel"}``
    dicts handed in through the session's ``extras`` seam. A read-only mode
    (non-empty ``denied``) drops every mutating entry, and read-capability
    clones get none.
    """
    if agent["capability"] == "read":
        return []
    out = []
    for entry in agent.get("extra_tools") or []:
        name = entry["schema"]["function"]["name"]
        if name in denied or (denied and entry.get("mutating")):
            continue
        out.append(entry)
    return out


# Names other agent systems give these tools, so an imported agent file still works.
_AGENT_TOOL_NAMES = {
    "read": ("file_read",),
    "bash": ("shell", "job"),
    "grep": ("file_search",),
    "glob": ("file_search",),
    "search": ("file_search",),
    "edit": ("file_edit",),
    "write": ("file_write",),
    "task": ("delegate",),
}


def allowed_tool_names(listed):
    """Return the kernel and extra tool names an agent definition's ``tools`` list allows.

    Example::

        >>> sorted(allowed_tool_names(["Read", "Grep"]))
        ['file_read', 'file_search']
    """
    out = set()
    for raw in listed:
        name = str(raw).strip()
        out.update(_AGENT_TOOL_NAMES.get(name.lower(), (name,)))
    return out


def _with_agent_choice(schema, names):
    """Return the ``delegate`` schema with an ``agent`` argument listing the custom agents."""
    schema = json.loads(json.dumps(schema))
    schema["function"]["parameters"]["properties"]["agent"] = {
        "type": "string",
        "enum": list(names),
        "description": "Optional custom agent to run this slice.",
    }
    return schema


def tool_schemas(agent, denied=()):
    """Return the tool declarations ``agent`` may use: kernel tools in order, then extras.

    Full-capability agents get all seven kernel tools. Read-capability clones
    (the neo-01a path, when ``neo_force_clones`` is off) get the two read tools
    only. ``delegate`` stays on depth 0 and, when clones are full agents, on
    depth 1. Depth 2 is the leaf and never sees ``delegate``. The session
    mode's denied tools are removed so the model never sees a tool it cannot
    use. ``denied`` and ``allowed_tools`` always use kernel names; the names
    shown to the model follow the agent's frame.
    """
    frame = agent.get("frame") or "delegate_first"
    if agent["capability"] == "read":
        names = list(READ_TOOLS)
    elif frame == "classic":
        names = [TOOL_ALIASES.get(name, name) for name in CLASSIC_ORDER]
    elif frame == "lean":
        # Spark shows the six tools and does not offer delegate unless asked later.
        names = [TOOL_ALIASES.get(name, name) for name in ("read", "search", "edit", "write", "shell", "job")]
    elif frame == "conductor":
        names = list(TOOL_ORDER)
    else:
        names = list(TOOL_ORDER)
    force = bool(agent.get("force_clones", True))
    leaf_depth = 2 if force else 1
    if agent["depth"] >= leaf_depth and "delegate" in names:
        names.remove("delegate")
    out = []
    for name in names:
        if name not in denied:
            out.append(_presented(SCHEMAS[name], frame))
    out.extend(entry["schema"] for entry in _extra_entries(agent, denied))
    if agent.get("agent_names"):
        out = [
            _with_agent_choice(schema, agent["agent_names"]) if schema["function"]["name"] == "delegate" else schema
            for schema in out
        ]
    allowed = agent.get("allowed_tools")
    if allowed is not None:
        shown = set(shown_name(name, frame) for name in allowed)
        out = [schema for schema in out if schema["function"]["name"] in shown]
    return out


def _presented(schema, frame):
    """Return ``schema`` with the name and description the ``frame`` shows the model."""
    kernel = schema["function"]["name"]
    shown = shown_name(kernel, frame)
    description = schema["function"]["description"]
    if frame in ("classic", "lean"):
        description = CLASSIC_DESCRIPTIONS.get(kernel, description)
    if shown == kernel and description == schema["function"]["description"]:
        return schema
    shown_schema = json.loads(json.dumps(schema))
    shown_schema["function"]["name"] = shown
    shown_schema["function"]["description"] = description
    return shown_schema

def _outcome(text, is_error=False, error_code="", exit_code=None, job_id=""):
    """Return a tool outcome dict."""
    return {
        "text": text,
        "is_error": bool(is_error),
        "error_code": error_code,
        "exit_code": exit_code,
        "job_id": job_id,
    }

def run_tool(ctx, name, args):
    """Run one tool call and return its outcome dict (never raises).

    Denied, unknown, and malformed calls come back as error outcomes the model
    can read and correct.
    """
    name = canonical_name(name, ctx["agent"])
    denied = ctx.get("denied") or ()
    frame = ctx["agent"].get("frame") or "delegate_first"
    allowed = []
    for schema in tool_schemas(ctx["agent"], denied):
        allowed.append(schema["function"]["name"])
    # The schemas carry the names this frame shows; the call was mapped to its kernel name.
    if shown_name(name, frame) not in allowed:
        if name in TOOL_ORDER:
            return _outcome("Tool %r is not available to you here." % shown_name(name, frame), True, "denied_by_mode")
        return _outcome("Unknown tool %r. Available: %s." % (name, ", ".join(allowed)), True, "unknown_tool")
    args = dict(args or {})
    allowed = ctx["agent"].get("allowed_tools")
    if allowed is not None and name not in allowed:
        return _outcome("%s is not one of this agent's tools." % name, True, "tool_not_allowed")
    before = ctx.get("before_tool")
    # The session may refuse a call or rewrite its arguments (masked key references, for one).
    refusal = before(name, args) if before is not None else ""
    if refusal:
        return _outcome(refusal, True, "refused")
    handler = _HANDLERS.get(name)
    if handler is None:
        for entry in _extra_entries(ctx["agent"], denied):
            if entry["schema"]["function"]["name"] == name:
                handler = entry["run"]
    try:
        outcome = handler(ctx, args)
    except PolicyError as exc:
        outcome = _outcome(str(exc), True, "path_denied")
    except (TypeError, ValueError, KeyError) as exc:
        outcome = _outcome("Bad arguments for %s: %s" % (name, exc), True, "bad_args")
    except OSError as exc:
        outcome = _outcome("%s failed: %s" % (name, exc), True, "os_error")
    except Exception as exc:  # an extra or custom tool must never end the turn
        outcome = _outcome("%s failed: %s: %s" % (name, type(exc).__name__, exc), True, "tool_error")
    redact = ctx.get("redact")
    if redact is not None:
        outcome["text"] = redact(outcome["text"])
    return outcome

# ---------------------------------------------------------------------- read

# Shell commands that only show a file. With ``ledger_shell_reads`` on, a file
# one of these prints is recorded as read.
_SHELL_READERS = ("cat", "head", "tail", "nl", "less", "more")
_SHELL_SPLIT = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")


def shell_read_labels(command, cwd):
    """Return workspace files a shell command plainly prints, as relative labels.

    Only simple commands count: ``cat``, ``head``, ``tail``, ``nl``, ``less``,
    ``more``, and ``sed -n``, in any segment of a ``&&``, ``;``, or pipe chain,
    with no redirection that writes. Anything else is ignored, so the ledger
    never claims a read that did not happen.

    Example::

        >>> shell_read_labels("sed -n 1,40p pkg/a.py && cat TASK.md", cwd)  # doctest: +SKIP
        ['pkg/a.py', 'TASK.md']
    """
    labels = []
    for segment in _SHELL_SPLIT.split(str(command or "")):
        words = segment.strip().split()
        if not words or ">" in segment:
            continue
        head = os.path.basename(words[0])
        if head == "sed":
            if "-n" not in words[1:3]:
                continue
        elif head not in _SHELL_READERS:
            continue
        for word in words[1:]:
            word = word.strip("'\"")
            if word.startswith("-") or word.isdigit():
                continue
            full = word if os.path.isabs(word) else os.path.join(cwd, word)
            if not os.path.isfile(full):
                continue
            label = os.path.relpath(os.path.realpath(full), os.path.realpath(cwd))
            if not label.startswith("..") and label not in labels:
                labels.append(label)
    return labels


def _overwrite_refusal(ctx, full, label):
    """Return why this write must wait for a read, or ``""``.

    With ``read_before_overwrite`` on, the first write that would replace an
    existing file the agent has not read, edited, or written is refused once.
    The refusal is recorded, so a model that means it can repeat the write.
    """
    if not ctx["policy"].get("read_before_overwrite") or not os.path.isfile(full):
        return ""
    agent = ctx["agent"]
    ledger = agent["ledger"]
    if label in ledger["files_read"] or label in ledger["files_changed"]:
        return ""
    warned = agent.setdefault("overwrite_warned", [])
    if label in warned:
        return ""
    warned.append(label)
    reader = shown_name("file_read", agent.get("frame") or "delegate_first")
    return "%s already exists and you have not read it. Read it with %s first, or repeat this write to replace it unread." % (label, reader)


def _note_read(ctx, label):
    """Record a file read in the calling agent's ledger (clone receipts list them)."""
    files = ctx["agent"]["ledger"]["files_read"]
    if label not in files:
        files.append(label)

def tool_read(ctx, args):
    """Return numbered lines of a file, or a directory listing."""
    alias = ctx.get("read_alias")
    full = alias(str(args.get("path") or "")) if alias is not None else ""
    if full:
        label = str(args["path"])
    else:
        full, label = resolve_path(ctx["policy"], ctx["cwd"], args.get("path"))
    if os.path.isdir(full):
        return _outcome(_list_dir(full, label))
    if not os.path.isfile(full):
        return _outcome("No such file: %s" % label, True, "not_found")
    with open(full, "rb") as handle:
        data = handle.read()
    if b"\0" in data[:8192]:
        return _outcome("%s is a binary file (%d bytes)." % (label, len(data)))
    lines = data.decode("utf-8", "replace").splitlines()
    start = max(1, int(args.get("start") or 1))
    limit = max(1, int(args.get("limit") or READ_DEFAULT_LIMIT))
    chunk = lines[start - 1:start - 1 + limit]
    out = []
    used = 0
    shown_end = start - 1
    for offset, line in enumerate(chunk):
        if len(line) > LINE_MAX_CHARS:
            line = line[:LINE_MAX_CHARS] + " [line truncated]"
        rendered = "%6d\t%s" % (start + offset, line)
        used += len(rendered) + 1
        if used > READ_MAX_CHARS:
            break
        out.append(rendered)
        shown_end = start + offset
    _note_read(ctx, label)
    if not lines:
        return _outcome("%s is empty." % label)
    if shown_end < len(lines) or start > 1:
        out.append("[%s: lines %d-%d of %d; continue with start=%d]" % (label, start, shown_end, len(lines), shown_end + 1))
    after = ctx.get("after_read")
    extra = after(ctx["agent"]["id"], label) if after is not None else ""
    if extra:
        out.append(extra)
    return _outcome("\n".join(out))

def _list_dir(full, label):
    """Return a directory listing with ``/`` on subdirectories."""
    names = sorted(os.listdir(full))
    rows = []
    for name in names[:LISTING_MAX]:
        if os.path.isdir(os.path.join(full, name)):
            rows.append(name + "/")
        else:
            rows.append(name)
    if len(names) > LISTING_MAX:
        rows.append("[%d more entries]" % (len(names) - LISTING_MAX))
    return "%s/ (%d entries)\n%s" % (label.rstrip("/"), len(names), "\n".join(rows))

# ---------------------------------------------------------------------- search

def tool_search(ctx, args):
    """Search file contents with ripgrep, or a pure-Python walk when ripgrep is absent."""
    pattern = str(args.get("pattern") or "")
    full, label = resolve_path(ctx["policy"], ctx["cwd"], args.get("path") or ".")
    glob = str(args.get("glob") or "")
    if not pattern:
        return _search_without_pattern(ctx, full, label, glob)
    literal = not any(char in _REGEX_CHARS for char in pattern)
    files_only = bool(args.get("files_only"))
    hits, relaxed = _search_hits(full, pattern, literal, glob)
    outcome = _render_hits(ctx, hits, pattern, label, files_only)
    if relaxed:
        outcome["text"] = "[pattern was not a valid regular expression; matched as plain text]\n" + outcome["text"]
        outcome["repair"] = "regex_literal"
    return outcome

def _search_without_pattern(ctx, full, label, glob):
    """List what a search with no pattern was asking for: files matching ``glob``, or the directory.

    One model sent this call hundreds of times and got an instruction back each
    time. The intent is never ambiguous, so the harness does it.
    """
    if os.path.isfile(full):
        frame = ctx["agent"].get("frame") or "delegate_first"
        return _outcome("%s is a file. Use %s to see it, or give %s a pattern." % (label, shown_name("file_read", frame), shown_name("file_search", frame)))
    if not os.path.isdir(full):
        return _outcome("No such file or directory: %s" % label, True, "not_found")
    if glob:
        outcome = _outcome(_list_matching(full, label, glob, os.path.realpath(ctx["cwd"])))
    else:
        outcome = _outcome(_list_dir(full, label))
    outcome["repair"] = "search_listed"
    return outcome

def _list_matching(full, label, glob, root):
    """Return up to ``LISTING_MAX`` workspace-relative file paths under ``full`` that match ``glob``."""
    import fnmatch

    # ``**/*.py`` and ``src/*.py`` both reduce to a name pattern here; a path pattern is tried as given too.
    name_pattern = glob.split("/")[-1] or "*"
    found = []
    for folder, dirs, names in os.walk(full):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            shown = _display(os.path.join(folder, name), root)
            by_name = "/" not in glob or "**" in glob
            if fnmatch.fnmatch(shown, glob) or (by_name and fnmatch.fnmatch(name, name_pattern)):
                found.append(shown)
            if len(found) > LISTING_MAX:
                return "\n".join(found[:LISTING_MAX]) + "\n[more than %d files match; narrow path or glob]" % LISTING_MAX
    if not found:
        return "No files match %r in %s." % (glob, label)
    return "\n".join(found)

def _search_hits(full, pattern, literal, glob):
    """Return ``(hits, relaxed)``; ``relaxed`` is True when a bad regex was matched as plain text."""
    relaxed = False
    try:
        hits = _rg_hits(full, pattern, literal, glob)
    except ValueError:
        if literal:
            raise
        # A real search failure fails again here and reaches the model as before.
        hits = _rg_hits(full, pattern, True, glob)
        relaxed = True
    if hits is None:
        try:
            hits = _walk_hits(full, pattern, literal, glob)
        except re.error:
            hits = _walk_hits(full, pattern, True, glob)
            relaxed = True
    return hits, relaxed

def _render_hits(ctx, hits, pattern, label, files_only):
    """Return the search outcome for a list of hits: lines, or per-file counts when there are many."""
    root = os.path.realpath(ctx["cwd"])
    rows = []
    for path, line_no, text in hits:
        rows.append((_display(path, root), line_no, text))
    if not rows:
        where = "the workspace" if label == "." else label
        return _outcome("No matches for %r in %s." % (pattern, where))
    files = []
    counts = {}
    for path, _, _ in rows:
        if path not in counts:
            files.append(path)
            counts[path] = 0
        counts[path] += 1
    if files_only:
        return _outcome(_cap("\n".join(files), SEARCH_MAX_CHARS))
    if len(rows) > SEARCH_DETAIL_HITS and (len(files) > SEARCH_DETAIL_FILES or len(rows) > SEARCH_MAX_LINES):
        ranked = sorted(files, key=lambda p: (-counts[p], p))
        lines = ["%d matches in %d files (narrow with path or glob to see lines):" % (len(rows), len(files))]
        for path in ranked[:60]:
            lines.append("%5d  %s" % (counts[path], path))
        return _outcome("\n".join(lines))
    lines = []
    for path, line_no, text in rows:
        lines.append("%s:%d: %s" % (path, line_no, text[:300]))
    return _outcome(_cap("\n".join(lines), SEARCH_MAX_CHARS))

def _display(path, root):
    """Return ``path`` relative to the workspace when inside it."""
    real = os.path.realpath(path)
    if real == root:
        return "."
    if real.startswith(root + os.sep):
        return os.path.relpath(real, root)
    return real

def _rg_hits(full, pattern, literal, glob):
    """Return ``[(path, line, text)]`` from ripgrep, or ``None`` when ripgrep is unavailable."""
    binary = shutil.which("rg")
    if not binary:
        return None
    cmd = [binary, "--no-heading", "--line-number", "--color", "never", "--max-count", "500", "--max-columns", "400"]
    if literal:
        cmd.append("--fixed-strings")
    if glob:
        cmd.extend(["--glob", glob])
    # ``**/*`` makes ripgrep walk ``.git``. Exclude SKIP_DIRS last so they win.
    for skip in SKIP_DIRS:
        cmd.extend(["--glob", "!%s" % skip, "--glob", "!%s/**" % skip, "--glob", "!**/%s/**" % skip])
    cmd.extend(["--", pattern, full])
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode not in (0, 1):
        raise ValueError(proc.stderr.decode("utf-8", "replace").strip()[:300] or "search failed")
    hits = []
    single_file = os.path.isfile(full)
    for raw in proc.stdout.decode("utf-8", "replace").splitlines():
        if single_file:
            line_no, _, text = raw.partition(":")
            path = full
        else:
            path, _, rest = raw.partition(":")
            line_no, _, text = rest.partition(":")
        if line_no.isdigit():
            hits.append((path, int(line_no), text.strip()))
    return hits

def _walk_hits(full, pattern, literal, glob):
    """Return ``[(path, line, text)]`` by walking files in Python (ripgrep fallback)."""
    import fnmatch

    if literal:
        matcher = re.compile(re.escape(pattern))
    else:
        matcher = re.compile(pattern)
    paths = []
    if os.path.isfile(full):
        paths.append(full)
    else:
        for root, dirs, names in os.walk(full):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in names:
                if glob and not fnmatch.fnmatch(name, glob):
                    continue
                paths.append(os.path.join(root, name))
    hits = []
    for path in sorted(paths):
        try:
            if os.path.getsize(path) > 2 * 1024 * 1024:
                continue
            with open(path, "rb") as handle:
                data = handle.read()
        except OSError:
            continue
        if b"\0" in data[:8192]:
            continue
        for index, line in enumerate(data.decode("utf-8", "replace").splitlines()):
            if matcher.search(line):
                hits.append((path, index + 1, line.strip()))
    return hits

def _cap(text, limit):
    """Return ``text`` cut to ``limit`` characters with a marker."""
    if len(text) <= limit:
        return text
    return text[:limit] + "\n[output truncated at %d chars]" % limit

# ---------------------------------------------------------------------- edit and write

def _check_writable(ctx, label):
    """Raise ``PolicyError`` when ``label`` is a protected baseline test."""
    if label in (ctx.get("protected") or {}):
        raise PolicyError("%s is a protected baseline test and cannot be changed. Fix the code under test instead." % label)
    guard = ctx.get("write_guard")
    refusal = guard(label) if guard is not None else ""
    if refusal:
        raise PolicyError(refusal)

def _note_change(ctx, label):
    """Record a changed file for the turn and in the agent's ledger."""
    ctx["changed"].add(label)
    files = ctx["agent"]["ledger"]["files_changed"]
    if label not in files:
        files.append(label)

def tool_edit(ctx, args):
    """Replace exact text in a file; a miss returns the closest lines so the model can retry."""
    full, label = resolve_path(ctx["policy"], ctx["cwd"], args.get("path"))
    _check_writable(ctx, label)
    old = str(args.get("old") or "")
    new = str(args.get("new") if args.get("new") is not None else "")
    expected = int(args.get("count") if args.get("count") is not None else 1)
    writer = shown_name("file_write", ctx["agent"].get("frame") or "delegate_first")
    if not old:
        raise ValueError("old must not be empty (use %s to create a file)" % writer)
    if not os.path.isfile(full):
        return _outcome("No such file: %s (use %s to create it)." % (label, writer), True, "not_found")
    with open(full, "r", encoding="utf-8", errors="replace", newline="") as handle:
        text = handle.read()
    found = text.count(old)
    if found == 0:
        return _outcome(_miss_hint(text, old, label), True, "no_match")
    if expected and found != expected:
        message = "%s: 'old' occurs %d times, expected %d. Add surrounding lines to make it unique, or set count=%d."
        return _outcome(message % (label, found, expected, found), True, "ambiguous_match")
    updated = text.replace(old, new)
    with open(full, "w", encoding="utf-8", newline="") as handle:
        handle.write(updated)
    _note_change(ctx, label)
    first_line = text[:text.index(old)].count("\n") + 1
    snippet = updated.splitlines()[max(0, first_line - 3):first_line + new.count("\n") + 3]
    rendered = []
    for offset, line in enumerate(snippet):
        rendered.append("%6d\t%s" % (max(1, first_line - 2) + offset, line[:LINE_MAX_CHARS]))
    head = "Edited %s (%d replacement%s, first at line %d):" % (label, found, "" if found == 1 else "s", first_line)
    return _outcome(head + "\n" + "\n".join(rendered))

def _miss_hint(text, old, label):
    """Return a no-match message with the file lines closest to the first line of ``old``."""
    lines = text.splitlines()
    probe = ""
    for line in old.splitlines():
        if line.strip():
            probe = line.strip()
            break
    stripped = [line.strip() for line in lines]
    close = difflib.get_close_matches(probe, stripped, n=3, cutoff=0.5)
    out = ["%s: 'old' text not found." % label]
    if close:
        out.append("Closest lines in the file:")
        for candidate in close:
            index = stripped.index(candidate)
            out.append("%6d\t%s" % (index + 1, lines[index]))
        out.append("Read the surrounding lines and retry with the exact text.")
    return "\n".join(out)

def tool_write(ctx, args):
    """Create or overwrite a whole file."""
    full, label = resolve_path(ctx["policy"], ctx["cwd"], args.get("path"))
    _check_writable(ctx, label)
    content = args.get("content")
    if content is None:
        raise ValueError("content is required")
    refusal = _overwrite_refusal(ctx, full, label)
    if refusal:
        return _outcome(refusal, True, "unread_overwrite")
    parent = os.path.dirname(full)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(full, "w", encoding="utf-8", newline="") as handle:
        handle.write(str(content))
    _note_change(ctx, label)
    return _outcome("Wrote %s (%d lines)." % (label, str(content).count("\n") + 1))

# ---------------------------------------------------------------------- shell and job

def strip_leading_cd(command, cwd):
    """Drop a leading ``cd <workspace> &&`` (commands already run in the workspace).

    Example::

        >>> strip_leading_cd("cd /w && pytest -q", "/w")
        'pytest -q'
        >>> strip_leading_cd("cd sub && make", "/w")
        'cd sub && make'
    """
    match = _LEADING_CD.match(command)
    if not match:
        return command
    target = match.group(1).strip("\"'")
    target = os.path.expanduser(target)
    if not os.path.isabs(target):
        target = os.path.join(cwd, target)
    if os.path.realpath(target) != os.path.realpath(cwd):
        return command
    return command[match.end():]

def _eval_deletes_solution(command):
    """Return True when an eval shell command would remove the artifact ``solution.py``.

    ``test_solution.py`` is a different file and may be removed.
    """
    text = " ".join(str(command or "").split())
    if not re.search(r"(^|[\s/'\"])solution\.py($|[\s'\"])", text):
        return False
    padded = " " + text + " "
    return " rm " in padded or text.startswith("rm ") or " rm\t" in text

def tool_shell(ctx, args):
    """Run a command; return its result, or its job handle when it outlives the wait."""
    command = str(args.get("command") or "").strip()
    if not command:
        raise ValueError("command is required")
    command = strip_leading_cd(command, ctx["cwd"])
    if ctx["policy"]["confine_to_workspace"]:
        escaped = eval_shell_escape(command, ctx["cwd"])
        if escaped:
            return _outcome(
                "Refused: %s is outside the workspace. Use a relative path, or $TMPDIR for scratch files." % escaped,
                True,
                "path_denied",
            )
    if ctx["policy"]["name"] == "eval" and _eval_deletes_solution(command):
        return _outcome(
            "Refused: this eval session may not delete solution.py. Edit or rewrite it instead.",
            True,
            "protected_artifact",
        )
    wait_s = args.get("wait_s")
    policy = ctx.get("policy") or {}
    default_wait = policy.get("shell_default_wait_s", SHELL_DEFAULT_WAIT_S)
    wait_cap = policy.get("shell_wait_cap_s", WAIT_CAP_S)
    if wait_s is None:
        wait_s = default_wait
    wait_s = min(wait_cap, max(0, int(wait_s)))
    owner = ctx["agent"]["id"]
    ctx["agent"]["ledger"]["commands"].append(command)
    if ctx["policy"].get("ledger_shell_reads"):
        # A file printed by the shell counts as read, so the ledger-keyed rules see it.
        for label in shell_read_labels(command, ctx["cwd"]):
            _note_read(ctx, label)
    job = ctx["jobs"].start_shell(owner, command, ctx["cwd"], ctx["env"])
    job = ctx["jobs"].wait(job["job_id"], wait_s, ctx.get("cancel"))
    if job["status"] == "running":
        job["backgrounded"] = True
        text = (
            "Still running after %ds; it continues as job %s (latest output: %s). "
            "You will get a notice when it finishes. Keep working, or call job(id=%r, wait_s=60)."
        ) % (wait_s, job["job_id"], job["latest"] or "none yet", job["job_id"])
        return _outcome(text, job_id=job["job_id"])
    job["delivered"] = True
    return _finished_shell_outcome(ctx, job)

def _finished_shell_outcome(ctx, job):
    """Return the outcome for a finished shell job: status line plus output."""
    output = ctx["jobs"].output_text(job["job_id"])
    status = "exit %s in %.1fs" % (job["exit_code"], job["elapsed_s"])
    if job["status"] in ("killed", "stopped"):
        status = "%s (%s) after %.1fs" % (job["status"], job["reason"], job["elapsed_s"])
    text = "[%s] %s\n%s" % (job["job_id"], status, output.rstrip() or "(no output)")
    failed = job["status"] != "done"
    code = ""
    if job["status"] == "failed":
        code = "nonzero_exit"
    elif failed:
        code = job["status"]
    return _outcome(text, failed, code, job["exit_code"], job["job_id"])

def describe_job(job):
    """Return one status line for a job (used by the job tool and the status render)."""
    subject = str(job["subject"]).replace("\n", " ")
    if len(subject) > 80:
        subject = subject[:77] + "..."
    line = "%-4s %-5s %-8s %6.1fs  %s" % (job["job_id"], job["kind"], job["status"], job["elapsed_s"], subject)
    if job["latest"] and job["status"] == "running":
        line += "  | " + job["latest"][:80]
    return line

def receipt_text(job):
    """Return the model-facing text of a finished clone job's receipt."""
    receipt = job.get("receipt") or {}
    files = ", ".join(receipt.get("files_read") or []) or "none"
    changed = ", ".join(receipt.get("files_changed") or []) or "none"
    cost = receipt.get("cost") or {}
    return "[clone %s %s, %.0fs, %d calls, $%.4f]\nGoal: %s\n%s\nFiles read: %s\nFiles changed: %s" % (
        job["job_id"],
        job["status"],
        float(cost.get("seconds") or 0.0),
        int(cost.get("calls") or 0),
        float(cost.get("usd") or 0.0),
        job["subject"],
        str(receipt.get("outcome") or "").strip() or "(no outcome)",
        files,
        changed,
    )

def tool_job(ctx, args):
    """List, wait on, or stop the caller's jobs."""
    jobs = ctx["jobs"]
    owner = ctx["agent"]["id"]
    job_id = str(args.get("id") or "").strip()
    # Models sometimes pass the JSON null through as the string "None".
    if job_id.lower() in ("none", "null"):
        job_id = ""
    if not job_id:
        mine = jobs.list(owner=owner)
        if not mine:
            return _outcome("You have no jobs.")
        return _outcome("\n".join(describe_job(job) for job in mine))
    job = jobs.get(job_id)
    if job is None or job["owner"] != owner:
        return _outcome("No job %r of yours." % job_id, True, "not_found")
    if args.get("stop"):
        job = jobs.stop(job_id)
    else:
        wait_s = min(WAIT_CAP_S, max(0, int(args.get("wait_s") or 0)))
        job = jobs.wait(job_id, wait_s, ctx.get("cancel"))
    if job["status"] == "running":
        return _outcome(describe_job(job), job_id=job_id)
    job["delivered"] = True
    if job["kind"] == "agent":
        return _outcome(receipt_text(job), job_id=job_id)
    return _finished_shell_outcome(ctx, job)

def tool_delegate(ctx, args):
    """Hand the brief to the session's delegation gate."""
    gate = ctx.get("delegate")
    if gate is None:
        return _outcome("Delegation is not available here.", True, "denied_by_mode")
    return gate(args)

_HANDLERS = {
    "file_read": tool_read,
    "file_search": tool_search,
    "file_edit": tool_edit,
    "file_write": tool_write,
    "shell": tool_shell,
    "job": tool_job,
    "delegate": tool_delegate,
}
