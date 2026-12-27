"""The two NEO policies (eval and interactive) and the path and env rules they drive.

``policy_for(config)`` is the only profile branch. Eval confines paths, scrubs
the child env, and freezes baseline tests.
"""

import json
import os
import re
import sys

EVAL_POLICY = {
    "name": "eval",
    "confine_to_workspace": True,
    "scrub_env": True,
    "require_change": True,
    "protect_baseline_tests": True,
    "shell_memory_mb": 2800,
    "shell_firehose_mb": 16,
    "shell_job_wall_s": 600,
    "reap_jobs_at_reply": True,
    "max_steps": 60,
    "clone_max_steps": 12,
    "max_parallel_clones": 3,
    "max_clones_per_request": 6,
    "delegate_wall_fraction": 0.75,
    # NEO-01C: writable warm-spine clones, depth 2, harness-started waves.
    # Off restores neo-01a read-only depth-1 clones.
    "neo_force_clones": True,
    # NEO-01D land-write, ported onto the neo-02 base. Default ON.
    # ``neo_land_write`` turns the three acts off and restores 01C finish behavior.
    "land_write": True,
    # NEO-03A convergence clock: budget lines the harness enforces. Off restores NEO-03.
    "convergence_clock": True,
    # NEO-04B frame: the prompt, tool names, tool order, and instruction-file rule
    # the model sees. Eval keeps the NEO-03A request bytes ("classic"); see
    # ``frame_for``.
    "frame": "classic",
    # What happens to running clones when the owner replies: "stop" ends them
    # (NEO-03A eval behavior), "collect" waits for them, "outlive" lets them run on.
    "clones_at_reply": "stop",
    # NEO-04B switches, each off until a SAGE window shows it helps. See agent.py and tools.py.
    "look_before_delegate": False,
    "read_before_overwrite": False,
    "ledger_shell_reads": False,
    "close_sweep": False,
}

INTERACTIVE_POLICY = {
    "name": "interactive",
    "confine_to_workspace": False,
    "scrub_env": False,
    "require_change": False,
    "protect_baseline_tests": False,
    "shell_memory_mb": 10240,
    "shell_firehose_mb": 64,
    "shell_job_wall_s": 0,
    "reap_jobs_at_reply": False,
    "max_steps": 200,
    "clone_max_steps": 12,
    "max_parallel_clones": 3,
    "max_clones_per_request": 6,
    "delegate_wall_fraction": 0.75,
    "neo_force_clones": True,
    "land_write": True,
    # NEO-03A convergence clock: budget lines the harness enforces. Off restores NEO-03.
    "convergence_clock": True,
    # NEO-04B frame: interactive keeps the NEO-04A request bytes ("delegate_first").
    "frame": "delegate_first",
    # Interactive: clones may outlive the reply, and the session follows up.
    "clones_at_reply": "outlive",
    # NEO-04B switches, each off until a SAGE window shows it helps.
    "look_before_delegate": False,
    "read_before_overwrite": False,
    "ledger_shell_reads": False,
    "close_sweep": False,
}

# The four NEO-04B switches, in one place so config, policy, and tests agree.
SWITCHES = ("look_before_delegate", "read_before_overwrite", "ledger_shell_reads", "close_sweep")

# Config keys that may override a policy value (config key -> policy key).
_CONFIG_OVERRIDES = {
    "shell_memory_watchdog_mb": "shell_memory_mb",
    "shell_firehose_kill_mb": "shell_firehose_mb",
    "protect_baseline_tests": "protect_baseline_tests",
    "neo_max_steps": "max_steps",
    "neo_require_change": "require_change",
    "neo_force_clones": "neo_force_clones",
    "neo_land_write": "land_write",
    "neo_clock": "convergence_clock",
    "neo_look_before_delegate": "look_before_delegate",
    "neo_read_before_overwrite": "read_before_overwrite",
    "neo_ledger_shell_reads": "ledger_shell_reads",
    "neo_close_sweep": "close_sweep",
}

# Modes in which nothing in the workspace may change. Mirrors the conversation
# layer's read-only modes; the kernel keeps its own copy so it imports nothing.
READ_ONLY_MODES = ("ask", "plan", "thinker", "planner")
MUTATING_TOOLS = ("file_edit", "file_write", "shell")

