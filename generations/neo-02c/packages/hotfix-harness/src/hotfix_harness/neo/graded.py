"""Terminal-Bench graded-tree delivery: detect the workspace, sync the mirror, run the visible check.

On Terminal-Bench the grader scores the live container workdir (usually ``/app``).
SAGE stages a host mirror at ``./container_workdir/`` and a ``./tb_exec`` wrapper
that runs a command inside that container. An owner who edits the mirror and
never copies those bytes into the container leaves the grader looking at the
old tree. This module is the 01F seam: one switch (``neo_graded_sync``, default
on), detection that does not need a live container, a sync through ``./tb_exec``,
and a visible check through the same wrapper.

Unit tests fake ``./tb_exec`` with a tiny script. Nothing here starts Docker.
"""

import json
import os
import re
import shlex
import subprocess

# Default container workdir when ``tb_exec`` does not record ``-w``. SAGE's
# Terminal-Bench images use ``/app`` unless the Dockerfile names another path.
DEFAULT_CONTAINER_PATH = "/app"
MIRROR_DIR = "container_workdir"
TB_EXEC_NAME = "tb_exec"
SYNC_TIMEOUT_S = 30
CHECK_TIMEOUT_S = 90
CHECK_RESULT_CHARS = 1500
_WORKDIR_RE = re.compile(r"""-w\s+["']?([^"'\s]+)""")


def graded_sync_enabled(config):
    """Return True when the 01F switch is on.

    A missing key means on, so a session built from a thin unit-test config
    still delivers the graded tree. Pass ``neo_graded_sync=False`` to restore
    NEO-01A close behavior.

    Example::

        >>> graded_sync_enabled({})
        True
        >>> graded_sync_enabled({"neo_graded_sync": False})
        False
    """
    if not config:
        return True
    if "neo_graded_sync" not in config:
        return True
    return bool(config.get("neo_graded_sync"))


def is_tbench_workspace(cwd):
    """Return True when ``cwd`` looks like a Terminal-Bench eval workspace.

    Detection is the presence of ``./tb_exec`` and/or a ``container_workdir``
    directory. A live Docker container is not required, so unit tests can
    plant those markers in a temporary directory.

    Example::

        >>> is_tbench_workspace("/no/such/workspace")
        False
    """
    root = os.path.realpath(cwd or "")
    if not root or not os.path.isdir(root):
        return False
    tb_exec = os.path.join(root, TB_EXEC_NAME)
    mirror = os.path.join(root, MIRROR_DIR)
    return os.path.isfile(tb_exec) or os.path.isdir(mirror)


