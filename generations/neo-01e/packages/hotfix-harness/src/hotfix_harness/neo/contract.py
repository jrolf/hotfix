"""Local-task contract gate: restate TASK.md nouns before the first write, then run a check that can fail.

This is the NEO-01E mechanism. It fires only on a local algorithm workspace
(``TASK.md`` plus ``solution.py``, or TASK.md plus a single source file). SWE
opened-file sets, clone starts, and Terminal-Bench ``/app`` sync are out of
scope. The switch is ``policy["contract_check"]`` (config ``neo_contract_check``,
default on). When the switch is off, every function here is a no-op and the
loop matches NEO-01A.
"""

import os
import re

from hotfix_harness.neo.policy import resolve_path

# Shell commands that count as a check that can fail: a test runner, an import,
# or a script. ``ls`` and ``cat TASK.md`` do not.
_CHECK_RE = re.compile(
    r"(?:^|[\s;|&])(?:python3?|pytest|py\.test)\b"
    r"|\bunittest\b"
    r"|\bimport\s+\w+"
    r"|\b[\w./-]+\.py\b",
    re.I,
)
_SHELL_WRITE_RE = re.compile(r"(?:>>?|\btee\b|\bopen\s*\(|\.write\s*\()", re.I)
_SOURCE_SUFFIXES = (".py", ".js", ".ts", ".rs", ".go", ".java", ".cpp", ".c", ".rb")
_SKIP_SOURCE_PREFIXES = ("test_",)
_DEF_RE = re.compile(r"def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\((.*?)\)\s*:", re.S)
_BOUND_RE = re.compile(
    r"(?:Constraints?|between\s+\d+\s+and\s+\d+|N is an integer[^\n]{0,80}|1\s*<=\s*N\s*<=\s*\d+)",
    re.I,
)
_OUTPUT_HEAD_RE = re.compile(
    r"(?:should output with|Output)\s*:?\s*(.*?)(?:\n\s*\n|You should write|Write a standalone|Sample Input|\Z)",
    re.I | re.S,
)


def contract_enabled(policy):
    """Return True when the 01E contract switch is on for this policy."""
    return bool((policy or {}).get("contract_check", True))


def local_solution_label(cwd):
    """Return the local solution path for ``cwd``, or ``""`` when this is not a local task.

    A local task has ``TASK.md``. The solution file is ``solution.py`` when that
    file exists or is about to be written; otherwise the single non-test source
    file in the workspace root. Multi-file repos (SWE, Terminal-Bench trees)
    return ``""`` so this gate never becomes an opened-file commit rule.
    """
    if not cwd or not os.path.isfile(os.path.join(cwd, "TASK.md")):
        return ""
    if os.path.isfile(os.path.join(cwd, "solution.py")):
        return "solution.py"
    sources = _source_files(cwd)
    if len(sources) == 1:
        return sources[0]
    if not sources:
        # TASK.md with no source yet: the first write of solution.py still
        # counts, because BCB and LCB grade that artifact.
        return "solution.py"
    return ""


def _source_files(cwd):
    """Return relative non-test source files under ``cwd``, skipping cache dirs."""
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


def extract_nouns(task_text):
    """Return signature, input nouns, output nouns, and bound text from TASK.md.

    Example::

        >>> nouns = extract_nouns('def task_func(kwargs):\\nThe function should output with:\\n    copied_files (list): paths.\\n')
        >>> nouns["signature"].startswith("def task_func")
        True
        >>> "kwargs" in nouns["inputs"]
        True
    """
    text = str(task_text or "")
    signature = ""
    inputs = []
    match = _DEF_RE.search(text)
    if match:
        signature = "def %s(%s):" % (match.group(1), " ".join(match.group(2).split()))
        raw_params = match.group(2)
        for part in raw_params.split(","):
            name = part.strip().split("=")[0].strip().split(":")[0].strip()
            if name and name not in ("self",) and name not in inputs:
                inputs.append(name)
    if not inputs:
        if re.search(r"standard input|sys\.stdin|stdin", text, re.I):
            inputs.append("stdin")
        if re.search(r"\bkwargs\b", text):
            inputs.append("kwargs")
    outputs = []
    out_match = _OUTPUT_HEAD_RE.search(text)
    if out_match:
        blob = " ".join(out_match.group(1).split())
        if blob:
            outputs.append(blob[:240])
    if re.search(r"\breturn", text, re.I) and "return" not in " ".join(outputs).lower():
        outputs.append("return")
    if re.search(r"standard output|stdout|Print the answer", text, re.I):
        outputs.append("stdout")
    bound = ""
    bound_match = _BOUND_RE.search(text)
    if bound_match:
        start = bound_match.start()
        bound = " ".join(text[start:start + 240].split())
    return {
        "signature": signature,
        "inputs": inputs,
        "outputs": outputs,
        "bound": bound,
        "mentions_keys": bool(re.search(r"\bkwargs\b|\bkeys?\b|\bdictionary\b|\bdict\b", text, re.I)),
    }


