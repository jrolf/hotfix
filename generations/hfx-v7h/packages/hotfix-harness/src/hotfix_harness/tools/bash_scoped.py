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
from hotfix_harness.tools.common import (
    ToolError,
    check_abort,
    finalize_tool_output,
    load_protected_paths,
    resolve_scratch_root,
    resolve_workspace_path,
    rewrite_shell_tmp_to_scratch,
    bump_workspace_epoch,
    workspace_epoch,
)
from hotfix_harness.tools.toolchain import prepend_toolchain_path


_DESTRUCTIVE_VERIFIER_GIT_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:git\s+(?:checkout|reset|clean|commit|push|merge|rebase)|sed\s+-i|perl\s+-i)\b"
)
_DESTRUCTIVE_VERIFIER_FS_RE = re.compile(r"(?:^|[;&|]\s*)(?:rm|mv|cp)\b")


def _is_forbidden_verifier_command(cmd_str, scratch_dir=None):
    """Return True when ``cmd_str`` mutates git history or non-scratch workspace files.

    Git history mutations and in-place ``sed -i`` / ``perl -i`` are always forbidden in
    verifier mode. File commands (``rm``, ``mv``, ``cp``) are permitted ONLY when every
    explicit file operand on that subcommand targets ``/tmp``, ``/private/tmp``, ``$TMPDIR``,
    or ``scratch_dir`` (the workspace git tree is additionally protected by ``snapshot_tree``
    + ``restore_tree``).
    """
    raw = str(cmd_str or "").strip()
    if not raw:
        return False
    if _DESTRUCTIVE_VERIFIER_GIT_RE.search(raw):
        return True
    if not _DESTRUCTIVE_VERIFIER_FS_RE.search(raw):
        return False

    allowed_prefixes = ["/tmp/", "/private/tmp/", "$TMPDIR/", "${TMPDIR}/"]
    if scratch_dir:
        s_abs = os.path.abspath(scratch_dir).rstrip("/") + "/"
        s_real = os.path.realpath(scratch_dir).rstrip("/") + "/"
        allowed_prefixes.extend([s_abs, s_real])

    for sub in re.split(r"[;&|]+", raw):
        seg = sub.strip()
        if not re.match(r"^(?:rm|mv|cp)\b", seg):
            continue
        try:
            toks = shlex.split(seg)
        except ValueError:
            return True
        operands = [t for t in toks[1:] if not t.startswith("-")]
        if not operands:
            return True
        for op in operands:
            norm_op = op.rstrip("/") + "/" if op in ("/tmp", "/private/tmp") else op
            if not any(norm_op.startswith(pfx) for pfx in allowed_prefixes):
                return True
    return False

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


def _forge_path_tokens(command):
    """Return every ``@forge/<version>[/subpath]`` token in ``command``, in order.

    Shell commands reach the forge as plain text, so the lease has to run before the
    command does: each token is rewritten to the real build path only after
    ``resolve_workspace_path`` has approved it. Quoted and unquoted forms are both matched
    because a path may sit inside a quoted argument or stand alone as a ``cd`` target.
    """
    found = []
    for match in _FORGE_TOKEN_RE.finditer(str(command or "")):
        token = match.group(0).rstrip("/")
        if token not in found:
            found.append(token)
    return found


def translate_forge_paths(command, runtime_ctx):
    """Return ``command`` with every ``@forge/`` token replaced by its leased absolute path.

    A forge is an inert side-by-side build, and the lease in ``resolve_workspace_path`` is
    what makes editing one safe: it refuses the running build, the forge manifest, and the
    constitutional frozen paths. Resolving the same lease here, before the shell starts,
    means a test command can name ``@forge/<version>/`` instead of an absolute home path,
    and an illegal target fails with a clear ``ToolError`` rather than a shell exit code.

    There is deliberately no read-only fallback. A label that the write lease refuses names
    something the shell must not touch either (`@self/` is the way to read the live tree),
    so the refusal is the answer instead of a silent downgrade.
    """
    raw = str(command or "")
    if "@forge/" not in raw:
        return raw
    translated = raw
    for token in _forge_path_tokens(raw):
        target, _label = resolve_workspace_path(
            runtime_ctx.get("cwd") or os.getcwd(),
            token,
            allow_forge_write=True,
            home_dir=runtime_ctx.get("home_dir"),
        )
        translated = translated.replace(token, target)
    return translated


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
# Recursive scanners and how they take a search root. ``always`` scanners recurse by
# default; ``flag`` scanners recurse only with one of the listed short flags (or the
# ``--recursive`` long flag). ``pattern_first`` scanners take a pattern before any root.
_RECURSIVE_SCANNERS = {
    "grep": {"recurse": "flag", "flags": "rR", "pattern_first": True},
    "egrep": {"recurse": "flag", "flags": "rR", "pattern_first": True},
    "fgrep": {"recurse": "flag", "flags": "rR", "pattern_first": True},
    "rg": {"recurse": "always", "pattern_first": True},
    "ag": {"recurse": "always", "pattern_first": True},
    "fd": {"recurse": "always", "pattern_first": True},
    "find": {"recurse": "always", "pattern_first": False},
    "du": {"recurse": "always", "pattern_first": False},
    "ls": {"recurse": "flag", "flags": "R", "pattern_first": False},
}
# Wrappers that run the next word as the real command.
_COMMAND_WRAPPERS = ("sudo", "nice", "time", "command", "exec", "nohup")
_INTERNAL_META_PROBE_RE = re.compile(r"(?:^|[\s/'\"])(?:\.hotfix|\.tfc|\.sage_baseline_tests\.json)(?:$|[\s/'\"])")
_HOST_PIP_MUTATION_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:(?:(?:python3?|py)\s+-m\s+pip|pip3?|conda)\s+(?:install|uninstall)\b|(?:python3?|py)\s+setup\.py\s+(?:install|develop)\b)"
)
_SITE_PACKAGES_MUTATE_RE = re.compile(
    r"(?:site-packages|dist-packages)[^\n;&|]*|"
    r"(?:cp|mv|rm|tee|patch|sed\s+-[a-zA-Z]*i|perl\s+-[a-zA-Z]*i|>>?)[^\n;&|]*(?:site-packages|dist-packages)"
)
_HOST_BENCHMARK_SCAN_RE = re.compile(
    r"(?:\b(?:find|grep|rg|ls|cat|head|tail)\b[^\n;&|]*(?:/var/folders|/Users/|/home/|/opt/|/Library/|sage_raw|test_data\.h5|eval-vault))|"
    r"(?:\b(?:find|grep|rg)\b[^\n;&|]*(?:\.\./\.\.|~|\$HOME)[^\n;&|]*(?:sage_[a-z]+_\d+|scicode|bigcodebench|livecodebench|swe_bench))"
)
_INPLACE_EDIT_RE = re.compile(r"\b(?:sed|perl)\s+-[a-zA-Z]*i\b")
_FIND_MUTATE_RE = re.compile(r"(?:-exec\b|-delete\b|\bxargs\s+(?:rm|mv|cp|sed|perl|python|python3|pytest)\b)")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")
_NULL_REDIRECT_RE = re.compile(r"(?:[12]?\s*>\s*/dev/null|2\s*>&\s*1|&>\s*/dev/null)")
# One ``@forge/<version>[/subpath]`` label in a shell command. The version part repeats the
# forge slug rule, so a malformed label never reaches the resolver as a filesystem join.
_FORGE_TOKEN_RE = re.compile(r"@forge/[A-Za-z0-9][A-Za-z0-9._-]{0,48}(?:/[^\s'\";&|()<>]*)?")