def container_path_for(cwd):
    """Return the container workdir recorded in ``./tb_exec``, else ``/app``.

    SAGE writes ``docker exec -i -w "<workdir>" ...`` into the wrapper. Reading
    that flag keeps the signature event honest when a task uses ``/workspace``
    instead of ``/app``.
    """
    script = os.path.join(cwd, TB_EXEC_NAME)
    if os.path.isfile(script):
        try:
            with open(script, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            text = ""
        match = _WORKDIR_RE.search(text)
        if match:
            path = match.group(1).strip()
            if path:
                return path
    return DEFAULT_CONTAINER_PATH


def is_mirror_label(label):
    """Return True when a workspace-relative path sits under ``container_workdir``."""
    text = str(label or "").replace("\\", "/").lstrip("./")
    return text == MIRROR_DIR or text.startswith(MIRROR_DIR + "/")


def new_graded_state(cwd, config):
    """Return the per-turn graded-delivery state dict stored on the runtime."""
    enabled = graded_sync_enabled(config) and is_tbench_workspace(cwd)
    return {
        "enabled": enabled,
        "cwd": cwd,
        "container_path": container_path_for(cwd) if enabled else "",
        "mirror_edited": False,
        "synced": False,
        "checked": False,
        "refused": False,
        "delivered": False,
        "synced_files": [],
        "check_command": "",
        "check_exit": None,
        "check_result": "",
        "sync_error": "",
    }


def note_mirror_edits(state, cwd, changed):
    """Mark the turn dirty when a tool or git status shows a mirror edit.

    ``changed`` is the tool-context set of labels. Git porcelain is consulted
    as well so a shell redirect into ``container_workdir/`` still counts.
    """
    if not state or not state.get("enabled"):
        return False
    labels = list(changed or [])
    labels.extend(_git_changed_labels(cwd))
    for label in labels:
        if is_mirror_label(label):
            state["mirror_edited"] = True
            return True
    return bool(state.get("mirror_edited"))


def graded_refuse_note(state):
    """Return the one-time refuse notice, or ``""`` when finish may proceed.

    After a mirror edit, the first ``done`` is refused when sync or the visible
    check has not happened yet. The notice tells the owner to sync and check
    through ``./tb_exec``. A later finish attempt is not refused again; the
    harness itself syncs and checks on that accepting path.
    """
    if not state or not state.get("enabled"):
        return ""
    if not state.get("mirror_edited"):
        return ""
    if state.get("synced") and state.get("checked"):
        return ""
    if state.get("refused"):
        return ""
    state["refused"] = True
    return (
        "You edited the Terminal-Bench mirror under container_workdir, and the "
        "grader scores the live container at %s. Sync those files into the "
        "container and run the visible check through ./tb_exec before you finish."
        % (state.get("container_path") or DEFAULT_CONTAINER_PATH)
    )


def deliver_graded_tree(state, changed=None):
    """Sync mirror edits into the container and run the visible check.

    Safe to call more than once: a completed delivery is a no-op. Returns the
    state dict. Missing ``./tb_exec`` records the failure on the state instead
    of raising, so a turn can still close.
    """
    if not state or not state.get("enabled"):
        return state
    cwd = state["cwd"]
    note_mirror_edits(state, cwd, changed)
    if not state.get("mirror_edited"):
        return state
    if state.get("delivered"):
        return state
    files = _mirror_files_to_sync(cwd, changed)
    synced, error = _sync_files(cwd, files)
    state["synced_files"] = synced
    state["sync_error"] = error
    state["synced"] = not error
    check = _run_visible_check(cwd)
    state["check_command"] = check["command"]
    state["check_exit"] = check["exit_code"]
    state["check_result"] = check["result"]
    state["checked"] = check["ran"]
    state["delivered"] = True
    return state


def graded_sync_event(state):
    """Return the ``hotfix_neo_graded_sync`` record for one delivery."""
    return {
        "type": "hotfix_neo_graded_sync",
        "container_path": state.get("container_path") or DEFAULT_CONTAINER_PATH,
        "synced": bool(state.get("synced")),
        "synced_files": list(state.get("synced_files") or []),
        "sync_error": state.get("sync_error") or "",
        "check_command": state.get("check_command") or "",
        "check_exit": state.get("check_exit"),
        "check_result": state.get("check_result") or "",
        "visible_check": state.get("check_result") or "",
    }


def maybe_emit_delivery(rt):
    """Deliver the graded tree when needed and emit the signature event once."""
    state = (rt or {}).get("graded")
    if not state or not state.get("enabled"):
        return
    ctx = (rt or {}).get("tool_ctx") or {}
    deliver_graded_tree(state, ctx.get("changed"))
    if not state.get("mirror_edited") or state.get("emitted"):
        return
    state["emitted"] = True
    emit = rt.get("emit")
    if emit is not None:
        emit(graded_sync_event(state))


def _git_changed_labels(cwd):
    """Return porcelain paths for ``cwd``, or ``[]`` outside a git repo."""
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    labels = []
    for raw in (proc.stdout or "").splitlines():
        if len(raw) < 4:
            continue
        rel = raw[3:].strip().strip('"')
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1]
        if rel:
            labels.append(rel)
    return labels


def _mirror_files_to_sync(cwd, changed):
    """Return mirror-relative file paths that should be copied into the container."""
    labels = []
    for label in list(changed or []):
        if is_mirror_label(label):
            labels.append(label)
    for label in _git_changed_labels(cwd):
        if is_mirror_label(label) and label not in labels:
            labels.append(label)
    files = []
    for label in labels:
        text = str(label).replace("\\", "/")
        if text == MIRROR_DIR:
            continue
        rel = text[len(MIRROR_DIR) + 1:]
        full = os.path.join(cwd, MIRROR_DIR, rel)
        if os.path.isfile(full):
            files.append(rel.replace(os.sep, "/"))
    return files


def _tb_exec_argv(cwd, command):
    """Return argv that runs ``command`` through ``./tb_exec``."""
    script = os.path.join(cwd, TB_EXEC_NAME)
    if os.access(script, os.X_OK):
        return [script, command]
    return ["/bin/bash", script, command]


