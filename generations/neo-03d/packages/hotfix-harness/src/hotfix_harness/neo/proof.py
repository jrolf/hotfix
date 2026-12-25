"""NEO-03D proof, in shadow: does "fails before, passes after" predict a correct fix?

A reproduction earns belief by failing on the untouched tree. This module watches
the owner's shell calls, keeps the last script that failed before any existing
file was changed, runs it once more after the turn, and records both exit codes.
It sends no notice, refuses nothing, and reopens nothing. Its only output is the
``hotfix_neo_proof`` record, so the idea's precision can be measured before the
idea is given any authority.

Only repository workspaces qualify. On a from-scratch ``solution.py`` task every
script fails before the work, so the property carries no information there.
"""

import os
import re
import subprocess
import time

from hotfix_harness.neo.policy import PolicyError, resolve_path

RERUN_WAIT_S = 60
# The rerun must never push a trial into its wall limit.
RERUN_WALL_RESERVE_S = 65
_PYTHON_FILE_RE = re.compile(r"\bpython3?\s+(?:-[A-Zbu]\s+)*([^\s;|&<>-][^\s;|&<>]*\.py)\b")
_PYTHON_INLINE_RE = re.compile(r"\bpython3?\s+(?:-c\b|-?\s*<<)")
_HEREDOC_SCRIPT_RE = re.compile(r">\s*([^\s;|&<>]+\.py)\s*<<|<<[^\n]*>\s*([^\s;|&<>]+\.py)")
_TEST_RUNNER_RE = re.compile(r"\bpytest\b|-m\s+unittest\b|runtests\.py")
_MISSING_SCRIPT = "can't open file"


def new_proof_state(policy, is_repo):
    """Return the per-turn recorder state; it stays idle outside repository workspaces."""
    return {
        "enabled": bool((policy or {}).get("proof_shadow")),
        "watching": bool(is_repo),
        "created": set(),
        "candidate": None,
    }


def proof_before_write(agent, rt, call):
    """Return whether the target of an ``edit`` or ``write`` exists already, or ``None`` when not watching."""
    state = rt.get("proof")
    if not state or not state["enabled"] or not state["watching"] or agent["depth"] > 0:
        return None
    if call.get("name") not in ("edit", "write"):
        return None
    ctx = rt["tool_ctx"]
    try:
        full, label = resolve_path(ctx["policy"], ctx["cwd"], (call.get("arguments") or {}).get("path"))
    except (PolicyError, OSError, ValueError):
        return None
    return label, os.path.isfile(full)


def proof_note_call(agent, rt, call, outcome, target):
    """Follow one finished owner call: a write may end the watch, a failing script may become the candidate."""
    state = rt.get("proof")
    if not state or not state["enabled"] or not state["watching"] or agent["depth"] > 0:
        return
    if target is not None and not outcome.get("is_error"):
        label, existed = target
        if not existed:
            state["created"].add(label)
        elif label not in state["created"]:
            # An existing file changed. Failures from here on are no longer about the untouched tree.
            state["watching"] = False
        return
    if call.get("name") != "shell" or outcome.get("exit_code") in (None, 0):
        return
    command = str((call.get("arguments") or {}).get("command") or "")
    if not is_reproduction(command, state["created"]):
        return
    if _tracked_file_modified(rt["tool_ctx"]["cwd"]):
        state["watching"] = False
        return
    state["candidate"] = {
        "command": command,
        "before_exit": outcome["exit_code"],
        "before_tail": _last_line(outcome.get("text")),
    }


def is_reproduction(command, created):
    """Return True when ``command`` runs an inline script or a script written this turn.

    Example::

        >>> is_reproduction("python repro.py", {"repro.py"})
        True
        >>> is_reproduction("python -m pytest tests/test_a.py", set())
        False
    """
    if _TEST_RUNNER_RE.search(command):
        return False
    if _PYTHON_INLINE_RE.search(command):
        return True
    names = set(os.path.basename(label) for label in created)
    for groups in _HEREDOC_SCRIPT_RE.findall(command):
        names.update(os.path.basename(name) for name in groups if name)
    for path in _PYTHON_FILE_RE.findall(command):
        if os.path.basename(path) in names:
            return True
    return False


def _tracked_file_modified(cwd):
    """Return True when git shows a changed tracked file, which catches edits made by shell commands."""
    try:
        proc = subprocess.run(["git", "status", "--porcelain", "-uno"], cwd=cwd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _last_line(text):
    """Return the last non-empty line of ``text``, clipped."""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    return lines[-1][:200] if lines else ""


def proof_close(rt, changed):
    """Rerun the candidate once after the turn and return the proof record, or ``None`` when off.

    ``status`` is ``none`` (no reproduction seen), ``fixed`` (failed before,
    passes now), ``still_failing``, or ``unrun`` (nothing changed, too little
    wall time left, a timeout, or the script is gone).
    """
    state = rt.get("proof")
    if not state or not state["enabled"]:
        return None
    record = {"status": "none", "command": "", "before_exit": None, "after_exit": None, "before_tail": "", "rerun_s": 0.0}
    candidate = state["candidate"]
    if candidate is None:
        return record
    record["status"] = "unrun"
    record["command"] = candidate["command"][:300]
    record["before_exit"] = candidate["before_exit"]
    record["before_tail"] = candidate["before_tail"]
    wall_s = rt.get("wall_s")
    if not changed or (wall_s and float(wall_s) - (time.time() - rt["started_s"]) < RERUN_WALL_RESERVE_S):
        return record
    started = time.monotonic()
    ctx = rt["tool_ctx"]
    job = rt["jobs"].start_shell("proof", candidate["command"], ctx["cwd"], ctx["env"])
    job = rt["jobs"].wait(job["job_id"], RERUN_WAIT_S)
    if job["status"] == "running":
        rt["jobs"].stop(job["job_id"], "proof rerun timed out")
        record["rerun_s"] = round(time.monotonic() - started, 1)
        return record
    record["rerun_s"] = round(time.monotonic() - started, 1)
    record["after_exit"] = job["exit_code"]
    if _MISSING_SCRIPT in rt["jobs"].output_text(job["job_id"]):
        return record
    record["status"] = "fixed" if job["exit_code"] == 0 else "still_failing"
    return record
