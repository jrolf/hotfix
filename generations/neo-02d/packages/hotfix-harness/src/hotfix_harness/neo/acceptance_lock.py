"""Locked definition of done: adopt, author, or skip a check, then run it before ``done``.

NEO-02D adds one switch (``neo_acceptance_lock``, default on). The harness records
an executable check, freezes its files, refuses product writes until a probe exists
on bare local tasks, and runs the locked check on stop. A failing check reopens the
turn at most three times. Turning the switch off restores NEO-02.
"""

import json
import os
import re
import subprocess

from hotfix_harness.neo.graded import _run_visible_check, deliver_graded_tree
from hotfix_harness.neo.policy import BASELINE_MANIFEST, resolve_path

AUTHOR_STEP_BUDGET = 8
MAX_CHECK_REOPENS = 3
PROBE_BASENAME = "neo_acceptance_probe.py"
_SOURCE_SUFFIXES = (".py", ".js", ".ts", ".rs", ".go", ".java", ".cpp", ".c", ".rb")
_SKIP_SOURCE_PREFIXES = ("test_",)
_SHELL_WRITE_RE = re.compile(r"(?:>>?|\btee\b|\bopen\s*\(|\.write\s*\()", re.I)
_SCICODE_CHECK_NAMES = ("run_check.sh", "check.py", "verify.py", "run_check.py")
_SUBSTEP_RE = re.compile(r"def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_CHECK_SCRIPT_RE = re.compile(r"(?:^|[\s;|&])(?:bash|sh)\s+[\w./-]*(?:check|verify)[\w./-]*", re.I)


def acceptance_enabled(policy):
    """Return True when the NEO-02D acceptance-lock switch is on."""
    return bool((policy or {}).get("acceptance_lock", True))


def load_acceptance_state(cwd, policy, config, graded, env=None):
    """Return the per-turn acceptance dict shared by the loop and tools."""
    enabled = acceptance_enabled(policy)
    if not enabled:
        return _empty_state(False)
    shape = _detect_shape(cwd, graded)
    state = _empty_state(True)
    state["shape"] = shape
    if shape == "tbench":
        _adopt_tbench(state, cwd, graded)
    elif shape == "repo_tests":
        _adopt_repo_tests(state, cwd)
    elif shape == "scicode":
        _adopt_scicode(state, cwd)
    elif shape == "local_author":
        _start_local_authoring(state, cwd, policy, env or {})
    else:
        state["enabled"] = False
    if state.get("enabled") and state.get("source"):
        state["review_resolved"] = policy.get("name") == "eval"
    return state


def _empty_state(enabled):
    """Return a fresh acceptance state dict."""
    return {
        "enabled": bool(enabled),
        "shape": "",
        "source": "",
        "check_command": "",
        "lock_paths": [],
        "locked_bytes": {},
        "probe_label": "",
        "authoring": False,
        "author_steps": 0,
        "product_allowed": True,
        "local_label": "",
        "check_ran": False,
        "check_passed": False,
        "check_result": "",
        "reopen_count": 0,
        "emitted": False,
        "review_resolved": True,
        "probe_text": "",
        "scicode_substeps": [],
    }


def _detect_shape(cwd, graded):
    """Return the workspace shape string for adoption."""
    if graded and graded.get("enabled"):
        return "tbench"
    if os.path.isfile(os.path.join(cwd, BASELINE_MANIFEST)):
        data = _load_manifest(cwd)
        if data:
            return "repo_tests"
    if _scicode_workspace(cwd):
        return "scicode"
    label = _local_solution_label(cwd)
    if label:
        return "local_author"
    if _has_visible_tests(cwd):
        return "repo_tests"
    return ""


def _load_manifest(cwd):
    """Return manifest data or ``None`` when the file is missing or invalid."""
    path = os.path.join(cwd, BASELINE_MANIFEST)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            data = json.loads(handle.read() or "{}")
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and data:
        return data
    if isinstance(data, list) and data:
        return {key: True for key in data}
    return None


def _has_visible_tests(cwd):
    """Return True when pytest-style tests exist outside a local-only task."""
    if os.path.isfile(os.path.join(cwd, "TASK.md")) and _local_solution_label(cwd):
        return False
    tests = os.path.join(cwd, "tests")
    if os.path.isdir(tests):
        for name in os.listdir(tests):
            if name.startswith("test_") and name.endswith(".py"):
                return True
    for name in os.listdir(cwd) if os.path.isdir(cwd) else []:
        if name.startswith("test_") and name.endswith(".py"):
            return True
    return False


def _scicode_workspace(cwd):
    """Return True when a SciCode-style check script or TASK chain is present."""
    if not os.path.isfile(os.path.join(cwd, "TASK.md")):
        return False
    if not os.path.isfile(os.path.join(cwd, "solution.py")):
        return False
    for name in _SCICODE_CHECK_NAMES:
        if os.path.isfile(os.path.join(cwd, name)):
            return True
    try:
        with open(os.path.join(cwd, "TASK.md"), "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        text = ""
    return bool(_CHECK_SCRIPT_RE.search(text)) or "substep" in text.lower()


def _local_solution_label(cwd):
    """Return the local solution path, or ``""`` for multi-file repos."""
    if not cwd or not os.path.isfile(os.path.join(cwd, "TASK.md")):
        return ""
    if os.path.isfile(os.path.join(cwd, "solution.py")):
        return "solution.py"
    sources = _source_files(cwd)
    if len(sources) == 1:
        return sources[0]
    if not sources:
        return "solution.py"
    return ""


def _source_files(cwd):
    """Return relative non-test source files under ``cwd``."""
    found = []
    skip = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache"}
    for root, dirs, names in os.walk(cwd):
        dirs[:] = [name for name in dirs if name not in skip]
        for name in names:
            lower = name.lower()
            if not lower.endswith(_SOURCE_SUFFIXES):
                continue
            if lower.startswith(_SKIP_SOURCE_PREFIXES) or lower.endswith("_test.py"):
                continue
            full = os.path.join(root, name)
            found.append(os.path.relpath(full, cwd))
            if len(found) > 1:
                return found
    return found


def _adopt_tbench(state, cwd, graded):
    """Terminal-Bench adopts the visible container check; 01F still delivers."""
    state["source"] = "existing"
    state["check_command"] = "tb_exec_visible_check"
    state["lock_paths"] = []
    state["product_allowed"] = True
    graded["acceptance_tbench"] = True


def _adopt_repo_tests(state, cwd):
    """SWE-style repos adopt baseline tests and a pytest command."""
    data = _load_manifest(cwd)
    paths = []
    if isinstance(data, dict):
        paths = [os.path.normpath(str(key)) for key in data.keys() if str(key) != "command"]
    if not paths:
        paths = _discover_test_paths(cwd)
    if not paths:
        state["enabled"] = False
        return
    command = ""
    if isinstance(data, dict) and data.get("command"):
        command = str(data.get("command"))
    if not command:
        quoted = " ".join(_shell_quote(path) for path in paths)
        command = "python3 -m pytest -q --tb=short %s" % quoted
    state["source"] = "existing"
    state["check_command"] = command
    state["lock_paths"] = list(paths)
    state["product_allowed"] = True
    _snapshot_lock_files(state, cwd)


def _discover_test_paths(cwd):
    """Return pytest file paths when no manifest lists them."""
    found = []
    tests = os.path.join(cwd, "tests")
    if os.path.isdir(tests):
        for name in sorted(os.listdir(tests)):
            if name.startswith("test_") and name.endswith(".py"):
                found.append(os.path.join("tests", name))
    return found


def _adopt_scicode(state, cwd):
    """SciCode adopts the legal check script and substeps named in TASK.md."""
    script = ""
    for name in _SCICODE_CHECK_NAMES:
        if os.path.isfile(os.path.join(cwd, name)):
            script = name
            break
    substeps = _task_substeps(cwd)
    state["scicode_substeps"] = substeps
    if script:
        if script.endswith(".py"):
            command = "python3 %s" % script
        else:
            command = "bash %s" % script
    else:
        command = _scicode_import_probe(substeps)
    state["source"] = "existing"
    state["check_command"] = command
    state["lock_paths"] = [script] if script else []
    state["product_allowed"] = True
    if script:
        _snapshot_lock_files(state, cwd)


def _task_substeps(cwd):
    """Return function names declared in TASK.md as substeps."""
    path = os.path.join(cwd, "TASK.md")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return []
    names = []
    for match in _SUBSTEP_RE.finditer(text):
        name = match.group(1)
        if name not in names and name not in ("task_func",):
            names.append(name)
    return names


def _scicode_import_probe(substeps):
    """Return a minimal import command for SciCode when no script exists."""
    if substeps:
        parts = ["import solution"] + ["getattr(solution, %r)" % name for name in substeps]
        return "python3 -c \"%s\"" % "; ".join(parts)
    return "python3 -c \"import solution\""


def _start_local_authoring(state, cwd, policy, env):
    """Begin the scratch-probe authoring phase before the first product write."""
    state["source"] = ""
    state["authoring"] = True
    state["product_allowed"] = False
    state["local_label"] = _local_solution_label(cwd)
    state["probe_label"] = _probe_label(cwd, env, policy)
    state["check_command"] = ""
    state["lock_paths"] = []
    state["review_resolved"] = policy.get("name") == "eval"


def _probe_label(cwd, env, policy):
    """Return the scratch path for the acceptance probe.

    The probe lives in the trial ``TMPDIR`` when that directory is a private
    scratch root, so it never enters the graded workspace tree. If no private
    scratch exists, fall back to a workspace ``.neo_acceptance/`` folder that
    the lock still keeps out of the product diff by refusing later edits.
    """
    scratch = ""
    if env:
        scratch = str(env.get("TMPDIR") or "")
    if not scratch:
        scratch = os.environ.get("TMPDIR") or ""
    if scratch:
        real_scratch = os.path.realpath(scratch)
        real_cwd = os.path.realpath(cwd)
        if real_scratch != real_cwd and not real_cwd.startswith(real_scratch + os.sep):
            full = os.path.join(real_scratch, PROBE_BASENAME)
            return full
    rel = os.path.join(".neo_acceptance", PROBE_BASENAME)
    full = os.path.join(cwd, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    return rel


def _shell_quote(text):
    """Return a minimal shell-quoted token."""
    token = str(text)
    if re.match(r"^[\w./-]+$", token):
        return token
    return "'" + token.replace("'", "'\\''") + "'"


def _snapshot_lock_files(state, cwd):
    """Read lock paths into ``locked_bytes`` for later protection."""
    locked = {}
    for label in state.get("lock_paths") or []:
        full = os.path.join(cwd, label)
        if os.path.isfile(full):
            with open(full, "rb") as handle:
                locked[label] = handle.read()
    state["locked_bytes"] = locked


def merge_protected(protected, state):
    """Add acceptance lock bytes to the baseline protected map."""
    if not state or not state.get("enabled"):
        return protected
    merged = dict(protected or {})
    for label, data in (state.get("locked_bytes") or {}).items():
        merged[label] = data
    probe = state.get("probe_label") or ""
    if probe and probe in (state.get("locked_bytes") or {}):
        merged[probe] = state["locked_bytes"][probe]
    return merged


def is_locked_label(state, label):
    """Return True when ``label`` may not be edited or shell-written."""
    if not state or not state.get("enabled"):
        return False
    norm = os.path.normpath(str(label or ""))
    for path in state.get("lock_paths") or []:
        if norm == os.path.normpath(path):
            return True
    probe = state.get("probe_label") or ""
    if probe and state.get("source") in ("authored", "existing", "skipped"):
        probe_norm = probe if os.path.isabs(probe) else os.path.normpath(probe)
        if norm == probe_norm or norm == os.path.normpath(probe):
            return True
    return False


def shell_targets_locked(ctx, command):
    """Return True when a shell command would write a locked path."""
    state = (ctx or {}).get("acceptance") or {}
    if not state.get("enabled"):
        return False
    text = str(command or "")
    if not _SHELL_WRITE_RE.search(text):
        return False
    cwd = ctx.get("cwd") or ""
    for label in list(state.get("lock_paths") or []) + [state.get("probe_label") or ""]:
        if not label:
            continue
        if label in text or os.path.basename(label) in text:
            return True
        full = label if os.path.isabs(label) else os.path.join(cwd, label)
        if full in text:
            return True
    return False


def intercept_tool(ctx, name, args):
    """Refuse mutating tools that break authoring or locked acceptance files."""
    state = (ctx or {}).get("acceptance") or {}
    if not state.get("enabled"):
        return None
    agent = (ctx or {}).get("agent") or {}
    if agent.get("depth", 0) > 0:
        return None
    if not state.get("review_resolved") and state.get("source"):
        return _outcome_review_wait(state)
    if state.get("authoring") and not state.get("product_allowed"):
        blocked = _intercept_authoring(ctx, name, args or {})
        if blocked is not None:
            return blocked
    label = _tool_label(ctx, name, args or {})
    if label and is_locked_label(state, label):
        return {
            "text": "%s is part of the locked definition of done and cannot be changed." % label,
            "is_error": True,
            "error_code": "acceptance_locked",
            "exit_code": None,
            "job_id": "",
        }
    if name == "shell" and shell_targets_locked(ctx, (args or {}).get("command")):
        return {
            "text": "Shell cannot modify a locked acceptance file.",
            "is_error": True,
            "error_code": "acceptance_locked",
            "exit_code": None,
            "job_id": "",
        }
    return None


def _outcome_review_wait(state):
    """Return the interactive review notice before product work may begin."""
    lines = [
        "Acceptance lock: review the definition of done before changing product files.",
        "Check command: %s" % (state.get("check_command") or "(pending)"),
        "Locked paths: %s" % ", ".join(state.get("lock_paths") or []) or "(none)",
        "Reply accept, correct, or skip in one message.",
    ]
    if state.get("probe_text"):
        lines.append("Probe:\n%s" % state["probe_text"][:1200])
    return {
        "text": "\n".join(lines),
        "is_error": True,
        "error_code": "acceptance_review_required",
        "exit_code": None,
        "job_id": "",
    }


def _intercept_authoring(ctx, name, args):
    """Refuse product writes during the scratch-probe authoring phase."""
    state = ctx.get("acceptance") or {}
    label = _tool_label(ctx, name, args)
    solution = state.get("local_label") or ""
    probe = state.get("probe_label") or ""
    if name in ("write", "edit") and label == solution:
        return {
            "text": (
                "Acceptance authoring is not finished. Write the scratch probe at %s first, "
                "or the harness will skip authoring after the step budget."
            )
            % (probe or PROBE_BASENAME),
            "is_error": True,
            "error_code": "acceptance_authoring_required",
            "exit_code": None,
            "job_id": "",
        }
    if name in ("write", "edit") and label and label != probe and not _is_probe_label(label, probe):
        if label != solution:
            return None
    if name == "shell" and solution and solution in str(args.get("command") or ""):
        if _SHELL_WRITE_RE.search(str(args.get("command") or "")):
            return {
                "text": "Do not modify %s during acceptance authoring." % solution,
                "is_error": True,
                "error_code": "acceptance_authoring_required",
                "exit_code": None,
                "job_id": "",
            }
    return None


def _is_probe_label(label, probe):
    """Return True when ``label`` points at the scratch probe."""
    if not probe:
        return False
    return os.path.normpath(label) == os.path.normpath(probe)


def _tool_label(ctx, name, args):
    """Return the workspace label for a mutating tool, or ``""``."""
    if name not in ("write", "edit"):
        return ""
    try:
        _full, label = resolve_path(ctx["policy"], ctx["cwd"], args.get("path"))
    except Exception:
        return ""
    return label


def note_owner_step(state):
    """Count an owner step while acceptance authoring is active."""
    if not state or not state.get("authoring"):
        return
    state["author_steps"] = int(state.get("author_steps") or 0) + 1
    if state["author_steps"] >= AUTHOR_STEP_BUDGET and not state.get("source"):
        _skip_authoring(state)


def note_tool_result(ctx, name, args, outcome):
    """Lock a scratch probe after a successful write and baseline run."""
    state = (ctx or {}).get("acceptance") or {}
    if not state.get("enabled") or not state.get("authoring"):
        return
    if outcome and outcome.get("is_error"):
        return
    if name not in ("write", "edit"):
        return
    label = _tool_label(ctx, name, args or {})
    probe = state.get("probe_label") or ""
    if not probe or not _is_probe_label(label, probe):
        return
    cwd = ctx.get("cwd") or ""
    full = label if os.path.isabs(label) else os.path.join(cwd, label)
    try:
        with open(full, "r", encoding="utf-8", errors="replace") as handle:
            state["probe_text"] = handle.read()
    except OSError:
        state["probe_text"] = ""
    run = _run_probe_once(cwd, full)
    state["check_result"] = run["result"]
    if run["exit_code"] not in (0, None):
        state["probe_runnable"] = True
    else:
        state["probe_runnable"] = True
    _lock_authored_probe(state, cwd, full, run)
    emit = ctx.get("emit")
    if emit is not None and state.get("source") == "authored":
        state["emitted"] = True
        emit(acceptance_event(state))


def _run_probe_once(cwd, probe_path):
    """Run the scratch probe once against the starter tree."""
    command = "python3 %s" % _shell_quote(probe_path)
    try:
        proc = subprocess.run(
            ["/bin/bash", "-o", "pipefail", "-c", command],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"exit_code": 127, "result": str(exc)}
    output = (proc.stdout or "") + (proc.stderr or "")
    return {"exit_code": proc.returncode, "result": output[:2000]}


def _lock_authored_probe(state, cwd, full, run):
    """Freeze the probe, set command, and end authoring."""
    label = state.get("probe_label") or ""
    rel = label
    if os.path.isabs(full):
        rel = full
    try:
        with open(full, "rb") as handle:
            data = handle.read()
    except OSError:
        return
    state["locked_bytes"] = {rel: data}
    state["lock_paths"] = [rel]
    state["check_command"] = "python3 %s" % _shell_quote(rel if not os.path.isabs(rel) else full)
    state["source"] = "authored"
    state["authoring"] = False
    state["product_allowed"] = True
    state["check_result"] = run.get("result") or ""
    state["baseline_probe_exit"] = run.get("exit_code")


def _skip_authoring(state):
    """Fall back to the cheapest check when authoring did not produce a probe."""
    label = state.get("local_label") or "solution.py"
    state["source"] = "skipped"
    state["check_command"] = "python3 -c \"import %s\"" % os.path.splitext(os.path.basename(label))[0]
    state["authoring"] = False
    state["product_allowed"] = True
    state["lock_paths"] = []


def emit_after_skip(rt):
    """Emit the lock event when authoring skipped to the import fallback."""
    state = (rt or {}).get("acceptance") or {}
    if state.get("source") == "skipped" and not state.get("emitted"):
        maybe_emit_lock(rt)


def note_review_text(state, text):
    """Resolve interactive review from one person message."""
    if not state or not state.get("enabled") or state.get("review_resolved"):
        return False
    if state.get("source") not in ("existing", "authored", "skipped"):
        return False
    blob = str(text or "").strip().lower()
    if not blob:
        return False
    if blob.startswith("skip"):
        state["review_resolved"] = True
        if state.get("source") == "authored" and state.get("authoring"):
            _skip_authoring(state)
        return True
    if blob.startswith("accept"):
        state["review_resolved"] = True
        return True
    if blob.startswith("correct"):
        state["review_resolved"] = True
        state["lock_paths"] = []
        state["locked_bytes"] = {}
        if state.get("shape") == "local_author":
            state["authoring"] = True
            state["product_allowed"] = False
            state["source"] = ""
        return True
    return False


def acceptance_event(state):
    """Return the ``hotfix_neo_acceptance_lock`` record."""
    return {
        "type": "hotfix_neo_acceptance_lock",
        "source": state.get("source") or "",
        "check_command": state.get("check_command") or "",
        "lock_paths": list(state.get("lock_paths") or []),
        "probe_text": state.get("probe_text") or "",
        "check_ran": bool(state.get("check_ran")),
        "check_passed": bool(state.get("check_passed")),
        "check_result": state.get("check_result") or "",
        "reopen_count": int(state.get("reopen_count") or 0),
    }


def maybe_emit_lock(rt):
    """Emit the signature event once when a definition of done is locked."""
    state = (rt or {}).get("acceptance") or {}
    if not state.get("enabled") or not state.get("source"):
        return
    if state.get("emitted"):
        return
    state["emitted"] = True
    emit = rt.get("emit")
    if emit is not None:
        emit(acceptance_event(state))


def run_locked_check(rt):
    """Run the locked check and store pass/fail on ``state``."""
    state = (rt or {}).get("acceptance") or {}
    if not state.get("enabled") or not state.get("source"):
        return state
    if state.get("check_ran"):
        return state
    graded = (rt or {}).get("graded") or {}
    cwd = (rt.get("tool_ctx") or {}).get("cwd") or os.getcwd()
    if state.get("shape") == "tbench" and graded.get("enabled"):
        deliver_graded_tree(graded, (rt.get("tool_ctx") or {}).get("changed"))
        exit_code = graded.get("check_exit")
        result = graded.get("check_result") or ""
        command = graded.get("check_command") or state.get("check_command")
    else:
        command = state.get("check_command") or ""
        exit_code, result = _run_shell_check(cwd, command)
    state["check_command"] = command or state.get("check_command") or ""
    state["check_ran"] = True
    state["check_passed"] = exit_code in (0, None)
    state["check_result"] = result
    state["check_exit"] = exit_code
    _validate_scicode_substeps(state, cwd)
    if state.get("scicode_substeps") and state["check_passed"]:
        missing = state.get("scicode_missing") or []
        if missing:
            state["check_passed"] = False
            state["check_result"] = (state.get("check_result") or "") + "\nMissing substeps in solution.py: " + ", ".join(missing)
    return state


def _run_shell_check(cwd, command):
    """Run one shell check command and return ``(exit_code, output)``."""
    if not command or command == "tb_exec_visible_check":
        check = _run_visible_check(cwd)
        return check.get("exit_code"), check.get("result") or ""
    try:
        proc = subprocess.run(
            ["/bin/bash", "-o", "pipefail", "-c", command],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, output[:3000]


def _validate_scicode_substeps(state, cwd):
    """Mark substeps missing from solution.py after the primary check."""
    names = state.get("scicode_substeps") or []
    if not names:
        state["scicode_missing"] = []
        return
    path = os.path.join(cwd, "solution.py")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        text = ""
    missing = [name for name in names if ("def %s" % name) not in text]
    state["scicode_missing"] = missing


def finish_note(agent, rt):
    """Return a finish refusal, a reopen notice, or ``""`` when done may close."""
    if agent.get("depth", 0) > 0:
        return ""
    state = (rt or {}).get("acceptance") or {}
    if not state.get("enabled"):
        return ""
    if state.get("authoring") and not state.get("source"):
        if not state.get("missing_author_refused"):
            state["missing_author_refused"] = True
            return (
                "Acceptance authoring is not finished. Write the scratch probe first, "
                "or continue until the harness skips authoring."
            )
    if state.get("source") and not state.get("review_resolved"):
        return _outcome_review_wait(state)["text"]
    if not state.get("source"):
        return ""
    run_locked_check(rt)
    maybe_emit_lock(rt)
    if not state.get("check_ran"):
        return "The locked acceptance check has not run yet."
    if state.get("check_passed"):
        return ""
    reopens = int(state.get("reopen_count") or 0)
    if reopens >= MAX_CHECK_REOPENS:
        state["acceptance_exhausted"] = True
        return ""
    state["reopen_count"] = reopens + 1
    state["check_ran"] = False
    snippet = (state.get("check_result") or "check failed").strip()
    agent_obj = agent
    inbox = agent_obj.get("inbox")
    notice = "Acceptance check failed (reopen %d of %d):\n%s\nFix the change and try done again." % (
        state["reopen_count"],
        MAX_CHECK_REOPENS,
        snippet[:2000],
    )
    if inbox is not None:
        inbox.append(notice)
    return notice


def attach_close_metrics(metrics, state):
    """Add acceptance-lock fields to ``hotfix_neo_close`` metrics."""
    if not state or not state.get("enabled"):
        return
    metrics["acceptance_lock_source"] = state.get("source") or ""
    metrics["acceptance_check_passed"] = bool(state.get("check_passed"))
    metrics["acceptance_reopen_count"] = int(state.get("reopen_count") or 0)
    metrics["acceptance_check_failed_reopened"] = int(state.get("reopen_count") or 0) > 0