_RECON_PASSIVE_VERBS = frozenset({"cd", "pwd", "echo", "printf", "true", "false"})
_RECON_READ_VERBS = frozenset({
    "ls",
    "find",
    "fd",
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
    "realpath",
    "dirname",
    "basename",
    "xxd",
    "hexdump",
    "strings",
    "diff",
    "tree",
})
_READONLY_GIT_SUBCMDS = frozenset(
    {"grep", "log", "show", "diff", "status", "ls-files", "rev-parse", "branch", "check-ignore", "describe"}
)


def strip_noop_leading_cd(command, cwd=None):
    """Strip a leading no-op ``cd <cwd> &&`` or ``cd "$(pwd)" &&`` prefix before execution and tracing."""
    raw = str(command or "").strip()
    if not raw or not raw.startswith("cd "):
        return raw
    match = re.match(r"^cd\s+([^\n;&|]+?)\s*(?:&&|;)\s*(.+)$", raw, re.DOTALL)
    if not match:
        return raw
    target = match.group(1).strip().strip("'\"")
    rest = match.group(2).strip()
    if target in (".", "$(pwd)", "`pwd`", "$PWD", "${PWD}"):
        return rest
    if cwd:
        try:
            if os.path.realpath(os.path.abspath(target)) == os.path.realpath(os.path.abspath(cwd)):
                return rest
        except OSError:
            pass
    return raw


def _split_shell_segments_quote_aware(cmd_str):
    """Split ``cmd_str`` on unquoted ``&&``, ``||``, ``;``, ``|``, or newline boundaries."""
    segments = []
    buf = []
    quote = None
    escaped = False
    idx = 0
    length = len(cmd_str)
    while idx < length:
        ch = cmd_str[idx]
        if escaped:
            buf.append(ch)
            escaped = False
            idx += 1
            continue
        if ch == "\\" and quote != "'":
            buf.append(ch)
            escaped = True
            idx += 1
            continue
        if quote is not None:
            if ch == quote:
                quote = None
            buf.append(ch)
            idx += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            idx += 1
            continue
        two = cmd_str[idx:idx + 2]
        if two in ("&&", "||"):
            segments.append("".join(buf))
            buf = []
            idx += 2
            continue
        if ch in (";", "|", "\n"):
            segments.append("".join(buf))
            buf = []
            idx += 1
            continue
        buf.append(ch)
        idx += 1
    segments.append("".join(buf))
    return segments


def _has_real_file_redirect(cmd_str):
    """Return True when ``cmd_str`` contains an unquoted ``>`` or ``>>`` outside ``/dev/null`` and ``2>&1``."""
    stripped = _NULL_REDIRECT_RE.sub(" ", str(cmd_str or ""))
    quote = None
    escaped = False
    for ch in stripped:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote != "'":
            escaped = True
            continue
        if quote is not None:
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            continue
        if ch == ">":
            return True
    return False


def is_pure_recon_shell_command(command):
    """Return True when ``command`` is a pure read-only shell file-inspection pipeline.

    Normalizes ``2>/dev/null``, ``>/dev/null``, and ``2>&1`` first, splits segments with
    quote awareness so regex ``|`` alternation inside ``grep`` patterns is never misread
    as a shell pipe, treats trailing ``head``/``tail``/``wc``/``sort`` stages as passive
    inspection, and strictly exempts ``./tb_exec``, heredocs (``<<``), real file redirects,
    compilers, interpreters, and test runners.
    """
    cmd_str = str(command or "").strip()
    if not cmd_str:
        return False
    if "tb_exec" in cmd_str or "<<" in cmd_str:
        return False
    if _INPLACE_EDIT_RE.search(cmd_str) or _FIND_MUTATE_RE.search(cmd_str):
        return False
    if _has_real_file_redirect(cmd_str):
        return False

    normalized = _NULL_REDIRECT_RE.sub(" ", cmd_str)
    segments = _split_shell_segments_quote_aware(normalized)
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
        if verb == "xargs" and len(tokens) >= 2:
            sub_verb = os.path.basename(tokens[1]).lower()
            if sub_verb in _RECON_READ_VERBS:
                saw_read_verb = True
                continue
            return False
        if verb in _RECON_READ_VERBS:
            saw_read_verb = True
        elif verb in _RECON_PASSIVE_VERBS:
            continue
        else:
            return False
    return saw_read_verb


def format_recon_redirect_suggestions(command, cwd=None):
    """Extract concrete native tool call suggestions for the files and patterns in ``command``."""
    cleaned = _NULL_REDIRECT_RE.sub(" ", strip_noop_leading_cd(command, cwd=cwd))
    suggestions = []
    for raw_seg in _split_shell_segments_quote_aware(cleaned):
        seg = raw_seg.strip().lstrip("(").rstrip(")").strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg)
        except ValueError:
            continue
        while tokens and _ENV_ASSIGN_RE.match(tokens[0]):
            tokens.pop(0)
        if not tokens:
            continue
        verb = os.path.basename(tokens[0]).lower()
        if verb in ("grep", "egrep", "fgrep", "rg"):
            pat = None
            paths = []
            idx = 1
            while idx < len(tokens):
                tok = tokens[idx]
                if tok in ("-e", "-f", "--include", "--exclude", "-m", "-A", "-B", "-C") and idx + 1 < len(tokens):
                    if tok == "-e" and pat is None:
                        pat = tokens[idx + 1]
                    idx += 2
                    continue
                if tok.startswith("-"):
                    idx += 1
                    continue
                if pat is None:
                    pat = tok
                else:
                    paths.append(tok)
                idx += 1
            if pat:
                target_p = paths[0] if paths else "."
                suggestions.append("grep(pattern=%r, path=%r, mode='files_only')" % (pat, target_p))
        elif verb == "sed" and len(tokens) >= 3:
            rng_m = None
            file_arg = tokens[-1]
            for tok in tokens[1:-1]:
                m = re.match(r"^(\d+),(\d+)p$", tok)
                if m:
                    rng_m = (int(m.group(1)), int(m.group(2)))
            if not file_arg.startswith("-"):
                if rng_m:
                    suggestions.append(
                        "read_slice(path=%r, start_line=%d, end_line=%d)" % (file_arg, rng_m[0], rng_m[1])
                    )
                else:
                    suggestions.append("read_slice(path=%r)" % file_arg)
        elif verb in ("cat", "head", "tail", "nl") and len(tokens) >= 2:
            file_candidates = [t for t in tokens[1:] if not t.startswith("-") and not t.isdigit()]
            for fc in file_candidates[:2]:
                suggestions.append("read_slice(path=%r, start_line=1, end_line=140)" % fc)
        elif verb in ("find", "fd"):
            name_pat = "*"
            base_p = "."
            for idx, tok in enumerate(tokens[1:], start=1):
                if tok == "-name" and idx + 1 < len(tokens):
                    name_pat = tokens[idx + 1]
                elif idx == 1 and not tok.startswith("-"):
                    base_p = tok
            suggestions.append("find(pattern=%r, path=%r)" % (name_pat, base_p))
        elif verb == "ls":
            dirs = [t for t in tokens[1:] if not t.startswith("-")]
            suggestions.append("ls(path=%r)" % (dirs[0] if dirs else "."))

    deduped = []
    for item in suggestions:
        if item not in deduped:
            deduped.append(item)
    return deduped[:4]