# Credential-shaped env names. Match the suffix, the same rule as
# ``sovereignty.redact.is_secret_env_name``, so ``GIT_CONFIG_KEY_0`` stays
# (git needs it) while ``OPENROUTER_API_KEY`` and ``MY_TOKEN`` do not.
_SECRET_ENV_NAME_RE = re.compile(
    r"(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE_KEY|AUTH_KEY|BEARER)$",
    re.IGNORECASE,
)

BASELINE_MANIFEST = ".sage_baseline_tests.json"

class PolicyError(Exception):
    """A tool request the active policy refuses. The message is shown to the model."""

def policy_for(config):
    """Return the policy dict for ``config`` (``profile`` eval or interactive) with overrides applied.

    ``neo_land_write`` overrides the ported NEO-01D land-write switch.

    Example::

        >>> policy_for({"profile": "eval"})["shell_memory_mb"]
        2800
        >>> policy_for({"profile": "interactive", "shell_memory_watchdog_mb": 4096})["shell_memory_mb"]
        4096
    """
    config = config or {}
    profile = str(config.get("profile") or "eval").lower()
    if profile == "interactive":
        policy = dict(INTERACTIVE_POLICY)
    else:
        policy = dict(EVAL_POLICY)
    for config_key, policy_key in _CONFIG_OVERRIDES.items():
        if config.get(config_key) is not None:
            policy[policy_key] = config[config_key]
    if config.get("one_shot") and policy["clones_at_reply"] == "outlive":
        # A headless run exits after its reply, so there is nobody to follow up with.
        policy["clones_at_reply"] = "collect"
    return policy


def frame_for(policy):
    """Return the request frame of ``policy``: ``"classic"`` or ``"delegate_first"``.

    A policy without the key (an older caller's dict) reads as ``delegate_first``,
    the NEO-04A frame.

    Example::

        >>> frame_for(policy_for({"profile": "eval"}))
        'classic'
    """
    return str((policy or {}).get("frame") or "delegate_first")

def denied_tools(mode):
    """Return the tool names a session mode denies (the mutating tools in read-only modes)."""
    if str(mode or "").lower() in READ_ONLY_MODES:
        return list(MUTATING_TOOLS)
    return []

def child_env(policy, base_env=None, session_token="", cwd=""):
    """Return the environment for a shell job.

    Eval drops secret-named and ``HOTFIX_*`` variables. Eval ``HOME`` is the
    private ``TMPDIR`` when it does not contain the workspace, else the workspace.
    """
    source = dict(os.environ if base_env is None else base_env)
    env = {}
    for name, value in source.items():
        upper = name.upper()
        if policy["scrub_env"]:
            if upper.startswith("HOTFIX_"):
                continue
            if _SECRET_ENV_NAME_RE.search(name):
                continue
        env[name] = value
    if policy["scrub_env"] and cwd:
        home = os.path.realpath(cwd)
        scratch = os.path.realpath(env["TMPDIR"]) if env.get("TMPDIR") else ""
        if scratch and home != scratch and not home.startswith(scratch + os.sep):
            home = scratch
        env["HOME"] = home
    env["HOTFIX_SESSION_TOKEN"] = str(session_token or "")
    # Tools that page or prompt would hang a job that nobody is watching.
    env.setdefault("PAGER", "cat")
    env.setdefault("GIT_PAGER", "cat")
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env

def resolve_path(policy, cwd, path):
    """Return ``(abs_path, label)`` for a tool path, or raise ``PolicyError``.

    Relative paths resolve against the workspace. ``~`` expands. ``label`` is the
    workspace-relative path when the file is inside the workspace, else the
    absolute path. Eval refuses paths outside the workspace, except a private
    ``TMPDIR`` that does not itself contain the workspace.
    """
    raw = str(path or "").strip()
    if not raw:
        raise PolicyError("A path is required.")
    expanded = os.path.expanduser(raw)
    if not os.path.isabs(expanded):
        expanded = os.path.join(cwd, expanded)
    real = os.path.realpath(expanded)
    root = os.path.realpath(cwd)
    inside = real == root or real.startswith(root + os.sep)
    if inside:
        label = os.path.relpath(real, root)
        return real, label
    if policy["confine_to_workspace"] and not _is_trial_scratch(real, root):
        raise PolicyError("Path %r is outside the workspace; this session may only touch files under it." % raw)
    return real, real