def load_contract_state(cwd, policy):
    """Return the per-turn contract dict the agent loop and tools share."""
    enabled = contract_enabled(policy)
    label = local_solution_label(cwd) if enabled else ""
    nouns = {"signature": "", "inputs": [], "outputs": [], "bound": "", "mentions_keys": False}
    if label:
        task_path = os.path.join(cwd, "TASK.md")
        try:
            with open(task_path, "r", encoding="utf-8", errors="replace") as handle:
                nouns = extract_nouns(handle.read())
        except OSError:
            pass
    return {
        "enabled": bool(enabled and label),
        "label": label,
        "nouns": nouns,
        "injected": False,
        "restated": False,
        "wrote": False,
        "check_ran": False,
        "check_failed": False,
        "check_failed_reopened": False,
        "missing_check_refused": False,
        "failed_check_refused": False,
    }


def contract_notice(state, reason):
    """Return the harness text that injects signature and nouns from TASK.md."""
    nouns = state.get("nouns") or {}
    inputs = ", ".join(nouns.get("inputs") or []) or "(see TASK.md)"
    outputs = "; ".join(nouns.get("outputs") or []) or "(see TASK.md)"
    bound = nouns.get("bound") or "none stated in TASK.md"
    signature = nouns.get("signature") or "(see the function signature in TASK.md)"
    lines = [
        "Contract check (%s) before work on %s." % (reason, state.get("label") or "the local solution"),
        "Signature: %s" % signature,
        "Input nouns: %s" % inputs,
        "Output nouns: %s" % outputs,
        "Stated bound: %s" % bound,
        "Restate keys versus values, the return type, and the stated bound, then continue.",
    ]
    return "\n".join(lines)


def restatement_covers(text, state):
    """Return True when ``text`` restates the contract nouns from TASK.md.

    Keys versus values are required only when the task actually talks about
    keys, kwargs, or a dictionary. A LiveCodeBench or SciCode task that reads
    stdin has no keys. Requiring those two words on every local task trapped
    Nemotron in a write-refusal loop with an empty artifact.
    """
    blob = str(text or "").lower()
    if not blob.strip():
        return False
    nouns = state.get("nouns") or {}
    if nouns.get("mentions_keys"):
        keys_hit = "key" in blob and "value" in blob
        inputs_hit = all(str(name).lower() in blob for name in (nouns.get("inputs") or []) if name)
        if not keys_hit and not inputs_hit:
            return False
    else:
        inputs = [str(name).lower() for name in (nouns.get("inputs") or []) if name]
        if inputs and not any(name in blob for name in inputs):
            if "input" not in blob and "stdin" not in blob:
                return False
    output_hit = "return" in blob or "output" in blob or "stdout" in blob or "print" in blob
    for item in nouns.get("outputs") or []:
        token = str(item).lower().split()[0].strip("():,")
        if token and token in blob:
            output_hit = True
            break
    if not output_hit:
        return False
    bound = str(nouns.get("bound") or "").lower()
    if bound:
        numbers = re.findall(r"\d+", bound)
        if numbers and not any(num in blob for num in numbers):
            if "bound" not in blob and "constraint" not in blob:
                return False
        elif "bound" not in blob and "constraint" not in blob and not any(num in blob for num in numbers):
            return False
    else:
        if "bound" not in blob and "constraint" not in blob and "none" not in blob:
            return False
    return True


def note_restatement(state, text):
    """Record a restatement when the model text covers the required nouns."""
    if not state or not state.get("enabled"):
        return False
    if state.get("restated"):
        return True
    if restatement_covers(text, state):
        state["restated"] = True
        return True
    return False


def _label_for_path(ctx, path):
    """Return the workspace label for a tool path, or ``""`` when it cannot be resolved."""
    try:
        _full, label = resolve_path(ctx["policy"], ctx["cwd"], path)
    except Exception:
        return ""
    return label


def targets_local_solution(ctx, name, args):
    """Return True when this write, edit, or shell command would change the local solution."""
    state = (ctx or {}).get("contract") or {}
    if not state.get("enabled"):
        return False
    label = state.get("label") or ""
    if not label:
        return False
    args = args or {}
    if name in ("write", "edit"):
        return _label_for_path(ctx, args.get("path")) == label
    if name == "shell":
        command = str(args.get("command") or "")
        if label not in command:
            return False
        return bool(_SHELL_WRITE_RE.search(command))
    return False