def parse_simple_unscoped_shell_grep(command, cwd=None):
    """Parse a simple unscoped recursive ``grep`` command so it can run via native ``grep``.

    Recognizes single-pipeline ``grep -r[niFwElc]* <pattern> [path] [2>/dev/null] [| head [-n N]]``
    with NO ``--include`` / ``--exclude`` filter, NO compound ``;`` / ``&&`` / ``||`` commands,
    and NO non-head pipe filters. Anything uncertain returns ``None`` so bash runs unchanged.
    """
    raw = strip_noop_leading_cd(command, cwd=cwd).strip()
    if not raw or "tb_exec" in raw or "<<" in raw or _has_real_file_redirect(raw):
        return None
    cleaned = _NULL_REDIRECT_RE.sub(" ", raw).strip()
    # Reject compound `;`, `&&`, `||`, or subshells `$()` / backticks.
    for ch_seq in ("&&", "||", ";", "\n", "$(", "`"):
        if ch_seq in cleaned:
            return None

    pipe_parts = _split_shell_segments_quote_aware(cleaned)
    if len(pipe_parts) > 2:
        return None
    limit = 60
    if len(pipe_parts) == 2:
        tail_seg = pipe_parts[1].strip()
        try:
            tail_toks = shlex.split(tail_seg)
        except ValueError:
            return None
        if not tail_toks or os.path.basename(tail_toks[0]).lower() != "head":
            return None
        if len(tail_toks) == 2 and re.match(r"^-\d+$", tail_toks[1]):
            limit = max(1, min(150, int(tail_toks[1][1:])))
        elif len(tail_toks) == 3 and tail_toks[1] == "-n" and tail_toks[2].isdigit():
            limit = max(1, min(150, int(tail_toks[2])))
        elif len(tail_toks) > 1:
            return None

    try:
        tokens = shlex.split(pipe_parts[0].strip())
    except ValueError:
        return None
    if len(tokens) < 2 or os.path.basename(tokens[0]).lower() not in ("grep", "egrep", "fgrep"):
        return None

    verb = os.path.basename(tokens[0]).lower()
    recursive = False
    case_insensitive = False
    fixed_strings = verb == "fgrep"
    extended_re = verb == "egrep"
    mode = "content"
    pattern = None
    paths = []

    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok.startswith("--"):
            if tok in ("--recursive",):
                recursive = True
                idx += 1
                continue
            # If `--include` / `--exclude` or other long flags are already set, it is scoped or specialized.
            return None
        if tok == "-e" and idx + 1 < len(tokens):
            if pattern is not None:
                return None
            pattern = tokens[idx + 1]
            idx += 2
            continue
        if tok in ("-m", "-A", "-B", "-C") and idx + 1 < len(tokens):
            if tok == "-m" and tokens[idx + 1].isdigit():
                limit = max(1, min(150, int(tokens[idx + 1])))
                idx += 2
                continue
            return None
        if tok.startswith("-") and len(tok) > 1:
            flags = tok[1:]
            for fl in flags:
                if fl in ("r", "R"):
                    recursive = True
                elif fl == "i":
                    case_insensitive = True
                elif fl == "F":
                    fixed_strings = True
                elif fl == "E":
                    extended_re = True
                elif fl == "l":
                    mode = "files_only"
                elif fl == "c":
                    mode = "count"
                elif fl in ("n", "H", "I", "s"):
                    continue
                else:
                    return None
            idx += 1
            continue
        if pattern is None:
            pattern = tok
        else:
            paths.append(tok)
        idx += 1

    if not recursive or pattern is None or len(paths) > 1:
        return None
    target_path = paths[0] if paths else "."
    if os.path.isabs(target_path):
        if cwd:
            cwd_real = os.path.realpath(os.path.abspath(cwd))
            tgt_real = os.path.realpath(os.path.abspath(target_path))
            if tgt_real == cwd_real:
                target_path = "."
            elif tgt_real.startswith(cwd_real + os.sep):
                target_path = os.path.relpath(tgt_real, cwd_real)
            else:
                return None
        else:
            return None

    # Basic BRE `\|` alternation in plain `grep` (not `-E` / `-F`) maps cleanly to `|` in ripgrep.
    rg_pattern = pattern
    if not fixed_strings and not extended_re and r"\|" in rg_pattern:
        rg_pattern = rg_pattern.replace(r"\|", "|")

    return {
        "pattern": rg_pattern,
        "path": target_path,
        "mode": mode,
        "case_insensitive": case_insensitive,
        "fixed_strings": fixed_strings,
        "limit": limit,
    }


