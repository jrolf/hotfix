"""Credential-scrubbed ``bash_scoped`` (builder/debugger) plus ``run_checks`` & ``git_diff`` (verifier)."""

import hashlib
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time

from thoughtflow import TOOL

from hotfix_harness.config import eval_enforced
from hotfix_harness.graph.undo import diff_unified_since_tree, restore_tree, snapshot_tree
from hotfix_harness.sovereignty.secrets import scrubbed_subprocess_env
from hotfix_harness.tools.common import ToolError, check_abort, finalize_tool_output, load_protected_paths
from hotfix_harness.tools.toolchain import prepend_toolchain_path


_DESTRUCTIVE_VERIFIER_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:rm|mv|cp|git\s+(?:checkout|reset|clean|commit|push|merge|rebase)|sed\s+-i|perl\s+-i)\b"
)

_EVAL_GIT_HISTORY_RE = re.compile(
    r"(?:^|[;&|]\s*)git\s+(?:commit\b|reset\s+--hard\b|checkout\s+--\s|clean\s+-[a-zA-Z]*f[a-zA-Z]*d|clean\s+-[a-zA-Z]*d[a-zA-Z]*f)"
)

_SHELL_MUTATE_HINT_RE = re.compile(
    r"(?:>>?|\btee\b|\bsed\s+-i|\bperl\s+-i|\brm\b|\bmv\b|\bcp\b|\btruncate\b|\bpatch\b|\bopen\s*\(|\bwrite_text\s*\()"
)


def _sha256_path(abs_path):
    """Return hex SHA-256 of ``abs_path`` or ``None`` if absent."""
    if not os.path.isfile(abs_path):
        return None
    h = hashlib.sha256()
    try:
        with open(abs_path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _snapshot_protected_hashes(cwd, protected_paths):
    """Capture ``{rel_path: sha256_or_none}`` for all protected baseline test files."""
    snaps = {}
    root = os.path.abspath(cwd)
    for rel in protected_paths:
        snaps[rel] = _sha256_path(os.path.join(root, rel))
    return snaps


def _check_shell_protected_write(command, protected_paths):
    """Return the first protected baseline test path targeted by a mutating shell command, or ``''``."""
    if not protected_paths or not _SHELL_MUTATE_HINT_RE.search(command):
        return ""
    cmd_norm = command.replace("\\", "/")
    for rel in sorted(protected_paths):
        base = os.path.basename(rel)
        if rel in cmd_norm or (base and base in cmd_norm):
            return rel
    return ""


def _restore_mutated_protected(cwd, before_hashes):
    """Detect and immediately revert any protected test files mutated during ``bash_scoped``."""
    reverted = []
    root = os.path.abspath(cwd)
    for rel, prev_hash in before_hashes.items():
        abs_p = os.path.join(root, rel)
        after_hash = _sha256_path(abs_p)
        if after_hash == prev_hash:
            continue
        reverted.append(rel)
        if prev_hash is None:
            try:
                if os.path.exists(abs_p):
                    os.unlink(abs_p)
            except OSError:
                pass
        else:
            subprocess.run(
                ["git", "-C", root, "checkout", "HEAD", "--", rel],
                capture_output=True,
                text=True,
            )
    return reverted


_WHOLE_REPO_GO_TEST_RE = re.compile(r"\bgo\s+test\b[^;&|]*\./\.\.\.")


def _whole_repo_go_test(command):
    """Return True when ``command`` runs ``go test`` over every package (``./...``).

    Examples::

        >>> _whole_repo_go_test("cd x && go test ./...")
        True
        >>> _whole_repo_go_test("go test ./pkg/foo -run TestBar")
        False
    """
    return bool(_WHOLE_REPO_GO_TEST_RE.search(str(command or "")))


def _verifier_scratch_dir(cwd):
    """Return the per-workspace scratch directory used for verifier temp files (not created)."""
    tag = hashlib.sha256(os.path.abspath(cwd).encode("utf-8")).hexdigest()[:10]
    return os.path.join(tempfile.gettempdir(), "tfc_verifier_scratch_%s" % tag)


def _dir_size_mb(path):
    """Return the total size of regular files under ``path`` in MiB (0 when absent)."""
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total / (1024.0 * 1024.0)


def _enforce_scratch_quota(scratch_dir, quota_mb):
    """Delete ``scratch_dir`` when it exceeds ``quota_mb``; return the size removed in MiB (else 0).

    Verifier test runs can leave large temp trees (Go link output, extracted fixtures). The host
    disk is shared by every concurrent trial, so one trial must not be able to fill it.
    """
    size_mb = _dir_size_mb(scratch_dir)
    if size_mb <= float(quota_mb):
        return 0.0
    shutil.rmtree(scratch_dir, ignore_errors=True)
    return size_mb


MAX_SHELL_STREAM_BYTES = 256 * 1024

_INTERACTIVE_HANG_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:vim|nvim|vi|nano|emacs|less|more|top|htop|man|watch\s+|tail\s+-[a-zA-Z]*f\b)"
)
_BARE_REPL_RE = re.compile(r"^\s*(?:python|python3|node|irb|psql|sqlite3)\s*$")
_UNPRUNED_ROOT_SCAN_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:find\s+(?:/|~|\$HOME)(?:\s|$)|grep\s+-[a-zA-Z]*r[a-zA-Z]*\s+\S+\s+(?:/|~|\$HOME)(?:\s|$))"
)
_INTERNAL_META_PROBE_RE = re.compile(r"(?:^|[\s/'\"])(?:\.hotfix|\.tfc|\.sage_baseline_tests\.json)(?:$|[\s/'\"])")
_HOST_PIP_MUTATION_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:(?:(?:python3?|py)\s+-m\s+pip|pip3?|conda)\s+(?:install|uninstall)\b|(?:python3?|py)\s+setup\.py\s+(?:install|develop)\b)"
)
_INPLACE_EDIT_RE = re.compile(r"\b(?:sed|perl)\s+-[a-zA-Z]*i\b")
_FIND_MUTATE_RE = re.compile(r"(?:-exec\b|-delete\b|\bxargs\s+(?:rm|mv|cp|sed|perl|python|python3|pytest)\b)")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")