def _run_tb_exec(cwd, command, stdin_bytes=None, timeout=SYNC_TIMEOUT_S):
    """Run one ``./tb_exec`` command and return ``(exit_code, output)``.

    ``tb_exec`` is the SAGE wrapper around ``docker exec``. Tests replace it
    with a script that records argv. The harness process is not inside the
    eval ``sandbox-exec`` jail, so this call can reach the wrapper.
    """
    script = os.path.join(cwd, TB_EXEC_NAME)
    if not os.path.isfile(script):
        return 127, "tb_exec is missing"
    try:
        proc = subprocess.run(
            _tb_exec_argv(cwd, command),
            cwd=cwd,
            input=stdin_bytes,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, "tb_exec timed out after %ss" % timeout
    except OSError as exc:
        return 127, str(exc)
    output = (proc.stdout or b"") + (proc.stderr or b"")
    text = output.decode("utf-8", "replace")
    if len(text) > CHECK_RESULT_CHARS:
        text = text[:CHECK_RESULT_CHARS] + "\n[truncated]"
    return proc.returncode, text


def _sync_files(cwd, rel_files):
    """Copy each mirror file into the container workdir through ``./tb_exec``.

    ``tb_exec`` runs with ``docker exec -i -w <workdir>``, so a relative
    ``cat > path`` writes the graded tree. File bytes travel on stdin.
    """
    if not rel_files:
        # Nothing to copy still counts as a sync attempt: the visible check
        # can still run, and a missing tb_exec is reported below.
        script = os.path.join(cwd, TB_EXEC_NAME)
        if not os.path.isfile(script):
            return [], "tb_exec is missing"
        return [], ""
    synced = []
    for rel in rel_files:
        parent = os.path.dirname(rel).replace(os.sep, "/")
        if parent and parent != ".":
            code, output = _run_tb_exec(cwd, "mkdir -p %s" % shlex.quote(parent))
            if code != 0:
                return synced, "mkdir failed for %s: %s" % (rel, output.strip()[:200])
        full = os.path.join(cwd, MIRROR_DIR, rel)
        try:
            with open(full, "rb") as handle:
                data = handle.read()
        except OSError as exc:
            return synced, "read failed for %s: %s" % (rel, exc)
        command = "cat > %s" % shlex.quote(rel)
        code, output = _run_tb_exec(cwd, command, stdin_bytes=data)
        if code != 0:
            return synced, "sync failed for %s: %s" % (rel, output.strip()[:200])
        synced.append(rel)
    return synced, ""


def _visible_check_command(cwd):
    """Return the in-container command used as the visible check.

    Prefer a task-local test entry the owner could have run: ``npm test`` when
    the mirror's package.json declares it, else pytest when Python tests are
    present, else ``pwd`` so the check still proves ``./tb_exec`` reached the
    graded workdir.
    """
    mirror = os.path.join(cwd, MIRROR_DIR)
    package_json = os.path.join(mirror, "package.json")
    if os.path.isfile(package_json):
        try:
            with open(package_json, "r", encoding="utf-8") as handle:
                data = json.loads(handle.read() or "{}")
        except (OSError, ValueError):
            data = {}
        scripts = data.get("scripts") if isinstance(data, dict) else None
        if isinstance(scripts, dict) and scripts.get("test"):
            return "npm test"
    tests_dir = os.path.join(mirror, "tests")
    if os.path.isdir(tests_dir):
        return "python -m pytest -q --tb=no"
    try:
        names = os.listdir(mirror) if os.path.isdir(mirror) else []
    except OSError:
        names = []
    for name in names:
        if name.startswith("test_") and name.endswith(".py"):
            return "python -m pytest -q --tb=no"
    return "pwd"


def _run_visible_check(cwd):
    """Run the visible check through ``./tb_exec`` and return a result dict."""
    command = _visible_check_command(cwd)
    code, output = _run_tb_exec(cwd, command, timeout=CHECK_TIMEOUT_S)
    ran = os.path.isfile(os.path.join(cwd, TB_EXEC_NAME))
    result = "exit %s\n%s" % (code, (output or "").rstrip() or "(no output)")
    return {
        "command": command,
        "exit_code": code,
        "result": result,
        "ran": ran and code != 127,
    }