def handle_inplace_shell_edit(command, runtime_ctx):
    """Intercept ``sed -i`` / ``perl -i`` on workspace files; rewrite plain literals via ``edit`` or redirect.

    Leaves ``/tmp``, ``/private/tmp``, ``$TMPDIR``, ``@scratch``, and ``./tb_exec`` commands untouched
    so scratch-file tweaks and container commands continue normally.
    """
    raw = strip_noop_leading_cd(command, cwd=runtime_ctx.get("cwd")).strip()
    if not raw or "tb_exec" in raw or not _INPLACE_EDIT_RE.search(raw):
        return None

    cwd = runtime_ctx["cwd"]
    scratch_root = runtime_ctx.get("scratch_root") or resolve_scratch_root(config=runtime_ctx.get("config"))
    scratch_prefixes = ["/tmp/", "/private/tmp/", "$TMPDIR/", "${TMPDIR}/", "@scratch/"]
    if scratch_root:
        scratch_prefixes.append(os.path.abspath(scratch_root).rstrip("/") + "/")
        scratch_prefixes.append(os.path.realpath(scratch_root).rstrip("/") + "/")

    # Check single-segment `sed -i [''] 's/old/new/[g]' <path>` for safe literal rewrite.
    segs = _split_shell_segments_quote_aware(raw)
    target_rel = None
    if len(segs) == 1:
        try:
            toks = shlex.split(segs[0].strip())
        except ValueError:
            toks = []
        if len(toks) >= 3 and os.path.basename(toks[0]).lower() in ("sed", "perl"):
            file_tok = toks[-1]
            if any(file_tok.startswith(pfx) for pfx in scratch_prefixes):
                return None
            cand_abs = file_tok if os.path.isabs(file_tok) else os.path.join(cwd, file_tok)
            cwd_real = os.path.realpath(os.path.abspath(cwd))
            cand_real = os.path.realpath(os.path.abspath(cand_abs))
            if cand_real.startswith(cwd_real + os.sep) and os.path.isfile(cand_real):
                target_rel = os.path.relpath(cand_real, cwd_real).replace(os.sep, "/")
                # Attempt safe literal rewrite for `sed -i [''] 's<delim>old<delim>new<delim>[g]' file`
                if os.path.basename(toks[0]).lower() == "sed":
                    expr_tok = toks[-2]
                    if len(expr_tok) >= 4 and expr_tok[0] == "s" and expr_tok[1] in ("/", "|", "#", ":"):
                        delim = expr_tok[1]
                        parts = expr_tok[2:].split(delim)
                        if len(parts) == 3 and parts[2] in ("", "g"):
                            old_lit, new_lit, flags = parts
                            regex_meta = any(ch in old_lit for ch in r".^$*+?[](){}\\" ) or any(
                                ch in new_lit for ch in ("\\", "&")
                            )
                            if old_lit and not regex_meta:
                                from hotfix_harness.tools.edit import make_edit_tool

                                with open(cand_real, "r", encoding="utf-8", errors="replace") as handle:
                                    src_txt = handle.read()
                                occ = src_txt.count(old_lit)
                                if occ == 1 or (occ > 1 and flags == "g"):
                                    if occ == 1:
                                        edit_out = make_edit_tool(runtime_ctx).fn(
                                            path=target_rel,
                                            edits=[{"oldText": old_lit, "newText": new_lit}],
                                        )
                                    else:
                                        edit_out = make_edit_tool(runtime_ctx).fn(
                                            path=target_rel,
                                            edits=[{"oldText": src_txt, "newText": src_txt.replace(old_lit, new_lit)}],
                                        )
                                    notice = (
                                        "[Rewritten in-place sed to edit(path=%r, edits=[{\"oldText\": %r, \"newText\": %r}])]\n"
                                        % (target_rel, old_lit[:60], new_lit[:60])
                                    )
                                    return "[exit_code=0]\n" + notice + str(edit_out)
    # Check if EVERY sed/perl -i segment in a compound command targets scratch (/tmp); if so, allow!
    saw_workspace_inplace = False
    for seg in segs:
        if not _INPLACE_EDIT_RE.search(seg):
            continue
        try:
            stoks = shlex.split(seg.strip())
        except ValueError:
            saw_workspace_inplace = True
            break
        if not stoks:
            continue
        ftok = stoks[-1]
        if any(ftok.startswith(pfx) for pfx in scratch_prefixes):
            continue
        saw_workspace_inplace = True
        if target_rel is None and not ftok.startswith("-"):
            target_rel = ftok

    if not saw_workspace_inplace:
        return None

    hint_path = target_rel or "<workspace_file>"
    return (
        "Error [INPLACE_EDIT_REDIRECT]: In-place `sed -i` / `perl -i` on workspace files bypasses "
        "path-lease and undo snapshots. Call `edit(path=%r, edits=[{\"oldText\": \"...\", \"newText\": \"...\"}])` "
        "directly instead (scratch files under `/tmp/` remain allowed)." % hint_path
    )


def _scan_root_indexes(name, args):
    """Return the positions in ``args`` that are search roots of a recursive scanner.

    An empty list means the scanner was given no root and searches the current dir.
    Positions (not values) matter to ``rewrite_root_scan``, which must replace a root
    without touching an identical-looking search pattern such as ``grep -r / /``.
    """
    spec = _RECURSIVE_SCANNERS[name]
    if name == "find":
        indexes = []
        for position, arg in enumerate(args):
            if arg.startswith("-") or arg in ("(", ")", "!"):
                break
            indexes.append(position)
        return indexes
    positional = [position for position, arg in enumerate(args) if not arg.startswith("-")]
    explicit_pattern = any(a in ("-e", "-f", "--regexp", "--file") or a.startswith("--regexp=") for a in args)
    if spec["pattern_first"] and not explicit_pattern:
        return positional[1:]
    return positional


def _scan_roots(name, args):
    """Return the search roots a recursive scanner was given (empty means "current dir")."""
    return [args[position] for position in _scan_root_indexes(name, args)]


def _is_recursive(name, args):
    """Return True when this scanner invocation walks directories recursively."""
    spec = _RECURSIVE_SCANNERS[name]
    if spec["recurse"] == "always":
        return True
    for arg in args:
        if arg in ("--recursive", "--dereference-recursive"):
            return True
        if arg.startswith("-") and not arg.startswith("--"):
            if any(flag in arg[1:] for flag in spec["flags"]):
                return True
    return False


def _resolve_scan_path(path, here):
    """Resolve a scan root like the shell would: expand ``~``/``$HOME``, join relative paths to ``here``."""
    expanded = os.path.expanduser(path.replace("$HOME", "~").replace("${HOME}", "~"))
    if not os.path.isabs(expanded):
        expanded = os.path.join(here, expanded)
    return os.path.realpath(expanded)


def recursive_scan_refusal(command, cwd):
    """Return a refusal when ``command`` recursively scans ``/`` or the home directory, else ``""``.

    A recursive ``grep -r`` / ``rg`` / ``find`` / ``fd`` / ``ag`` / ``du`` / ``ls -R``
    rooted at the filesystem root or the user's home walks every file on the machine,
    can run for many minutes, and ignores the project entirely. Roots are resolved like
    the shell would: ``~`` and ``$HOME`` expand, relative roots join the working
    directory, ``cd`` earlier in the same command moves that directory, and a scanner
    given no root searches the working directory. Nothing personal is hardcoded: home
    is whatever ``~`` expands to for the current user.

    Example: ``recursive_scan_refusal("grep -r TODO ~", "/repo")`` returns a refusal;
    ``recursive_scan_refusal("grep -rn TODO src", "/repo")`` returns ``""``.
    """
    home = os.path.realpath(os.path.expanduser("~"))
    forbidden = {os.path.realpath(os.sep), home}
    here = os.path.realpath(str(cwd or "."))

    def resolve(path):
        return _resolve_scan_path(path, here)

    for segment in _split_shell_segments_quote_aware(str(command or "")):
        try:
            tokens = shlex.split(segment)
        except ValueError:
            continue
        while tokens and ("=" in tokens[0] and not tokens[0].startswith("-") or tokens[0] in _COMMAND_WRAPPERS):
            tokens = tokens[1:]
        if not tokens:
            continue
        name = os.path.basename(tokens[0])
        args = tokens[1:]
        if name == "cd":
            here = resolve(args[0]) if args else home
            continue
        if name not in _RECURSIVE_SCANNERS or not _is_recursive(name, args):
            continue
        roots = _scan_roots(name, args) or ["."]
        for root in roots:
            if resolve(root) in forbidden:
                return (
                    "Error: Unpruned recursive scan of %s is blocked: `%s` would walk every file on "
                    "the machine and may never finish. Use the `grep` tool with a project subpath "
                    "(for example path=\"src\"), or scope the command to a directory inside the workspace."
                    % ("the home directory" if resolve(root) == home else "the filesystem root", segment.strip())
                )
    return ""