_RECON_PASSIVE_VERBS = frozenset({"cd", "pwd", "echo", "printf", "true"})
_RECON_READ_VERBS = frozenset({
    "ls",
    "find",
    "grep",
    "egrep",
    "fgrep",
    "rg",
    "sed",
    "awk",
    "cat",
    "head",
    "tail",
    "nl",
    "wc",
    "sort",
    "uniq",
    "cut",
    "tr",
    "stat",
    "file",
    "which",
})


def is_pure_recon_shell_command(command):
    """Return True when ``command`` is a pure read-only shell file-inspection pipeline.

    Detects sequential ``cd ... && sed -n ... && grep -rn ...`` exploration loops while
    strictly exempting ``./tb_exec``, compilers, interpreters, test runners, ``git``,
    and any redirection or mutating command.
    """
    cmd_str = str(command or "").strip()
    if not cmd_str:
        return False
    if "tb_exec" in cmd_str or ">" in cmd_str or "<<" in cmd_str:
        return False
    if _INPLACE_EDIT_RE.search(cmd_str) or _FIND_MUTATE_RE.search(cmd_str):
        return False

    segments = re.split(r"\|\||&&|[;|]", cmd_str)
    saw_read_verb = False
    for raw_seg in segments:
        seg = raw_seg.strip().lstrip("(").rstrip(")").strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg)
        except ValueError:
            tokens = seg.split()
        while tokens and _ENV_ASSIGN_RE.match(tokens[0]):
            tokens.pop(0)
        if not tokens:
            continue
        verb = os.path.basename(tokens[0]).lower()
        if verb in _RECON_READ_VERBS:
            saw_read_verb = True
        elif verb in _RECON_PASSIVE_VERBS:
            continue
        else:
            return False
    return saw_read_verb