def intercept_local_write(ctx, name, args):
    """Refuse the first local write until a restatement exists; return an outcome or ``None``.

    The first intercept injects the TASK.md nouns and emits
    ``hotfix_neo_contract_check``. Later writes proceed once restatement is recorded.
    """
    state = (ctx or {}).get("contract") or {}
    if not targets_local_solution(ctx, name, args):
        return None
    agent = ctx.get("agent") or {}
    if agent.get("depth", 0) > 0:
        return None
    if state.get("restated"):
        return None
    # Tool-only models often emit no prose. After three refused writes the
    # nouns have already been injected, so the write is allowed rather than
    # leaving an empty artifact for the rest of the trial.
    refusals = int(state.get("refusals") or 0) + 1
    state["refusals"] = refusals
    if refusals >= 3:
        state["restated"] = True
        state["restatement_timeout"] = True
        return None
    notice = contract_notice(state, "first local write refused")
    if not state.get("injected"):
        state["injected"] = True
        emit = ctx.get("emit")
        if emit is not None:
            emit({
                "type": "hotfix_neo_contract_check",
                "path": state.get("label") or "",
                "signature": (state.get("nouns") or {}).get("signature") or "",
                "inputs": list((state.get("nouns") or {}).get("inputs") or []),
                "outputs": list((state.get("nouns") or {}).get("outputs") or []),
                "bound": (state.get("nouns") or {}).get("bound") or "",
            })
    return {
        "text": notice + "\nThe write was not applied. Restate the contract, then retry the write.",
        "is_error": True,
        "error_code": "contract_restatement_required",
        "exit_code": None,
        "job_id": "",
    }


def note_local_write(ctx, name, args, outcome):
    """Mark that the local solution was written when the tool succeeded."""
    state = (ctx or {}).get("contract") or {}
    if not state.get("enabled"):
        return
    if outcome and outcome.get("is_error"):
        return
    if targets_local_solution(ctx, name, args):
        state["wrote"] = True
        # A new write needs a fresh check that can fail.
        state["check_ran"] = False
        state["check_failed"] = False


def is_check_command(command):
    """Return True when ``command`` is a test, import, or script check."""
    return bool(_CHECK_RE.search(str(command or "")))


def note_check_result(ctx, command, outcome):
    """Record a finished check; on failure, reopen the contract nouns on the owner inbox."""
    state = (ctx or {}).get("contract") or {}
    if not state.get("enabled") or not state.get("wrote"):
        return
    if not is_check_command(command):
        return
    if outcome and outcome.get("job_id") and outcome.get("exit_code") is None and not outcome.get("is_error"):
        # Still running as a background job; the notice path records the finish.
        return
    state["check_ran"] = True
    failed = bool(outcome and (outcome.get("is_error") or (outcome.get("exit_code") not in (0, None))))
    state["check_failed"] = failed
    if not failed:
        return
    state["check_failed_reopened"] = True
    agent = ctx.get("agent")
    if agent is None:
        return
    notice = contract_notice(state, "check failed")
    inbox = agent.get("inbox")
    if inbox is not None:
        inbox.append(notice + "\nThe check failed. Re-read these nouns, fix the write, and run the check again.")


def note_finished_job(agent, rt, job):
    """Record a background shell job as a check when it finishes after a local write."""
    state = (rt or {}).get("contract") or {}
    if not state.get("enabled") or job.get("kind") != "shell":
        return
    ctx = {
        "contract": state,
        "agent": agent,
    }
    outcome = {
        "is_error": job.get("status") != "done",
        "exit_code": job.get("exit_code"),
        "job_id": job.get("job_id") or "",
    }
    note_check_result(ctx, job.get("subject") or "", outcome)


def finish_note(agent, rt):
    """Return a finish refusal for a missing or failed check, else ``""``.

    After a local write, ``done`` waits on a check that can fail. The missing
    check is refused once. A failed last check is refused once and the owner
    is sent back to the contract nouns.
    """
    if agent.get("depth", 0) > 0:
        return ""
    state = (rt or {}).get("contract") or {}
    if not state.get("enabled") or not state.get("wrote"):
        return ""
    if not state.get("check_ran"):
        if state.get("missing_check_refused"):
            return ""
        state["missing_check_refused"] = True
        return (
            "You wrote %s and have not run a check that can fail. "
            "Run a test, an import, or the script, then finish."
            % (state.get("label") or "the local solution")
        )
    if state.get("check_failed"):
        if state.get("failed_check_refused"):
            return ""
        state["failed_check_refused"] = True
        state["check_failed_reopened"] = True
        return (
            contract_notice(state, "check failed")
            + "\nThe last check failed. Fix the write against these nouns and run the check again."
        )
    return ""