# V7h Bounded Execution helpers. Every helper is inert unless ``_run_bash_scoped``
# calls it, and ``enable_bounded_execution=False`` stops it from calling any.

# Commands whose first word is itself a test runner.
_CHECK_RUNNER_WORDS = frozenset({"pytest", "py.test", "jest", "mocha", "vitest", "ctest", "phpunit", "rspec"})
# Launchers that run the words after ``run`` as the real command (``uv run pytest``).
_CHECK_LAUNCHERS = frozenset({"uv", "poetry", "pipenv", "pdm"})
# Tools whose ``test`` / ``check`` subcommand is a test run.
_CHECK_SUBCOMMANDS = {
    "go": ("test",),
    "cargo": ("test",),
    "mvn": ("test",),
    "mvnw": ("test",),
    "gradle": ("test",),
    "gradlew": ("test",),
    "make": ("test", "check"),
}
_PYTHON_WORD_RE = re.compile(r"^python[0-9.]*$")


def _segment_runs_checks(segment):
    """Return True when one shell segment starts a test runner (not merely mentions one)."""
    try:
        tokens = shlex.split(segment)
    except ValueError:
        tokens = segment.split()
    # Peel env assignments, wrappers like ``time``, and launchers like ``uv run``.
    while tokens:
        word = os.path.basename(tokens[0])
        if _ENV_ASSIGN_RE.match(tokens[0]) or word in _COMMAND_WRAPPERS:
            tokens = tokens[1:]
        elif word in ("npx", "bunx"):
            tokens = tokens[1:]
        elif word in _CHECK_LAUNCHERS and tokens[1:2] == ["run"]:
            # ``uv run pytest`` runs pytest; ``uv pip install`` is not a launcher call.
            tokens = tokens[2:]
        else:
            break
    if not tokens:
        return False
    first = os.path.basename(tokens[0]).lower()
    rest = tokens[1:]
    if first in _CHECK_RUNNER_WORDS:
        return True
    if _PYTHON_WORD_RE.match(first):
        return len(rest) >= 2 and rest[0] == "-m" and rest[1] in ("pytest", "unittest")
    if first in _CHECK_SUBCOMMANDS:
        return any(word in _CHECK_SUBCOMMANDS[first] for word in rest)
    if first in ("npm", "yarn", "pnpm"):
        if rest[:1] == ["test"]:
            return True
        return rest[:2] == ["run", "test"]
    return False


def classify_command_intent(command):
    """Classify a shell command as ``"check"``, ``"explore"``, or ``"other"`` for V7h wall caps.

    ``check`` is a test run (``tb_exec`` anywhere, or any segment that starts a test runner
    such as ``pytest``, ``python -m unittest``, ``go test``, ``npm test``, ``make test``).
    ``explore`` is a pure read-only inspection (``is_pure_recon_shell_command``). Everything
    else is ``other``; plain ``python script.py`` lands here on purpose, so a cold import
    is never killed by the short explore cap.

    Example: ``classify_command_intent("pytest -x tests")`` is ``"check"``;
    ``classify_command_intent("grep -rn foo src")`` is ``"explore"``;
    ``classify_command_intent("python s.py")`` is ``"other"``.
    """
    cmd_str = str(command or "")
    if "tb_exec" in cmd_str:
        return "check"
    for segment in _split_shell_segments_quote_aware(cmd_str):
        if _segment_runs_checks(segment.strip()):
            return "check"
    if is_pure_recon_shell_command(cmd_str):
        return "explore"
    return "other"


def _bounded_setting(config, key):
    """Read a V7h key from ``config``, falling back to the ``DEFAULT_CONFIG`` value."""
    from hotfix_harness.config import DEFAULT_CONFIG

    cfg = config or {}
    if key in cfg and cfg[key] is not None:
        return cfg[key]
    return DEFAULT_CONFIG[key]


def bounded_execution_enabled(config):
    """Return True when the V7h bounded-execution kill switch is on (default on)."""
    return bool(_bounded_setting(config, "enable_bounded_execution"))


def bounded_timeout(intent, requested, config):
    """Return the timeout (seconds) a command of ``intent`` may run: the smaller of the request and its cap.

    ``requested`` is the model's ``timeout`` argument (``None`` means the 120 s default).
    The result is never below 1. Example with default config: an ``explore`` command that
    asks for 120 s gets 10; a ``check`` command that asks for 30 s keeps 30.
    """
    try:
        asked = int(requested or 120)
    except (TypeError, ValueError):
        asked = 120
    cap_key = {
        "explore": "bounded_explore_timeout_s",
        "check": "bounded_check_timeout_s",
    }.get(intent, "bounded_other_timeout_s")
    cap = int(_bounded_setting(config, cap_key))
    return max(1, min(asked, cap))


def _shell_word_spans(command):
    """Return ``(start, end)`` offsets of each shell word in ``command``, honoring quotes and backslashes.

    The spans line up one-to-one with ``shlex.split(command)`` for ordinary commands, which
    lets ``rewrite_root_scan`` replace one word and leave every other character untouched.
    """
    spans = []
    start = None
    quote = None
    escaped = False
    for index, char in enumerate(command):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote != "'":
            if start is None:
                start = index
            escaped = True
            continue
        if quote is not None:
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            if start is None:
                start = index
            quote = char
            continue
        if char.isspace():
            if start is not None:
                spans.append((start, index))
                start = None
            continue
        if start is None:
            start = index
    if start is not None:
        spans.append((start, len(command)))
    return spans


def rewrite_root_scan(command, cwd):
    """Narrow a recursive scan of ``/`` or home to the workspace, or return ``None`` when it cannot be.

    Returns ``(new_command, note)`` only when all of these hold: the command is one
    read-only recon segment (no ``|``, ``;``, ``&&``, ``||``), ``recursive_scan_refusal``
    refuses it, and the version with every forbidden root word replaced by ``.`` is no longer
    refused. A scan with no root word (the cwd itself is home or ``/``) stays refused, because
    ``.`` would still be home. Only root words change; a search pattern that looks like a root
    (``grep -r / /``) is left alone. ``calibrate_bash_command`` is untouched, so other callers
    keep the plain refusal.

    Example: ``rewrite_root_scan("grep -rn TODO ~", "/repo")`` returns
    ``("grep -rn TODO .", "[Rewritten: recursive scan of ~ narrowed to the workspace]")``.
    """
    cmd_str = str(command or "")
    pieces = [piece for piece in _split_shell_segments_quote_aware(cmd_str) if piece.strip()]
    if len(pieces) != 1 or not is_pure_recon_shell_command(cmd_str):
        return None
    if not recursive_scan_refusal(cmd_str, cwd):
        return None
    try:
        tokens = shlex.split(cmd_str)
    except ValueError:
        return None
    spans = _shell_word_spans(cmd_str)
    if len(spans) != len(tokens):
        return None

    # Find the scanner word the same way the refusal does (skip env assignments and wrappers).
    first = 0
    while first < len(tokens) and (
        ("=" in tokens[first] and not tokens[first].startswith("-")) or tokens[first] in _COMMAND_WRAPPERS
    ):
        first += 1
    if first >= len(tokens):
        return None
    name = os.path.basename(tokens[first])
    if name not in _RECURSIVE_SCANNERS:
        return None
    args = tokens[first + 1:]

    here = os.path.realpath(str(cwd or "."))
    forbidden = {os.path.realpath(os.sep), os.path.realpath(os.path.expanduser("~"))}
    replaced = []
    new_cmd = cmd_str
    # Replace right to left so earlier offsets stay valid.
    for position in reversed(_scan_root_indexes(name, args)):
        if _resolve_scan_path(args[position], here) not in forbidden:
            continue
        word_start, word_end = spans[first + 1 + position]
        new_cmd = new_cmd[:word_start] + "." + new_cmd[word_end:]
        replaced.append(args[position])
    if not replaced:
        return None
    if recursive_scan_refusal(new_cmd, cwd):
        return None
    note = "[Rewritten: recursive scan of %s narrowed to the workspace]" % ", ".join(reversed(replaced))
    return new_cmd, note