def calibrate_bash_command(command, cwd, config=None):
    """Pre-flight shell command governor blocking interactive hangs and catastrophic megabyte dumps.

    Returns ``""`` when ``command`` is safe to execute, or a crisp actionable refusal string.
    """
    cmd_str = str(command or "").strip()
    if not cmd_str:
        return ""
    if _BARE_REPL_RE.match(cmd_str) or _INTERACTIVE_HANG_RE.search(cmd_str):
        return (
            "Error: Interactive editors, pagers, follow-mode tails (`tail -f`), and bare REPLs are "
            "blocked in non-interactive `bash_scoped`. Use `read_slice`, `head -n`, `tail -n 80`, or `python3 -c`."
        )
    if _UNPRUNED_ROOT_SCAN_RE.search(cmd_str):
        return (
            "Error: Unpruned recursive scan over `/` or `~` is blocked. Scope searches to the workspace "
            "directory or use the `grep` / `find` tools."
        )
    if eval_enforced(config) and _INTERNAL_META_PROBE_RE.search(cmd_str):
        return (
            "Error: Internal harness metadata (`.hotfix/`, `.tfc/`, `.sage_baseline_tests.json`) is "
            "off-limits. Focus strictly on the task specification and project source files."
        )
    if (
        eval_enforced(config)
        and _HOST_PIP_MUTATION_RE.search(cmd_str)
        and "tb_exec" not in cmd_str
        and ".venv/bin/" not in cmd_str
    ):
        return (
            "Error: Installing or modifying packages in the host Python environment (`pip install` / "
            "`conda install`) is disabled in benchmark workspaces (full grading runs inside an isolated "
            "container). Verify your changes directly with lightweight Python unit or mock checks."
        )

    # Guard against `cat <huge_file>` (>256KB) without a downstream pipe (`| head`, `| jq`, `| wc`).
    if "|" not in cmd_str and ">" not in cmd_str:
        try:
            tokens = shlex.split(cmd_str)
        except ValueError:
            tokens = cmd_str.split()
        if len(tokens) >= 2 and tokens[0] == "cat":
            for arg in tokens[1:]:
                if arg.startswith("-"):
                    continue
                cand = arg if os.path.isabs(arg) else os.path.join(cwd, arg)
                if os.path.isfile(cand):
                    try:
                        sz = os.path.getsize(cand)
                    except OSError:
                        sz = 0
                    if sz > MAX_SHELL_STREAM_BYTES:
                        return (
                            "Error: Refusing bare `cat` on %r (%d KB > 256 KB stream cap). "
                            "Use `read_slice`, `head -n 80`, `rg`, or `jq` to inspect bounded slices."
                            % (arg, sz // 1024)
                        )
    return ""


def _execute_scrubbed_shell(
    command,
    cwd,
    timeout=120,
    cancel=None,
    scratch_dir=None,
    max_output_bytes=MAX_SHELL_STREAM_BYTES,
    home_dir=None,
):
    """Run ``command`` via ``/bin/bash -c`` with scrubbed credentials and a live 256 KB stdout cap."""
    clean_env = scrubbed_subprocess_env()
    prepend_toolchain_path(clean_env, home_dir=home_dir)
    if scratch_dir:
        os.makedirs(scratch_dir, exist_ok=True)
        clean_env["TMPDIR"] = scratch_dir
        clean_env["GOTMPDIR"] = scratch_dir
    clean_env["PAGER"] = "cat"
    clean_env["GIT_PAGER"] = "cat"
    clean_env["PYTHONDONTWRITEBYTECODE"] = "1"

    proc = subprocess.Popen(
        ["/bin/bash", "-c", str(command)],
        cwd=cwd,
        env=clean_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )

    chunks = []
    state = {"bytes": 0, "capped": False}
    byte_cap = max(16384, int(max_output_bytes or MAX_SHELL_STREAM_BYTES))

    def _reader():
        try:
            while True:
                buf = proc.stdout.read(8192)
                if not buf:
                    break
                remaining = byte_cap - state["bytes"]
                if remaining > 0:
                    chunks.append(buf[:remaining])
                state["bytes"] += len(buf)
                if state["bytes"] > byte_cap:
                    state["capped"] = True
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except OSError:
                        pass
                    break
        except Exception:
            pass

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()

    deadline = time.monotonic() + max(1.0, min(600.0, float(timeout or 120)))
    timed_out = False
    try:
        while proc.poll() is None:
            if state["capped"]:
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    proc.wait(timeout=2.0)
                break
            if cancel is not None and hasattr(cancel, "is_set") and cancel.is_set():
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=2)
                raise ToolError("Command aborted.")
            if time.monotonic() > deadline:
                timed_out = True
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=2)
                break
            time.sleep(0.02)
        reader_thread.join(timeout=2.0)
        text_out = b"".join(chunks).decode("utf-8", errors="replace")
        if timed_out:
            return 124, text_out + ("\n[Timed out after %ds]" % int(timeout))
        if state["capped"]:
            rc = proc.returncode if proc.returncode not in (None, 0) else 0
            return rc, text_out + "\n[Output stream capped at 256 KB; narrow command with head, rg, jq, or targeted test flags]"
        return proc.returncode, text_out
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass


def make_bash_scoped_tool(runtime_ctx):
    """Build ``bash_scoped`` for ``builder`` and ``debugger``."""

    def _run_bash_scoped(command, timeout=120):
        """Execute a shell command in the workspace with credentials stripped from env."""
        try:
            check_abort(runtime_ctx)
            if not command or not str(command).strip():
                return "Error: command must be non-empty."
            cfg = runtime_ctx.get("config") or {}
            refusal = calibrate_bash_command(command, runtime_ctx["cwd"], config=cfg)
            if refusal:
                return refusal
            if eval_enforced(cfg) or bool(cfg.get("enforce_bash_recon_governor", False)):
                max_consec = int(cfg.get("bash_recon_max_consecutive", 2))
                if max_consec > 0 and is_pure_recon_shell_command(command):
                    consec = int(runtime_ctx.get("_consecutive_bash_recon") or 0) + 1
                    runtime_ctx["_consecutive_bash_recon"] = consec
                    if consec > max_consec:
                        return (
                            "Error [RECON_REDIRECT]: %d consecutive read-only shell inspection commands "
                            "(`sed`/`grep`/`cat`/`find`) detected. Stop reading files sequentially via "
                            "`bash_scoped`: emit parallel `read_slice`, `grep`, `ast_search`, and `find` "
                            "tool calls in a single turn (up to 8 run concurrently with exact line numbers), "
                            "or run an executable test/script if verifying behavior." % consec
                        )
                else:
                    runtime_ctx["_consecutive_bash_recon"] = 0
            if bool(cfg.get("eval_preserve_git_diff", False)) and _EVAL_GIT_HISTORY_RE.search(str(command)):
                return (
                    "Error: git history/diff-erasing commands (git commit, git reset --hard, "
                    "git checkout --, git clean -fd) are blocked to preserve workspace diff integrity. "
                    "Leave your verified edits cleanly in the working tree."
                )
            protected = set()
            before_hashes = {}
            if bool(cfg.get("protect_baseline_tests", True)):
                protected = load_protected_paths(cwd=runtime_ctx["cwd"], config=cfg)
                hit_rel = _check_shell_protected_write(str(command), protected)
                if hit_rel:
                    return (
                        "Error: Write denied via shell: %r is a protected baseline test file. "
                        "Fix the implementation under test instead of modifying existing tests; "
                        "put scratch verification scripts in /tmp/." % hit_rel
                    )
                if protected:
                    before_hashes = _snapshot_protected_hashes(runtime_ctx["cwd"], protected)
            code, output = _execute_scrubbed_shell(
                command=command,
                cwd=runtime_ctx["cwd"],
                timeout=timeout,
                cancel=runtime_ctx.get("cancel"),
                home_dir=runtime_ctx.get("home_dir"),
            )
            reverted = _restore_mutated_protected(runtime_ctx["cwd"], before_hashes) if before_hashes else []
            formatted = "[exit_code=%d]\n%s" % (code, output.rstrip())
            if reverted:
                formatted = (
                    "Error: Protected baseline test file(s) %s were modified by shell command and "
                    "automatically reverted to HEAD. Do NOT modify baseline tests; fix the "
                    "implementation under test instead.\n%s"
                    % (", ".join(reverted), formatted)
                )
                code = 1
            return finalize_tool_output(
                "bash_scoped",
                formatted,
                runtime_ctx,
                is_error=(code != 0),
            )
        except ToolError as exc:
            return "Error: %s" % exc

    return TOOL(
        name="bash_scoped",
        description=(
            "Run a non-interactive shell command (tests, linters, python3 scripts) in the workspace. "
            "Secret API keys are stripped from the child environment."
        ),
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Shell command to execute."},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 120, max 600)."},
            },
            "required": ["command"],
        },
        fn=_run_bash_scoped,
    )