_SHELL_PATH_RE = re.compile(
    r"(?<![:\w./,-])(/(?:[A-Za-z._][^\s'\"\\;|&<>]*)(?=$|[\s'\"\\;|&<>)])"
    r"|~(?:/[^\s'\"\\;|&<>]*)?(?=$|[\s'\"\\;|&<>)])"
    r"|(?:\.\.(?![.\w])(?:/[^\s'\"\\;|&<>]*)?|[^\s'\"\\;|&<>]*/\.\.(?![.\w])(?:/[^\s'\"\\;|&<>]*)?))"
)
_SYSTEM_BIN_PREFIXES = ("/usr/bin/", "/bin/", "/usr/local/bin/", "/opt/homebrew/bin/")
_ANSWER_KEY_RE = re.compile(
    r"(\.scicode_ref|problems_(?:dev|test)\.jsonl?|evals/raw/(?:bigcodebench|scicode|livecodebench)|"
    r"huggingface\.co/(?:api/)?datasets|sci_code|verify_sage)",
    re.I,
)
_HOST_WALK_RE = re.compile(r"(?:^|[\s;|&])(?:find|ls|cd|du|tree)\s+/(?=$|[\s;|&])|(?:grep|rg)\b[^\n]*\s+/(?=$|[\s;|&])|os\.walk\s*\(|os\.sep", re.I)

def _quoted_at(command, index):
    """Return True when ``index`` sits inside a single- or double-quoted string."""
    quote = ""
    i = 0
    text = str(command or "")
    while i < index and i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
        i += 1
    return bool(quote)

def _in_heredoc(command, index):
    """Return True when ``index`` sits in a heredoc body.

    A SciCode check script can contain a bare ``~`` that is not a home path.
    The scanner still sees that body as command text, so home-path matches
    inside the heredoc are ignored. ``find /`` and absolute host paths stay
    refused even there.
    """
    text = str(command or "")
    mark = text[:index].rfind("<<")
    if mark < 0:
        return False
    newline = text.find("\n", mark)
    if newline < 0 or index <= newline:
        return False
    header = text[mark + 2:newline].strip().lstrip("-").strip()
    delim = header.split()[0].strip("'\"") if header else ""
    if not delim:
        return False
    for line in text[newline + 1:index].splitlines():
        if line.strip() == delim:
            return False
    return True

def _shell_cwd_at(command, index, cwd):
    """Return the simulated shell cwd after relative ``cd`` commands before ``index``."""
    current = cwd
    for match in re.finditer(r"(?:^|[\n;|&])\s*cd\s+([^\s;|&]+)", str(command or "")[:index]):
        target = match.group(1).strip("'\"")
        if not target or target == "-":
            continue
        path = target if os.path.isabs(target) else os.path.join(current, target)
        current = os.path.realpath(path)
    return current

def eval_shell_escape(command, cwd):
    """Return the first host, home, parent, or temp path that leaves the eval sandbox, or ``""``.

    Absolute paths, unquoted ``~``/``..``, ``find /``, ``os.walk(``, and ``os.sep`` are refused outside the workspace.
    """
    text = str(command or "")
    key = _ANSWER_KEY_RE.search(text)
    if key:
        return key.group(1)
    walk = _HOST_WALK_RE.search(text)
    if walk and not _in_heredoc(text, walk.start()):
        return walk.group(0).strip()
    root = os.path.realpath(cwd)
    for match in _SHELL_PATH_RE.finditer(text):
        raw = match.group(1)
        if raw.startswith("~") and (_quoted_at(text, match.start()) or _in_heredoc(text, match.start())):
            continue
        if raw == "~":
            token = (text[match.end():].lstrip().split(None, 1) or [""])[0]
            if token and token[:1] in "0123456789.{" and not any(ch in token for ch in ">/&"):
                continue
        # ``..`` inside Python source is not a shell parent walk.
        if raw == ".." or raw.startswith("../") or raw.endswith("/.."):
            if _quoted_at(text, match.start()) or _in_heredoc(text, match.start()):
                continue
        if raw not in (".", "..") and not raw.endswith("/.."):
            raw = raw.rstrip(".,:)")
        if raw.startswith("/") and len(raw) > 1 and not os.path.exists("/" + raw.split("/")[1]):
            continue
        expanded = os.path.expanduser(raw)
        if not os.path.isabs(expanded):
            expanded = os.path.join(_shell_cwd_at(text, match.start(), cwd), expanded)
        real = os.path.realpath(expanded)
        if real == root or real.startswith(root + os.sep) or _is_trial_scratch(real, root):
            continue
        allowed_dev = real in ("/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr") or real.startswith("/dev/fd/")
        if allowed_dev or real.startswith(_SYSTEM_BIN_PREFIXES) or real in ("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin"):
            continue
        return raw
    return ""

