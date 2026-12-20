"""V8A Lane A close: decide from the builder's tool ledger whether it ever ran its own work.

Lane A is a small workspace (at most 25 files) where one warm builder does the whole job.
V7C closed it with a cold completion critic. The critic had no memory of the builder's work,
cost a model call, and in the SAGE-50 matrix mostly re-discovered what the builder already knew.
V8A replaces it with a cheaper, exact signal: the builder's own tool ledger.

The ledger is the ordered list of plain dicts ``MMUAgent`` keeps for every finished tool call::

    {"seq": 7, "tool": "bash_scoped", "target": "python solution.py", "ok": True,
     "exit_code": 0, "edit_seq": 2}

``edit_seq`` is how many successful edit or write calls had happened when the call finished.
A call is a *behavioral run after the last edit* when it executed the changed code (a test
runner, ``run_checks``, or a ``python`` execution that is not just a compile or syntax check),
exited 0, and carries the highest ``edit_seq`` in the ledger. If the builder edited code and
never did that, the close sends one bounce through the warm builder (see
``strategist.run_verify_repair_rounds``). This module only answers the question; it never
talks to a model, so every rule here is unit-testable.
"""

import os
import re

from hotfix_harness.tools.bash_scoped import classify_command_intent

# Files whose edits never need a behavioral run: prose, notes, and static config.
DOCS_AND_CONFIG_SUFFIXES = (
    ".md", ".rst", ".txt", ".json", ".toml", ".cfg", ".ini", ".lock", ".csv", ".env",
)

# A python command that only parses or compiles proves syntax, not behavior.
_COMPILE_ONLY_RE = re.compile(
    r"(py_compile|compileall|ast\.parse|ast\.literal_eval|python[0-9.]*\s+-m\s+(?:pyflakes|flake8|mypy|ruff|black))"
)
# Interpreters whose direct execution of a file or snippet counts as running the work.
_RUNNER_RE = re.compile(r"(?:^|[;&|]\s*|\s)(?:python[0-9.]*|node|deno|ruby|php|go\s+run|cargo\s+run|bash|sh)\s+\S")


def is_docs_or_config_path(path):
    """Return True for a path whose edits need no behavioral run (docs, notes, static config)."""
    return str(path or "").lower().endswith(DOCS_AND_CONFIG_SUFFIXES)


def is_behavioral_entry(entry):
    """Return True when one ledger entry is a passing run of the changed work.

    ``run_checks`` always counts. A ``bash_scoped`` command counts when it is a test runner
    (``classify_command_intent`` says ``check``) or an interpreter execution that is not a
    compile-only or syntax-only probe. The entry must have exited 0.

    Examples::

        >>> is_behavioral_entry({"tool": "bash_scoped", "target": "pytest -x", "ok": True})
        True
        >>> is_behavioral_entry({"tool": "bash_scoped", "target": "python -m py_compile a.py", "ok": True})
        False
        >>> is_behavioral_entry({"tool": "bash_scoped", "target": "python a.py", "ok": False})
        False
    """
    if not isinstance(entry, dict) or not entry.get("ok"):
        return False
    tool = entry.get("tool")
    if tool == "run_checks":
        return True
    if tool != "bash_scoped":
        return False
    command = str(entry.get("target") or "")
    if _COMPILE_ONLY_RE.search(command):
        return False
    if classify_command_intent(command) == "check":
        return True
    return bool(_RUNNER_RE.search(command))


def last_edit_seq(ledger):
    """Return the highest ``edit_seq`` in ``ledger`` (0 when nothing was edited)."""
    return max([int(e.get("edit_seq") or 0) for e in (ledger or []) if isinstance(e, dict)] or [0])


def has_behavioral_run_after_last_edit(ledger):
    """Return True when a passing behavioral run happened after the builder's last edit."""
    final_edit = last_edit_seq(ledger)
    for entry in ledger or []:
        if int(entry.get("edit_seq") or 0) == final_edit and is_behavioral_entry(entry):
            return True
    return False


def needs_behavioral_bounce(ledger, mutated_paths):
    """Return True when the builder changed code and never ran it afterwards.

    Exempt: an empty ledger (a runtime that did not record one, so the question is unknown),
    a ledger with no successful edit (the work came from a shell command), and a turn whose
    changed files are all docs or config.

    Example: a ledger with one ``write`` of ``solution.py`` (edit_seq 1) and a later
    ``python solution.py`` exiting 0 (edit_seq 1) returns False; delete the second entry and
    it returns True; change the path to ``NOTES.md`` and it returns False again.
    """
    if not ledger or last_edit_seq(ledger) == 0:
        return False
    code_paths = [p for p in (mutated_paths or []) if not is_docs_or_config_path(os.path.basename(str(p)))]
    if not code_paths:
        return False
    return not has_behavioral_run_after_last_edit(ledger)


BOUNCE_REASON = "No passing run of the changed code happened after your last edit."
BOUNCE_NEXT_ACTION = (
    "Run the code you changed on a real input, or run the project's tests, and confirm the "
    "result matches what the task asked for. Fix only what that run exposes."
)