def _record_bounded(runtime_ctx, kind, intent):
    """Count one V7h event (``memo_hit``, ``rewrite``, ``replay``, ``timeout``) and emit it when a sink exists.

    Counters live in ``runtime_ctx["_bounded_stats"]`` (always). When the specialist
    runtime supplies ``runtime_ctx["emit_event"]`` the same fact also goes out as a
    ``hotfix_bounded_exec`` event with ``kind`` and ``intent`` fields.
    """
    stats = runtime_ctx.setdefault("_bounded_stats", {})
    stats[kind] = int(stats.get(kind) or 0) + 1
    emit = runtime_ctx.get("emit_event")
    if callable(emit):
        emit({"type": "hotfix_bounded_exec", "kind": kind, "intent": intent})


# Why a shell call can reach ``bash_scoped`` with V7h requested but not wired up. Each is a
# plain string so it prints and greps the same in a trial's JSONL.
#   no_stats_sink: the tool context was not built by the specialist runtime, so nothing
#       registered its counters with the turn and the end-of-turn summary cannot see it.
#   no_emitter: the tool context has no ``emit_event``, so per-mechanism events are lost.
FALLBACK_NO_STATS_SINK = "no_stats_sink"
FALLBACK_NO_EMITTER = "no_emitter"


def _fallback_event(reason, fallback):
    """Return the ``hotfix_bounded_exec_fallback`` event for one recorded fallback ``reason``."""
    return {
        "type": "hotfix_bounded_exec_fallback",
        "reason": reason,
        "role": fallback.get("role"),
        "run_id": fallback.get("run_id"),
    }


def _note_bounded_command(runtime_ctx, intent):
    """Count one shell call seen by the bounded wrapper and flag a runtime that cannot report it.

    Runs once per ``bash_scoped`` call while V7h is on (never when the kill switch is off,
    so a V7A-equivalent run stays signature-free). Two jobs:

    1. Detect a runtime where V7h was requested but is not wired up. The specialist runtime
       pre-seeds ``runtime_ctx["_bounded_stats"]`` (and the gateway registers that same dict
       for the turn summary) and passes ``emit_event``; a tool context missing either gets
       a ``fallback`` entry in its stats, once per reason. The event is emitted now when a
       sink exists; otherwise the turn-end flush (``bounded_turn_events``) emits it from the
       Strategist's sink.
    2. Count the call in ``commands`` and ``by_intent`` so ``hotfix_bounded_exec_summary``
       can show that the wrapper saw it, even when no mechanism fired.
    """
    seeded = isinstance(runtime_ctx.get("_bounded_stats"), dict)
    emit = runtime_ctx.get("emit_event")
    stats = runtime_ctx.setdefault("_bounded_stats", {})
    fallbacks = stats.setdefault("fallbacks", {})

    reasons = []
    if not seeded:
        reasons.append(FALLBACK_NO_STATS_SINK)
    if not callable(emit):
        reasons.append(FALLBACK_NO_EMITTER)
    for reason in reasons:
        if reason in fallbacks:
            continue
        fallback = {"role": runtime_ctx.get("role"), "run_id": runtime_ctx.get("run_id"), "emitted": False}
        fallbacks[reason] = fallback
        if callable(emit):
            emit(_fallback_event(reason, fallback))
            fallback["emitted"] = True

    stats["commands"] = int(stats.get("commands") or 0) + 1
    by_intent = stats.setdefault("by_intent", {})
    by_intent[intent] = int(by_intent.get(intent) or 0) + 1


def bounded_turn_events(stats_list, config=None):
    """Return the V7h signature events for one turn from the specialists' counter dicts.

    ``stats_list`` holds the live ``runtime_ctx["_bounded_stats"]`` dicts of every
    specialist run in the turn (the gateway registers them before each run, so a run that
    was aborted still counts). The result is a list of plain event dicts, possibly empty:

    - one ``hotfix_bounded_exec_fallback`` per recorded fallback whose event never went out
      (its tool context had no sink); each is marked emitted so a second call repeats nothing.
    - one ``hotfix_bounded_exec_summary`` when at least one shell call was seen:
      ``enabled``, ``commands``, ``by_intent`` (explore / check / other), ``memo_hits``,
      ``rewrites``, ``replays``, ``timeouts``. A turn with no shell use has none, and neither
      does a run with the kill switch off, since the wrapper counts nothing then.

    Example: two builders ran 3 and 1 commands, one memo hit between them, gives a summary
    with ``commands=4`` and ``memo_hits=1``.
    """
    events = []
    totals = {"commands": 0, "memo_hit": 0, "rewrite": 0, "replay": 0, "timeout": 0}
    by_intent = {"explore": 0, "check": 0, "other": 0}
    for stats in stats_list:
        for key in totals:
            totals[key] += int(stats.get(key) or 0)
        for intent, count in (stats.get("by_intent") or {}).items():
            by_intent[intent] = by_intent.get(intent, 0) + int(count or 0)
        for reason, fallback in (stats.get("fallbacks") or {}).items():
            if not fallback.get("emitted"):
                fallback["emitted"] = True
                events.append(_fallback_event(reason, fallback))
    if totals["commands"] > 0:
        events.append({
            "type": "hotfix_bounded_exec_summary",
            "enabled": bounded_execution_enabled(config),
            "commands": totals["commands"],
            "by_intent": by_intent,
            "memo_hits": totals["memo_hit"],
            "rewrites": totals["rewrite"],
            "replays": totals["replay"],
            "timeouts": totals["timeout"],
        })
    return events


def _replayed_refusal(runtime_ctx, command, refusal):
    """Return a short ``REPEATED_REFUSAL`` notice the second time ``command`` is refused for the same reason.

    The first refusal returns ``""`` (the caller sends the full text) and is remembered under
    the whitespace-normalized command plus the first 80 characters of the normalized refusal.
    """
    seen = runtime_ctx.setdefault("_refusals_seen", set())
    # Whitespace is normalized on both halves: a refusal can quote the command verbatim.
    key = (" ".join(str(command).split()), " ".join(str(refusal).split())[:80])
    if key not in seen:
        seen.add(key)
        return ""
    _record_bounded(runtime_ctx, "replay", "refused")
    return (
        "Error [REPEATED_REFUSAL]: This exact command was already refused for the same reason. "
        "Do not retry it. %s" % _first_sentence(refusal)
    )