def eval_shell_argv(policy, command, cwd, env):
    """Return argv for one shell job. Eval on macOS wraps bash in a workspace sandbox."""
    bash = ["/bin/bash", "-o", "pipefail", "-c", command]
    if not policy.get("confine_to_workspace"):
        return bash
    if sys.platform != "darwin" or not os.path.isfile("/usr/bin/sandbox-exec"):
        return bash
    if os.environ.get("HOTFIX_EVAL_SANDBOX") == "1":
        return bash
    workspace = os.path.realpath(cwd)
    writable = [workspace]
    tmpdir = (env or {}).get("TMPDIR") or ""
    if tmpdir:
        scratch = os.path.realpath(tmpdir)
        if workspace != scratch and not workspace.startswith(scratch + os.sep):
            writable.append(scratch)
    readable = list(writable)
    for path in (sys.prefix, sys.base_prefix, sys.executable, os.path.dirname(sys.executable)):
        if path:
            readable.append(os.path.realpath(path))
    profile = (
        '(version 1)(allow default)'
        '(deny file-read* file-write* (subpath "/Users") (subpath "/tmp")'
        ' (subpath "/private/tmp") (subpath "/private/var/tmp")'
        ' (subpath "/Volumes") (subpath "/private/var/folders") (subpath "/var/folders"))'
        '(allow file-read-metadata (subpath "/Users") (subpath "/tmp") (subpath "/private/tmp")'
        ' (subpath "/private/var/folders") (subpath "/var/folders"))'
        # git and /usr/bin/python3 need this Darwin cache; sibling trials stay denied.
        '(allow file-read* file-write* (regex #"^/private/var/folders/[^/]+/[^/]+/T/xcrun_db[^/]*$") (regex #"^/var/folders/[^/]+/[^/]+/T/xcrun_db[^/]*$"))'
    )
    for path in readable:
        profile += '(allow file-read* (subpath "%s"))' % path.replace('"', "")
    for path in writable:
        profile += '(allow file-write* (subpath "%s"))' % path.replace('"', "")
    return ["/usr/bin/sandbox-exec", "-p", profile] + bash

def _is_trial_scratch(real, workspace):
    """Return True when ``real`` is inside a private ``TMPDIR`` that does not contain the workspace."""
    tmpdir = os.environ.get("TMPDIR") or ""
    if not tmpdir:
        return False
    scratch = os.path.realpath(tmpdir)
    if workspace == scratch or workspace.startswith(scratch + os.sep):
        return False
    return real == scratch or real.startswith(scratch + os.sep)

def load_baseline(cwd):
    """Return ``{label: bytes}`` for the baseline test files a SAGE workspace declares.

    The manifest ``.sage_baseline_tests.json`` is either a dict keyed by relative
    path or a list of relative paths. Missing listed files are skipped. The
    manifest itself is always snapshotted, including an empty SciCode ``{}``.
    """
    manifest = os.path.join(cwd, BASELINE_MANIFEST)
    if not os.path.isfile(manifest):
        return {}
    snapshot = {}
    try:
        with open(manifest, "rb") as handle:
            raw = handle.read()
        snapshot[BASELINE_MANIFEST] = raw
        data = json.loads(raw.decode("utf-8", "replace"))
    except (OSError, ValueError):
        return snapshot
    keys = list(data.keys()) if isinstance(data, dict) else list(data or [])
    for key in keys:
        label = os.path.normpath(str(key))
        full = os.path.join(cwd, label)
        if os.path.isfile(full):
            with open(full, "rb") as handle:
                snapshot[label] = handle.read()
    return snapshot

def restore_baseline(cwd, snapshot):
    """Rewrite any protected file whose bytes changed; return the labels restored."""
    restored = []
    for label, original in sorted(snapshot.items()):
        full = os.path.join(cwd, label)
        current = None
        if os.path.isfile(full):
            with open(full, "rb") as handle:
                current = handle.read()
        if current == original:
            continue
        os.makedirs(os.path.dirname(full) or cwd, exist_ok=True)
        with open(full, "wb") as handle:
            handle.write(original)
        restored.append(label)
    return restored