def make_run_checks_tool(runtime_ctx):
    """Build ``verifier``'s non-mutating ``run_checks`` tool.

    Snapshots the git tree before running the check command and automatically rolls back any
    unexpected workspace file modifications so ``verifier`` can never edit application source.
    """

    def _run_checks(command, timeout=120):
        """Execute verification checks while enforcing zero net workspace file mutations."""
        try:
            check_abort(runtime_ctx)
            cmd_str = str(command or "").strip()
            if not cmd_str:
                return "Error: command must be non-empty."
            if _DESTRUCTIVE_VERIFIER_RE.search(cmd_str):
                return "Error: run_checks forbids mutating shell/git commands in verifier mode."

            cwd = runtime_ctx["cwd"]
            cfg = runtime_ctx.get("config") or {}
            enforced = eval_enforced(cfg)
            if enforced and _whole_repo_go_test(cmd_str):
                # V4c Slice E: a whole-repository Go run costs minutes and gigabytes of build
                # output; the verifier only needs the packages the change touches.
                return (
                    "Error: run_checks refuses 'go test ./...' in this session. Run the narrowest "
                    "target that covers the changed code, for example 'go test ./path/to/pkg -run TestName'."
                )
            scratch_dir = _verifier_scratch_dir(cwd) if enforced else None
            pre_tree = snapshot_tree(cwd)
            code, output = _execute_scrubbed_shell(
                command=cmd_str,
                cwd=cwd,
                timeout=timeout,
                cancel=runtime_ctx.get("cancel"),
                scratch_dir=scratch_dir,
            )
            if scratch_dir:
                _enforce_scratch_quota(scratch_dir, cfg.get("verifier_scratch_quota_mb", 512))
            post_tree = snapshot_tree(cwd)
            revert_note = ""
            if pre_tree and post_tree and pre_tree != post_tree:
                restored = restore_tree(cwd, pre_tree)
                if restored:
                    revert_note = "\n[Verifier Guard: reverted %d unintended file side-effects]" % len(restored)

            formatted = "[exit_code=%d]\n%s%s" % (code, output.rstrip(), revert_note)
            return finalize_tool_output("run_checks", formatted, runtime_ctx, is_error=(code != 0))
        except ToolError as exc:
            return "Error: %s" % exc

    return TOOL(
        name="run_checks",
        description=(
            "Run verification commands (unittest, pytest, ruff, mypy, smoke checks) without mutating "
            "application source files."
        ),
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Test or check command to run."},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 120)."},
            },
            "required": ["command"],
        },
        fn=_run_checks,
    )


def make_git_diff_tool(runtime_ctx):
    """Build ``verifier``'s ``git_diff`` inspection tool."""

    def _run_git_diff(base_tree=None, paths=None):
        """Return the unified git diff against ``base_tree`` (or ``HEAD``)."""
        check_abort(runtime_ctx)
        ref = base_tree or runtime_ctx.get("base_tree_hash")
        diff_text = diff_unified_since_tree(runtime_ctx["cwd"], base_tree=ref, paths=paths)
        if not diff_text.strip():
            return "(no workspace diff against %s)" % (ref or "HEAD")
        return finalize_tool_output("git_diff", diff_text, runtime_ctx)

    tool = TOOL(
        name="git_diff",
        description="Inspect the unified git diff of workspace changes against base_tree or HEAD.",
        parameters={
            "type": "object",
            "properties": {
                "base_tree": {"type": "string", "description": "Optional git tree/commit hash to diff from."},
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional subset of relative file paths.",
                },
            },
        },
        fn=_run_git_diff,
    )
    tool.concurrent_safe = True
    return tool