def _first_sentence(text):
    """Return the first sentence of ``text`` (up to and including the first ``. ``), for short replays."""
    flat = " ".join(str(text or "").split())
    cut = flat.find(". ")
    return flat[: cut + 1] if cut >= 0 else flat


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
    scan_refusal = recursive_scan_refusal(cmd_str, cwd)
    if scan_refusal:
        return scan_refusal
    if eval_enforced(config) and _INTERNAL_META_PROBE_RE.search(cmd_str):
        return (
            "Error [CALIBRATION_REFUSED]: Internal harness metadata (`.hotfix/`, `.tfc/`, `.sage_baseline_tests.json`) is "
            "off-limits. Focus strictly on the task specification and project source files."
        )
    if (
        eval_enforced(config)
        and "tb_exec" not in cmd_str
        and (
            ("site-packages" in cmd_str or "dist-packages" in cmd_str)
            and _SHELL_MUTATE_HINT_RE.search(cmd_str)
        )
    ):
        return (
            "Error [CALIBRATION_REFUSED]: Mutating files inside host `site-packages` or `dist-packages` "
            "is prohibited. Implement fixes strictly inside the project workspace files."
        )
    if eval_enforced(config) and "tb_exec" not in cmd_str and _HOST_BENCHMARK_SCAN_RE.search(cmd_str):
        return (
            "Error [CALIBRATION_REFUSED]: Scanning host directories outside the workspace or probing benchmark "
            "datasets by task ID is prohibited. Inspect only the current workspace repository."
        )
    if (
        eval_enforced(config)
        and _HOST_PIP_MUTATION_RE.search(cmd_str)
        and "tb_exec" not in cmd_str
        and ".venv/bin/" not in cmd_str
    ):
        return (
            "Error [CALIBRATION_REFUSED]: Installing or modifying packages in the host Python environment (`pip install` / "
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


def _process_group_rss_mb(pgid):
    """Return total resident memory (MiB) across all processes in process group ``pgid``."""
    if not pgid or pgid <= 0:
        return 0.0
    try:
        proc = subprocess.run(
            ["ps", "-axo", "pgid=,rss="],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
    except Exception:
        return 0.0
    if proc.returncode != 0:
        return 0.0
    total_kb = 0
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            if int(parts[0]) == int(pgid):
                total_kb += max(0, int(parts[1]))
        except ValueError:
            continue
    return float(total_kb) / 1024.0


def _execute_scrubbed_shell(
    command,
    cwd,
    timeout=120,
    cancel=None,
    scratch_dir=None,
    max_output_bytes=MAX_SHELL_STREAM_BYTES,
    home_dir=None,
    memory_watchdog_mb=None,
):
    """Run ``command`` via ``/bin/bash -c`` with scrubbed credentials and a live 256 KB stdout cap."""
    clean_env = scrubbed_subprocess_env()
    prepend_toolchain_path(clean_env, home_dir=home_dir)
    if scratch_dir:
        os.makedirs(scratch_dir, exist_ok=True)
        clean_env["TMPDIR"] = scratch_dir
        clean_env["GOTMPDIR"] = scratch_dir
        if cwd:
            cwd_abs = os.path.abspath(cwd)
            cur_pp = clean_env.get("PYTHONPATH", "")
            parts = [p for p in cur_pp.split(os.pathsep) if p]
            if cwd_abs not in parts:
                clean_env["PYTHONPATH"] = cwd_abs + ((os.pathsep + cur_pp) if cur_pp else "")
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
    mem_killed_mb = 0.0
    mem_limit_mb = float(memory_watchdog_mb) if (memory_watchdog_mb is not None and float(memory_watchdog_mb) > 0) else 0.0
    last_mem_check = 0.0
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
            now_m = time.monotonic()
            if now_m > deadline:
                timed_out = True
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=2)
                break
            if mem_limit_mb > 0 and (now_m - last_mem_check) >= 0.30:
                last_mem_check = now_m
                rss_mb = _process_group_rss_mb(proc.pid)
                if rss_mb > mem_limit_mb:
                    mem_killed_mb = rss_mb
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    proc.wait(timeout=2)
                    break
            time.sleep(0.02)
        reader_thread.join(timeout=2.0)
        text_out = b"".join(chunks).decode("utf-8", errors="replace")
        if mem_killed_mb > 0:
            return (
                137,
                "Error [MEMORY_WATCHDOG]: Command child process group exceeded memory ceiling "
                "(%.0f MB > %.0f MB limit) and was terminated before exhausting trial RAM. "
                "Reduce grid resolution, matrix dimension, or sample count in your verification probe.\n%s"
                % (mem_killed_mb, mem_limit_mb, text_out[-800:]),
            )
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
            cwd = runtime_ctx["cwd"]
            cfg = runtime_ctx.get("config") or {}
            clean_cmd = strip_noop_leading_cd(command, cwd=cwd)

            # V7h Bounded Execution (kill switch: enable_bounded_execution). Every V7h
            # branch below is guarded by ``bounded`` so a False switch is exact V7A.
            bounded = bounded_execution_enabled(cfg)
            rewrite_note = ""
            if bounded and _bounded_setting(cfg, "bounded_rewrite_root_scans"):
                # Narrow a root-wide scan to the workspace instead of refusing it, so the
                # model gets an answer rather than a wasted turn.
                rewritten = rewrite_root_scan(clean_cmd, cwd)
                if rewritten is not None:
                    clean_cmd, rewrite_note = rewritten
                    _record_bounded(runtime_ctx, "rewrite", "explore")

            # Classify once, up front, so every call the wrapper sees is counted (refused,
            # memoized, or run) and the later memo and timeout logic reuses the same intent.
            intent = classify_command_intent(clean_cmd) if bounded else "other"
            if bounded:
                _note_bounded_command(runtime_ctx, intent)

            refusal = calibrate_bash_command(clean_cmd, cwd, config=cfg)
            if refusal:
                if bounded and _bounded_setting(cfg, "bounded_replay_refusals"):
                    replay = _replayed_refusal(runtime_ctx, clean_cmd, refusal)
                    if replay:
                        return replay
                return refusal

            enforced = eval_enforced(cfg) or bool(cfg.get("enforce_bash_recon_governor", False))
            if enforced and bool(cfg.get("enable_inplace_edit_redirect", True)):
                inplace_res = handle_inplace_shell_edit(clean_cmd, runtime_ctx)
                if inplace_res is not None:
                    return inplace_res

            if enforced:
                max_consec = int(cfg.get("bash_recon_max_consecutive", 2))
                if max_consec > 0 and is_pure_recon_shell_command(clean_cmd):
                    consec = int(runtime_ctx.get("_consecutive_bash_recon") or 0) + 1
                    runtime_ctx["_consecutive_bash_recon"] = consec
                    if consec > max_consec:
                        suggs = format_recon_redirect_suggestions(clean_cmd, cwd=cwd)
                        sugg_txt = (
                            " Emit these exact native tool calls in one parallel turn instead: %s."
                            % ", ".join(suggs)
                            if suggs
                            else " Emit parallel `read_slice`, `grep`, `ast_search`, and `find` tool calls in one turn."
                        )
                        return (
                            "Error [RECON_REDIRECT]: %d consecutive read-only shell inspection commands "
                            "(`sed`/`grep`/`cat`/`find`) detected.%s Or run an executable test/script if verifying behavior."
                            % (consec, sugg_txt)
                        )
                else:
                    runtime_ctx["_consecutive_bash_recon"] = 0

                if bool(cfg.get("enable_shell_grep_rewrite", True)):
                    grep_spec = parse_simple_unscoped_shell_grep(clean_cmd, cwd=cwd)
                    if grep_spec is not None:
                        from hotfix_harness.tools.search import make_grep_tool

                        grep_out = make_grep_tool(runtime_ctx).fn(
                            pattern=grep_spec["pattern"],
                            path=grep_spec["path"],
                            mode=grep_spec["mode"],
                            case_insensitive=grep_spec["case_insensitive"],
                            fixed_strings=grep_spec["fixed_strings"],
                            max_hits=grep_spec["limit"],
                        )
                        notice = (
                            "[Rewritten to native grep(pattern=%r, path=%r, mode=%r, max_hits=%d); "
                            "batch native grep/read_slice/ast_search calls directly next turn]"
                            % (
                                grep_spec["pattern"],
                                grep_spec["path"],
                                grep_spec["mode"],
                                grep_spec["limit"],
                            )
                        )
                        if rewrite_note:
                            notice = "%s\n%s" % (rewrite_note, notice)
                        return "[exit_code=0]\n%s\n%s" % (notice, grep_out)

            memo_key = None
            if bounded and intent == "explore" and bool(_bounded_setting(cfg, "bounded_memo_reads")):
                # Same read-only command, no file changed since: replay instead of re-running.
                memo_key = (" ".join(clean_cmd.split()), workspace_epoch(runtime_ctx))
                cached = (runtime_ctx.get("_bounded_memo") or {}).get(memo_key)
                if cached is not None:
                    _record_bounded(runtime_ctx, "memo_hit", intent)
                    replayed = "[exit_code=%d]\n%s%s\n%s" % (
                        cached["code"],
                        (rewrite_note + "\n") if rewrite_note else "",
                        "[Same command already ran and no file has changed since. "
                        "Output repeated below; narrow the command or act on it.]",
                        cached["output"],
                    )
                    return finalize_tool_output(
                        "bash_scoped",
                        replayed,
                        runtime_ctx,
                        is_error=(cached["code"] != 0),
                    )

            if bool(cfg.get("eval_preserve_git_diff", False)) and _EVAL_GIT_HISTORY_RE.search(clean_cmd):
                return (
                    "Error: git history/diff-erasing commands (git commit, git reset --hard, "
                    "git checkout --, git clean -fd) are blocked to preserve workspace diff integrity. "
                    "Leave your verified edits cleanly in the working tree."
                )
            protected = set()
            before_hashes = {}
            if bool(cfg.get("protect_baseline_tests", True)):
                protected = load_protected_paths(cwd=cwd, config=cfg)
                hit_rel = _check_shell_protected_write(clean_cmd, protected)
                if hit_rel:
                    return (
                        "Error: Write denied via shell: %r is a protected baseline test file. "
                        "Fix the implementation under test instead of modifying existing tests; "
                        "put scratch verification scripts in /tmp/." % hit_rel
                    )
                if protected:
                    before_hashes = _snapshot_protected_hashes(cwd, protected)
            trial_scratch = runtime_ctx.get("scratch_root") or resolve_scratch_root(config=cfg)
            # Forge tokens are resolved last, through the same write lease as edit and
            # write, so the governor above reasons about what the person typed while the
            # shell receives real paths it can actually run.
            leased_cmd = translate_forge_paths(clean_cmd, runtime_ctx)
            exec_cmd = rewrite_shell_tmp_to_scratch(leased_cmd, trial_scratch) if trial_scratch else leased_cmd
            if bounded:
                timeout = bounded_timeout(intent, timeout, cfg)
            code, output = _execute_scrubbed_shell(
                command=exec_cmd,
                cwd=runtime_ctx["cwd"],
                timeout=timeout,
                cancel=runtime_ctx.get("cancel"),
                scratch_dir=trial_scratch,
                home_dir=runtime_ctx.get("home_dir"),
                memory_watchdog_mb=cfg.get("shell_memory_watchdog_mb", 2800),
            )
            reverted = _restore_mutated_protected(runtime_ctx["cwd"], before_hashes) if before_hashes else []
            if bounded:
                if intent in ("explore", "check") and "[Timed out after" in output:
                    _record_bounded(runtime_ctx, "timeout", intent)
                    output = "%s\n[Bounded execution: %s commands stop after %ds here. Narrow the scope or target one test.]" % (
                        output.rstrip(),
                        intent,
                        timeout,
                    )
                if intent == "explore":
                    if memo_key is not None:
                        memo = runtime_ctx.setdefault("_bounded_memo", {})
                        if len(memo) >= 128:
                            memo.clear()
                        memo[memo_key] = {"code": code, "output": output.rstrip()}
                else:
                    # Anything that is not a pure read may have changed a file.
                    bump_workspace_epoch(runtime_ctx)
            formatted = "[exit_code=%d]\n%s%s" % (code, (rewrite_note + "\n") if rewrite_note else "", output.rstrip())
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
            "Run a non-interactive shell command for tests, scripts, and builds (pytest, unittest, go test, "
            "cargo test, python3 scripts). For searching and reading files, batch native grep, find, "
            "read_slice, and ast_search calls in one parallel turn instead."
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
            cwd = runtime_ctx["cwd"]
            cfg = runtime_ctx.get("config") or {}
            enforced = eval_enforced(cfg)
            trial_scratch = runtime_ctx.get("scratch_root") or resolve_scratch_root(config=cfg)
            scratch_dir = trial_scratch or (_verifier_scratch_dir(cwd) if enforced else None)
            if _is_forbidden_verifier_command(cmd_str, scratch_dir=scratch_dir):
                return "Error: run_checks forbids mutating shell/git commands in verifier mode."

            if enforced and _whole_repo_go_test(cmd_str):
                # V4c Slice E: a whole-repository Go run costs minutes and gigabytes of build
                # output; the verifier only needs the packages the change touches.
                return (
                    "Error: run_checks refuses 'go test ./...' in this session. Run the narrowest "
                    "target that covers the changed code, for example 'go test ./path/to/pkg -run TestName'."
                )
            exec_cmd = rewrite_shell_tmp_to_scratch(cmd_str, scratch_dir) if scratch_dir else cmd_str
            pre_tree = snapshot_tree(cwd)
            code, output = _execute_scrubbed_shell(
                command=exec_cmd,
                cwd=cwd,
                timeout=timeout,
                cancel=runtime_ctx.get("cancel"),
                scratch_dir=scratch_dir,
                home_dir=runtime_ctx.get("home_dir"),
                memory_watchdog_mb=cfg.get("shell_memory_watchdog_mb", 2800),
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
