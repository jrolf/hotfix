"""Search & structural discovery tools: ``grep``, ``find``, ``ls``, ``repo_map``, ``search_artifact``.

V7c ("survey, prune, target", docs/HOTFIX_V7C_MASTER_PLAN.md Part A) moves scope judgment
into these tools so it holds even on models that ignore prompt advice:

- ``find`` honors ``.gitignore`` (through ``rg --files``), prunes caches, home traps, nested
  repositories under a home-folder search, and excluded paths, and returns partial results
  at a wall cap instead of hanging.
- ``grep`` matches metacharacter-free patterns literally and answers a broad directory
  content search with per-file counts first.
- ``ls(survey=true)`` sizes each child folder and tags clones, caches, and sync folders.
- Overflow in ``find`` and ``grep`` ends with a per-directory distribution and the exact
  narrowing call, so the next call narrows instead of repeating the broad one.
"""

import fnmatch
import os
import re
import shutil
import subprocess
import time

from thoughtflow import TOOL

from hotfix_harness.index.symbols import (
    HIDDEN_HARNESS_META_FILES,
    SKIP_DIRS,
    build_repo_map,
    extract_code_outline,
    format_repo_map,
)
from hotfix_harness.tools.common import (
    EXTERNAL_READ_PREFIXES,
    ToolError,
    check_abort,
    finalize_tool_output,
    is_external_label,
    path_is_excluded,
    resolve_workspace_path,
)


# Home-directory folders that are huge, slow, and never code. A search rooted at the home
# folder skips them so a vague "find my file" cannot spend minutes in Photos or Library.
HOME_TRAPS = {"Library", "Pictures", "Music", "Movies", "Applications", ".Trash"}

# Wall-time cap for a single grep subprocess, polled so Esc (abort) still lands quickly.
GREP_WALL_SECONDS = 15.0

# Folder names that hold installed dependencies or build caches. Survey mode tags them so
# the agent sees "this is 40,000 files of somebody else's code" before it searches there.
DEPENDENCY_CACHE_DIRS = frozenset({
    "node_modules", ".venv", "venv", "env", "site-packages", "__pycache__", ".tox", ".nox",
    ".cache", "bower_components", ".gradle", ".m2", "Pods", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", "dist", "build", "target", ".next", ".turbo",
})

# Folder names of file-sync clients. Their trees are large, slow (often online-only), and
# rarely where a coding answer lives.
SYNC_FOLDER_NAMES = frozenset({
    "Dropbox", "OneDrive", "Google Drive", "iCloud Drive", "Mobile Documents", "CloudStorage", "Box", "pCloud Drive",
})

# Characters that make a pattern a regular expression. A pattern with none of them matches
# exactly the same lines as a literal search, so ``grep`` can use ``-F`` safely.
_REGEX_METACHARS = frozenset(".^$*+?()[]{}|\\")

# The file part of a content-mode result line: ``path:12:text`` (match) or ``path-12-text``
# (context line).
_MATCH_PATH_RE = re.compile(r"^(.+?)[:-]\d+[:-]")

# F2: a grep whose pattern is a definition lookup, such as ``def parse_row``.
_V8F_DEFINITION_RE = re.compile(
    r"^\s*(?:async\s+)?(?:def|class|function|func|fn)\s+\\?([A-Za-z_][A-Za-z0-9_]*)"
)


def _skip_dirs_for(root_real):
    """Return the directory names to prune below ``root_real`` (adds ``HOME_TRAPS`` for the home folder)."""
    if root_real == os.path.realpath(os.path.expanduser("~")):
        return set(SKIP_DIRS) | HOME_TRAPS
    return set(SKIP_DIRS)


def _is_home_root(root_real):
    """Return True when ``root_real`` is the person's home folder (an unscoped search)."""
    return root_real == os.path.realpath(os.path.expanduser("~"))


def _config_value(runtime_ctx, key, default):
    """Read ``key`` from the session config carried on ``runtime_ctx``, falling back to ``default``."""
    cfg = (runtime_ctx or {}).get("config")
    if isinstance(cfg, dict) and cfg.get(key) is not None:
        return cfg.get(key)
    return default


def _v8f_hit_paths(result_text, mode):
    """Return the first distinct file paths named in a grep result, in result order.

    Content lines look like ``path:line:text``. Count lines look like ``path:count``.
    Files-only lines are the path itself. At most three paths are returned.
    """
    paths = []
    seen = set()
    for raw_line in str(result_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("[") or line.startswith("("):
            continue
        if mode == "files_only":
            path = line
        elif mode == "count":
            path = line.rpartition(":")[0]
        else:
            match = _MATCH_PATH_RE.match(line)
            path = match.group(1) if match else ""
        if not path or path in seen:
            continue
        seen.add(path)
        paths.append(path)
        if len(paths) >= 3:
            break
    return paths


def _v8f_definition_blocks(pattern, result_text, mode, runtime_ctx):
    """Return definition blocks to prepend to a grep result, or an empty string.

    The pattern must look like a definition lookup. Each of the first three hit
    files is outlined, and a symbol whose name matches the captured identifier
    contributes its span and body. The body is cut at ``v8f_definition_max_lines``.
    Any failure returns an empty string so the ordinary grep result is unchanged.
    """
    try:
        if not bool(_config_value(runtime_ctx, "enable_v8f_definition_search", True)):
            return ""
        match = _V8F_DEFINITION_RE.match(str(pattern or ""))
        if match is None:
            return ""
        name = match.group(1)
        cwd = (runtime_ctx or {}).get("cwd") or os.getcwd()
        max_lines = int(_config_value(runtime_ctx, "v8f_definition_max_lines", 120) or 120)
        blocks = []
        for rel_path in _v8f_hit_paths(result_text, mode):
            abs_path = rel_path if os.path.isabs(rel_path) else os.path.join(cwd, rel_path)
            if not os.path.isfile(abs_path):
                continue
            with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
            symbols, _imports = extract_code_outline(text, rel_path)
            found = None
            for symbol in symbols:
                if symbol.get("name") == name:
                    found = symbol
                    break
            if found is None:
                continue
            start_line = int(found.get("start_line") or 1)
            end_line = int(found.get("end_line") or start_line)
            kind = str(found.get("kind") or "function")
            file_lines = text.splitlines()
            body_lines = file_lines[start_line - 1:end_line]
            shown = body_lines[:max_lines]
            block = [
                "## Definition: %s %s at %s:%d-%d" % (kind, name, rel_path, start_line, end_line),
            ]
            for offset, body_line in enumerate(shown):
                block.append("%6d|%s" % (start_line + offset, body_line))
            leftover = len(body_lines) - len(shown)
            if leftover > 0:
                next_line = start_line + len(shown)
                block.append(
                    "[... %d more lines; read_slice %s %d-%d]"
                    % (leftover, rel_path, next_line, end_line)
                )
            blocks.append("\n".join(block))
        if not blocks:
            return ""
        return "\n\n".join(blocks) + "\n\n"
    except Exception:
        return ""


def pattern_is_literal(pattern):
    """Return True when ``pattern`` contains no regex metacharacter.

    >>> pattern_is_literal("OPENAI_API_KEY")
    True
    >>> pattern_is_literal("def .*_handler")
    False
    """
    return not any(ch in _REGEX_METACHARS for ch in str(pattern or ""))


def _directory_distribution(rel_paths, top_n=8):
    """Summarize where ``rel_paths`` concentrate, as ``(folder, count)`` pairs, largest first.

    Paths group by their first folder. When every path shares one first folder, they group
    by the first two folders instead, because "all 300 hits are in src/" teaches nothing.
    Files at the search root group under ``"."``.
    """
    def _group_key(rel, depth):
        parts = rel.replace(os.sep, "/").split("/")[:-1]
        if not parts:
            return "."
        return "/".join(parts[:depth]) + "/"

    for depth in (1, 2):
        counts = {}
        for rel in rel_paths:
            key = _group_key(rel, depth)
            counts[key] = counts.get(key, 0) + 1
        if len(counts) > 1 or depth == 2:
            break
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:top_n]


def _format_distribution(rel_paths, unit="matches"):
    """Render ``_directory_distribution`` as indented ``folder  count`` lines."""
    lines = []
    for folder, count in _directory_distribution(rel_paths):
        lines.append("  %-48s %d %s" % (folder, count, unit))
    return "\n".join(lines)


def _run_polled(cmd, cwd, runtime_ctx, wall_seconds=GREP_WALL_SECONDS, state=None):
    """Run ``cmd`` and return its stdout, checking the abort flag every quarter second.

    Raises ``ToolError`` through ``check_abort`` when the person pressed Esc, and kills the
    process (returning what it had printed so far) when ``wall_seconds`` pass. When ``state``
    is a dict, a wall-cap kill sets ``state["timed_out"] = True`` so the caller can label
    the answer as partial instead of presenting it as complete.
    """
    process = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    deadline = time.monotonic() + wall_seconds
    try:
        while True:
            try:
                stdout, _ = process.communicate(timeout=0.25)
                return stdout or ""
            except subprocess.TimeoutExpired:
                check_abort(runtime_ctx)
                if time.monotonic() > deadline:
                    process.kill()
                    stdout, _ = process.communicate()
                    if isinstance(state, dict):
                        state["timed_out"] = True
                    return stdout or ""
    except BaseException:
        process.kill()
        process.wait()
        raise


def _new_walk_state():
    """Return the plain dict a bounded walk fills with what it pruned and whether it timed out."""
    return {"timed_out": False, "pruned_nested_repos": [], "pruned_excluded": []}


def _walk_bounded(abs_target, runtime_ctx, state, max_depth=None, wall_seconds=10.0):
    """Yield ``(dir_path, file_names)`` under ``abs_target`` with V7c pruning and a wall cap.

    Pruned on the way down:
      - ``SKIP_DIRS``, harness metadata, hidden folders, and home traps (home searches only);
      - excluded roots from ``runtime_ctx["exclude_paths"]`` (recorded in ``state``);
      - nested git repositories, but only when the walk starts at the home folder. Inside a
        scoped workspace a nested repository is usually the work itself (a monorepo of
        repos, or a submodule), so it stays searchable there.
    ``max_depth`` follows ``find -maxdepth``: ``1`` yields only the files directly inside
    ``abs_target``. When ``wall_seconds`` pass, the walk stops and sets ``state["timed_out"]``.
    """
    root_real = os.path.realpath(abs_target)
    skip = _skip_dirs_for(root_real) | {".hotfix", ".tfc"}
    prune_nested = _is_home_root(root_real)
    excluded = (runtime_ctx or {}).get("exclude_paths") or []
    deadline = time.monotonic() + float(wall_seconds)
    root_depth = abs_target.rstrip(os.sep).count(os.sep)
    for cur_root, dirs, files in os.walk(abs_target):
        check_abort(runtime_ctx)
        if time.monotonic() > deadline:
            state["timed_out"] = True
            return
        depth = cur_root.rstrip(os.sep).count(os.sep) - root_depth
        kept = []
        for dname in sorted(dirs):
            if dname in skip or dname.startswith("."):
                continue
            full = os.path.join(cur_root, dname)
            if path_is_excluded(full, excluded):
                state["pruned_excluded"].append(full)
                continue
            if prune_nested and os.path.exists(os.path.join(full, ".git")):
                state["pruned_nested_repos"].append(full)
                continue
            kept.append(dname)
        if max_depth is not None and depth + 1 >= int(max_depth):
            kept = []
        dirs[:] = kept
        names = [f for f in sorted(files) if f not in HIDDEN_HARNESS_META_FILES]
        yield cur_root, names


def _walk_notes(state, root_real, wall_seconds, tool_name):
    """Render the honest footnotes for a bounded walk: partial results and what was pruned."""
    notes = []
    if state.get("timed_out"):
        notes.append(
            "[%s stopped at its %ss wall cap; results are partial. Narrow path= or set max_depth=.]"
            % (tool_name, int(wall_seconds))
        )
    nested = state.get("pruned_nested_repos") or []
    if nested:
        shown = [os.path.relpath(p, root_real) for p in nested[:6]]
        notes.append(
            "[skipped %d nested git repositories (%s%s); search one directly with path=<repo>.]"
            % (len(nested), ", ".join(shown), ", ..." if len(nested) > 6 else "")
        )
    excluded = state.get("pruned_excluded") or []
    if excluded:
        notes.append("[skipped %d excluded folders the person asked to stay out of.]" % len(excluded))
    return notes


def make_grep_tool(runtime_ctx):
    """Build ``grep`` with ``files_only|count|content`` modes and ``rg -> git grep -> python`` fallback."""
    from hotfix_harness.tools.toolchain import ensure_recon_toolchain

    def _format_rel(raw_line, base_prefix, rel_prefix):
        if base_prefix and raw_line.startswith(base_prefix):
            tail = raw_line[len(base_prefix):]
            return ("%s/%s" % (rel_prefix.rstrip("/"), tail)) if rel_prefix and rel_prefix != "." else tail
        return raw_line

    def _run_grep(
        pattern,
        path=".",
        mode="content",
        fixed_strings=False,
        case_insensitive=False,
        context_lines=0,
        file_glob=None,
        exclude_glob=None,
        max_hits=80,
    ):
        """Search files for ``pattern`` with progressive discovery modes and 240-column guards.

        V7c behavior on top of the three backend tiers (``rg``, ``git grep``, pure Python):
          - A pattern with no regex metacharacter is searched literally (``-F``); the
            matched lines are identical, only faster and immune to escaping mistakes.
          - A ``content`` search over a directory with no ``file_glob`` runs a count pass
            first. No matching file ends the call without a second pass; more than
            ``grep_broad_file_threshold`` matching files returns the counts and the next
            narrowing call instead of a truncated wall of lines.
          - Hitting ``max_hits`` appends where the matches concentrate.
        """
        try:
            check_abort(runtime_ctx)
            if not pattern:
                return "Error: pattern must be non-empty."
            abs_target, rel_label = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                config=runtime_ctx.get("config"),
                home_dir=runtime_ctx.get("home_dir"),
                exclude_paths=runtime_ctx.get("exclude_paths"),
            )
            if not os.path.exists(abs_target):
                return "Error: path not found: %s" % rel_label

            norm_mode = str(mode or "content").strip().lower()
            if norm_mode not in ("content", "files_only", "count"):
                norm_mode = "content"
            cap = max(1, min(300, int(max_hits or 80)))
            search = {
                "pattern": str(pattern),
                "abs_target": abs_target,
                "rel_label": rel_label,
                "literal": bool(fixed_strings) or pattern_is_literal(pattern),
                "case_insensitive": bool(case_insensitive),
                "ctx_n": max(0, min(5, int(context_lines or 0))),
                "file_glob": file_glob,
                "exclude_glob": exclude_glob,
            }

            if norm_mode == "content" and os.path.isdir(abs_target) and not file_glob:
                count_lines = _collect_matches(search, "count", 2000)
                if not count_lines:
                    return "(no matches for %r)" % pattern
                threshold = int(_config_value(runtime_ctx, "grep_broad_file_threshold", 20))
                if len(count_lines) > threshold:
                    counts_text = _counts_first_answer(pattern, rel_label, count_lines)
                    prefix = _v8f_definition_blocks(pattern, "\n".join(count_lines), "count", runtime_ctx)
                    return finalize_tool_output("grep", prefix + counts_text, runtime_ctx)

            lines = _collect_matches(search, norm_mode, cap)
            if not lines:
                return "(no matches for %r)" % pattern
            text = "\n".join(lines)
            if len(lines) >= cap:
                text = text + "\n" + _grep_overflow_note(lines, norm_mode, cap, rel_label)
            prefix = _v8f_definition_blocks(pattern, text, norm_mode, runtime_ctx)
            return finalize_tool_output("grep", prefix + text, runtime_ctx)
        except (ToolError, re.error) as exc:
            return "Error: %s" % exc

    def _counts_first_answer(pattern, rel_label, count_lines):
        """Render a broad search as per-file counts, busiest folders, and the next call."""
        per_file = []
        for line in count_lines:
            file_part, _, num = line.rpartition(":")
            try:
                per_file.append((file_part, int(num)))
            except ValueError:
                continue
        per_file.sort(key=lambda item: (-item[1], item[0]))
        total = sum(num for _, num in per_file)
        busiest = _directory_distribution([name for name, _ in per_file], top_n=1)
        next_path = busiest[0][0].rstrip("/") if busiest and busiest[0][0] != "." else rel_label
        out = [
            "[Broad search: %d matches for %r in %d files under %s. Counts first, so you can "
            "narrow before reading content.]" % (total, pattern, len(per_file), rel_label),
            "Top files:",
        ]
        for name, num in per_file[:15]:
            out.append("  %-60s %d" % (name, num))
        if len(per_file) > 15:
            out.append("  ... (+%d more files)" % (len(per_file) - 15))
        out.append("Where the matching files are:")
        out.append(_format_distribution([name for name, _ in per_file], unit="files"))
        out.append(
            "Next: grep(pattern=%r, path=%r) or add file_glob='*.<ext>'; then read_slice one hit."
            % (pattern, next_path)
        )
        return "\n".join(out)

    def _grep_overflow_note(lines, norm_mode, cap, rel_label):
        """Teach the narrowing step when a grep result reached ``max_hits``."""
        paths = []
        for line in lines:
            if norm_mode == "files_only":
                paths.append(line)
                continue
            match = _MATCH_PATH_RE.match(line)
            if match:
                paths.append(match.group(1))
        note = ["[Showing the first %d results; more exist. Where these concentrate:" % cap]
        note.append(_format_distribution(paths, unit="results"))
        note.append("Narrow with path=<folder>, file_glob=, or mode='count' instead of rerunning from %s.]" % rel_label)
        return "\n".join(note)

    def _collect_matches(search, norm_mode, cap):
        """Run one search through the ``rg -> git grep -> python`` tiers and return result lines.

        ``search`` is the plain dict built in ``_run_grep``. Lines come back relative to the
        workspace (or prefixed with ``@self/...`` for engine reads), capped at ``cap`` and
        guarded against minified lines. Results inside excluded roots are dropped even when
        a backend walked into them.
        """
        abs_target = search["abs_target"]
        rel_label = search["rel_label"]
        ctx_n = search["ctx_n"]
        file_glob = search["file_glob"]
        exclude_glob = search["exclude_glob"]
        excluded = runtime_ctx.get("exclude_paths") or []

        is_self = is_external_label(rel_label)
        if is_self:
            base_root = abs_target if os.path.isdir(abs_target) else os.path.dirname(abs_target)
            rel_prefix = rel_label if os.path.isdir(abs_target) else os.path.dirname(rel_label)
        else:
            base_root = os.path.realpath(runtime_ctx["cwd"])
            rel_prefix = "."
        root_prefix = base_root.rstrip(os.sep) + os.sep

        def _keep(rel_line):
            """Return False for a result line whose file sits inside an excluded root."""
            if not excluded or is_self:
                return True
            if norm_mode == "files_only":
                rel_path = rel_line
            elif norm_mode == "count":
                rel_path = rel_line.rpartition(":")[0]
            else:
                match = _MATCH_PATH_RE.match(rel_line)
                rel_path = match.group(1) if match else rel_line
            return not path_is_excluded(os.path.join(base_root, rel_path), excluded)

        tc = ensure_recon_toolchain(home_dir=runtime_ctx.get("home_dir"))
        rg_info = (tc.get("tools") or {}).get("rg") or {}
        rg_bin = (rg_info.get("path") if rg_info.get("available") else None) or shutil.which("rg")

        # Tier 1: ripgrep (rg) with minified-line column cap and metadata exclusions.
        if rg_bin:
            cmd = [
                rg_bin,
                "--color", "never",
                "--no-heading",
                "--glob", "!.tfc/**",
                "--glob", "!.hotfix/**",
                "--glob", "!secrets.json",
                "--glob", "!.sage_baseline_tests.json",
            ]
            if norm_mode == "files_only":
                cmd.append("-l")
            elif norm_mode == "count":
                cmd.append("-c")
            else:
                cmd.extend(["-n", "--max-columns", "240", "--max-columns-preview", "-m", str(cap)])
                if ctx_n > 0:
                    cmd.extend(["-C", str(ctx_n)])
            if search["literal"]:
                cmd.append("-F")
            if search["case_insensitive"]:
                cmd.append("-i")
            if _is_home_root(os.path.realpath(abs_target)):
                for trap in sorted(HOME_TRAPS):
                    cmd.extend(["--glob", "!%s/**" % trap])
            for ex_root in excluded:
                if ex_root.startswith(os.path.realpath(abs_target) + os.sep):
                    ex_rel = os.path.relpath(ex_root, os.path.realpath(abs_target)).replace(os.sep, "/")
                    cmd.extend(["--glob", "!%s" % ex_rel, "--glob", "!%s/**" % ex_rel])
            if file_glob:
                cmd.extend(["--glob", str(file_glob)])
            if exclude_glob:
                raw_ex = str(exclude_glob).strip()
                cmd.extend(["--glob", raw_ex if raw_ex.startswith("!") else ("!" + raw_ex)])
            cmd.extend(["-e", search["pattern"], abs_target])
            stdout = _run_polled(cmd, runtime_ctx["cwd"], runtime_ctx)
            out_lines = []
            for raw in stdout.splitlines():
                cleaned = _format_rel(raw, root_prefix, rel_prefix)
                if len(cleaned) > 280:
                    cleaned = cleaned[:280] + " ... [truncated >240 cols]"
                if _keep(cleaned):
                    out_lines.append(cleaned)
                if len(out_lines) >= cap:
                    break
            return out_lines

        # Tier 2: git grep -nI fallback when inside a git repo and rg is unavailable.
        git_bin = shutil.which("git")
        if git_bin and not is_self and os.path.isdir(os.path.join(base_root, ".git")):
            gcmd = [git_bin, "grep", "-I", "--no-color"]
            if norm_mode == "files_only":
                gcmd.append("-l")
            elif norm_mode == "count":
                gcmd.append("-c")
            else:
                gcmd.append("-n")
                if ctx_n > 0:
                    gcmd.extend(["-C", str(ctx_n)])
            if search["literal"]:
                gcmd.append("-F")
            if search["case_insensitive"]:
                gcmd.append("-i")
            gcmd.extend(["-e", search["pattern"], "--", abs_target, ":!.tfc", ":!.hotfix", ":!.sage_baseline_tests.json"])
            if file_glob:
                gcmd.append(str(file_glob))
            stdout = _run_polled(gcmd, base_root, runtime_ctx)
            if stdout.strip():
                out_lines = []
                for ln in stdout.splitlines():
                    cleaned = ln[:260] + " ... [truncated]" if len(ln) > 260 else ln
                    if _keep(cleaned):
                        out_lines.append(cleaned)
                    if len(out_lines) >= cap:
                        break
                return out_lines

        # Tier 3: Pure-Python fallback supporting all modes, flags, and 240-column guards.
        flags = re.IGNORECASE if search["case_insensitive"] else 0
        raw_pattern = search["pattern"]
        compiled = re.compile(re.escape(raw_pattern) if search["literal"] else raw_pattern, flags)
        hits = []
        targets = []
        if os.path.isfile(abs_target):
            targets.append(abs_target)
        else:
            walk_state = _new_walk_state()
            for cur_root, names in _walk_bounded(abs_target, runtime_ctx, walk_state, wall_seconds=GREP_WALL_SECONDS):
                for fname in names:
                    if file_glob and not fnmatch.fnmatch(fname, file_glob):
                        continue
                    if exclude_glob and fnmatch.fnmatch(fname, str(exclude_glob).lstrip("!")):
                        continue
                    targets.append(os.path.join(cur_root, fname))

        for fpath in targets:
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as handle:
                    file_lines = handle.readlines()
            except OSError:
                continue
            rel = _format_rel(fpath, root_prefix, rel_prefix).replace(os.sep, "/")
            if norm_mode == "files_only":
                if any(compiled.search(ln) for ln in file_lines):
                    hits.append(rel)
            elif norm_mode == "count":
                cnt = sum(1 for ln in file_lines if compiled.search(ln))
                if cnt > 0:
                    hits.append("%s:%d" % (rel, cnt))
            else:
                for idx, line in enumerate(file_lines):
                    if compiled.search(line):
                        lo = max(0, idx - ctx_n)
                        hi = min(len(file_lines), idx + ctx_n + 1)
                        for c_idx in range(lo, hi):
                            sep = ":" if c_idx == idx else "-"
                            snippet = file_lines[c_idx].rstrip()
                            if len(snippet) > 240:
                                snippet = snippet[:240] + " ... [truncated >240 cols]"
                            hits.append("%s%s%d%s%s" % (rel, sep, c_idx + 1, sep, snippet))
                        if len(hits) >= cap:
                            break
            if len(hits) >= cap:
                break
        return hits[:cap]

    tool = TOOL(
        name="grep",
        description=(
            "Search files for a regex or literal string. Prefer mode='files_only' or mode='count' first "
            "for wide discovery before reading full content; enforces a 240-column minified-line guard. "
            "Patterns without regex characters match literally, and a broad directory content search "
            "answers with per-file counts first."
        ),
        parameters={
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regular expression or literal string (with fixed_strings=true)."},
                "path": {"type": "string", "description": "Subdirectory, file, or '@self/...' path (default '.')."},
                "mode": {
                    "type": "string",
                    "enum": ["content", "files_only", "count"],
                    "description": "Output mode: 'files_only' (paths), 'count' (per-file counts), or 'content' (default).",
                },
                "fixed_strings": {"type": "boolean", "description": "Match pattern literally (-F) instead of regex."},
                "case_insensitive": {"type": "boolean", "description": "Case-insensitive matching (-i)."},
                "context_lines": {"type": "integer", "description": "Surrounding context lines (0-5) in 'content' mode."},
                "file_glob": {"type": "string", "description": "Optional filename include glob such as '*.py'."},
                "exclude_glob": {"type": "string", "description": "Optional filename/path exclude glob such as '*.min.js'."},
                "max_hits": {"type": "integer", "description": "Maximum matches to return (default 80)."},
            },
            "required": ["pattern"],
        },
        fn=_run_grep,
    )
    tool.concurrent_safe = True
    return tool


def _rg_file_lister(runtime_ctx):
    """Return the ``rg`` binary used for ``find``'s ``.gitignore``-aware listing, or ``None``."""
    from hotfix_harness.tools.toolchain import ensure_recon_toolchain

    tc = ensure_recon_toolchain(home_dir=runtime_ctx.get("home_dir"))
    rg_info = (tc.get("tools") or {}).get("rg") or {}
    return (rg_info.get("path") if rg_info.get("available") else None) or shutil.which("rg")


def _list_files_rg(rg_bin, abs_target, runtime_ctx, state, max_depth, wall_seconds):
    """List files under ``abs_target`` with ``rg --files`` and apply the V7c prune rules.

    ``rg --files`` already honors ``.gitignore``, ``.ignore``, and hidden-file rules, which a
    plain walk cannot. The same post-filters as ``_walk_bounded`` then drop ``SKIP_DIRS``
    segments that were not ignored, excluded roots, and (for home searches) nested git
    repositories. Returns absolute paths; ``state`` records pruning and the wall cap.
    """
    root_real = os.path.realpath(abs_target)
    skip = _skip_dirs_for(root_real) | {".hotfix", ".tfc"}
    excluded = runtime_ctx.get("exclude_paths") or []
    cmd = [rg_bin, "--files", "--color", "never", "--glob", "!.tfc/**", "--glob", "!.hotfix/**"]
    if max_depth is not None:
        cmd.extend(["--max-depth", str(int(max_depth))])
    if _is_home_root(root_real):
        for trap in sorted(HOME_TRAPS):
            cmd.extend(["--glob", "!%s/**" % trap])
    for ex_root in excluded:
        if ex_root.startswith(root_real + os.sep):
            ex_rel = os.path.relpath(ex_root, root_real).replace(os.sep, "/")
            cmd.extend(["--glob", "!%s" % ex_rel, "--glob", "!%s/**" % ex_rel])
    cmd.append(".")
    stdout = _run_polled(cmd, abs_target, runtime_ctx, wall_seconds=wall_seconds, state=state)

    # Nested-repository detection is cached per folder so a 50,000-line listing costs one
    # ``exists`` call per distinct folder rather than one per file.
    nested_cache = {}
    prune_nested = _is_home_root(root_real)

    def _inside_nested_repo(rel_dir):
        parts = rel_dir.split("/") if rel_dir else []
        for idx in range(1, len(parts) + 1):
            prefix = "/".join(parts[:idx])
            if prefix not in nested_cache:
                nested_cache[prefix] = os.path.exists(os.path.join(root_real, prefix, ".git"))
                if nested_cache[prefix]:
                    state["pruned_nested_repos"].append(os.path.join(root_real, prefix))
            if nested_cache[prefix]:
                return True
        return False

    out = []
    for raw in stdout.splitlines():
        rel = raw[2:] if raw.startswith("./") else raw
        rel_dir = os.path.dirname(rel)
        segments = rel_dir.split("/") if rel_dir else []
        if any(seg in skip for seg in segments):
            continue
        if os.path.basename(rel) in HIDDEN_HARNESS_META_FILES:
            continue
        if prune_nested and _inside_nested_repo(rel_dir):
            continue
        out.append(os.path.join(root_real, rel))
    return sorted(out)


def make_find_tool(runtime_ctx):
    """Build ``find`` matching relative file paths by glob (V7c: gitignore, pruning, wall cap)."""

    def _run_find(pattern="*", path=".", max_results=120, max_depth=None):
        """Find workspace files matching ``pattern`` under ``path``.

        ``max_depth`` follows ``find -maxdepth`` (``1`` means files directly in ``path``).
        Lists through ``rg --files`` when available, so ``.gitignore`` is honored; falls back
        to a bounded walk with the same pruning. Stops at ``find_wall_seconds`` with a
        partial-results note. On overflow it keeps counting (cheaply) so the answer can say
        where the remaining matches are.
        """
        try:
            check_abort(runtime_ctx)
            abs_target, rel_root = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                config=runtime_ctx.get("config"),
                home_dir=runtime_ctx.get("home_dir"),
                exclude_paths=runtime_ctx.get("exclude_paths"),
            )
            if not os.path.isdir(abs_target):
                if os.path.isfile(abs_target):
                    return rel_root
                return "Error: path not found: %s" % rel_root
            cap = max(1, min(500, int(max_results or 120)))
            depth = max(1, int(max_depth)) if max_depth not in (None, "", 0) else None
            wall_s = float(_config_value(runtime_ctx, "find_wall_seconds", 10))
            is_self = is_external_label(rel_root)
            root_real = abs_target if is_self else os.path.realpath(runtime_ctx["cwd"])
            state = _new_walk_state()

            rg_bin = None if is_self else _rg_file_lister(runtime_ctx)
            if rg_bin:
                candidates = _list_files_rg(rg_bin, abs_target, runtime_ctx, state, depth, wall_s)
            else:
                candidates = []
                for cur_root, names in _walk_bounded(abs_target, runtime_ctx, state, max_depth=depth, wall_seconds=wall_s):
                    for fname in names:
                        candidates.append(os.path.join(cur_root, fname))

            matches = []
            for full in candidates:
                fname = os.path.basename(full)
                rel_sub = os.path.relpath(full, root_real).replace(os.sep, "/")
                rel = ("%s/%s" % (rel_root.rstrip("/"), rel_sub)) if is_self else rel_sub
                if fnmatch.fnmatch(fname, pattern) or fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(rel_sub, pattern):
                    matches.append(rel)

            notes = _walk_notes(state, os.path.realpath(abs_target), wall_s, "find")
            if not matches:
                tail = ("\n" + "\n".join(notes)) if notes else ""
                return "(no files matching %r)%s" % (pattern, tail)
            body = list(matches[:cap])
            if len(matches) > cap:
                body.append(
                    "[Showing %d of %d matching files. Where they are:\n%s\n"
                    "Narrow with path=<folder>, a tighter pattern, or max_depth=.]"
                    % (cap, len(matches), _format_distribution(matches, unit="files"))
                )
            body.extend(notes)
            return finalize_tool_output("find", "\n".join(body), runtime_ctx)
        except ToolError as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="find",
        description=(
            "Find files in the workspace matching a filename or path glob. Honors .gitignore, skips "
            "caches and dependency folders, and returns partial results at a wall cap."
        ),
        parameters={
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Glob pattern (for example '*.py' or '*auth*')."},
                "path": {"type": "string", "description": "Starting directory (default '.')."},
                "max_results": {"type": "integer", "description": "Max paths returned (default 120)."},
                "max_depth": {"type": "integer", "description": "Folder depth limit; 1 means files directly in path."},
            },
        },
        fn=_run_find,
    )
    tool.concurrent_safe = True
    return tool


def _human_bytes(num):
    """Render a byte count as ``812 B``, ``4.1 KB``, ``18.2 MB``, or ``3.4 GB``."""
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024.0 or unit == "GB":
            return ("%d %s" % (value, unit)) if unit == "B" else ("%.1f %s" % (value, unit))
        value = value / 1024.0
    return "%.1f TB" % value


def _measure_tree(abs_dir, runtime_ctx, deadline, file_cap):
    """Count files and bytes under ``abs_dir`` until ``file_cap`` files or ``deadline``.

    Returns ``{"files": int, "bytes": int, "capped": bool, "timed_out": bool}``. Nothing is
    pruned here on purpose: a survey exists to show how big a cache or a clone really is.
    Symlinked folders are not followed, so a link to ``/`` cannot run away.
    """
    out = {"files": 0, "bytes": 0, "capped": False, "timed_out": False}
    for cur_root, _dirs, files in os.walk(abs_dir):
        check_abort(runtime_ctx)
        if time.monotonic() > deadline:
            out["timed_out"] = True
            return out
        for fname in files:
            try:
                out["bytes"] += os.lstat(os.path.join(cur_root, fname)).st_size
            except OSError:
                pass
            out["files"] += 1
            if out["files"] >= file_cap:
                out["capped"] = True
                return out
    return out


def _survey_tags(full, entry, measured, root_real, excluded, large_count):
    """Return the survey tags for one child folder, in a stable reading order."""
    tags = []
    if path_is_excluded(full, excluded):
        tags.append("excluded")
    if os.path.exists(os.path.join(full, ".git")):
        tags.append("nested git repo")
    if entry in DEPENDENCY_CACHE_DIRS:
        tags.append("dependency cache")
    if entry in SYNC_FOLDER_NAMES:
        tags.append("sync folder")
    if _is_home_root(root_real) and entry in HOME_TRAPS:
        tags.append("system folder, skipped by search")
    if measured and (measured["capped"] or measured["files"] >= large_count):
        tags.append("large")
    return tags


def make_ls_tool(runtime_ctx):
    """Build ``ls`` listing directory entries, with V7c ``depth`` and ``survey`` modes."""

    def _list_plain(abs_target, depth):
        """List entries (folders with a trailing '/'), one extra indented level when ``depth`` is 2."""
        items = []
        for entry in sorted(os.listdir(abs_target)):
            if entry in (".tfc", ".hotfix", ".git") or entry in HIDDEN_HARNESS_META_FILES:
                continue
            full = os.path.join(abs_target, entry)
            is_dir = os.path.isdir(full)
            items.append(entry + ("/" if is_dir else ""))
            if depth >= 2 and is_dir and not os.path.islink(full):
                try:
                    subs = [s for s in sorted(os.listdir(full)) if s not in (".tfc", ".hotfix", ".git")]
                except OSError:
                    subs = []
                for sub in subs[:12]:
                    items.append("  %s%s" % (sub, "/" if os.path.isdir(os.path.join(full, sub)) else ""))
                if len(subs) > 12:
                    items.append("  ... (+%d more)" % (len(subs) - 12))
        return items

    def _survey_rows(abs_dir, depth, deadline, file_cap, large_count, indent=""):
        """Measure and tag every child of ``abs_dir``; recurse one level when ``depth`` is 2."""
        root_real = os.path.realpath(abs_dir)
        excluded = runtime_ctx.get("exclude_paths") or []
        dir_rows = []
        file_rows = []
        for entry in sorted(os.listdir(abs_dir)):
            if entry in (".tfc", ".hotfix", ".git") or entry in HIDDEN_HARNESS_META_FILES:
                continue
            full = os.path.join(abs_dir, entry)
            if not os.path.isdir(full) or os.path.islink(full):
                try:
                    size = os.lstat(full).st_size
                except OSError:
                    size = 0
                file_rows.append("%s  %-44s %s" % (indent, entry, _human_bytes(size)))
                continue
            measured = None
            if not path_is_excluded(full, excluded) and time.monotonic() < deadline:
                measured = _measure_tree(full, runtime_ctx, deadline, file_cap)
            tags = _survey_tags(full, entry, measured, root_real, excluded, large_count)
            if measured is None or measured["timed_out"]:
                stats = "not measured (survey time cap)" if "excluded" not in tags else "not measured"
                sort_key = -1
            else:
                prefix = ">=" if measured["capped"] else ""
                stats = "%s%d files  %s" % (prefix, measured["files"], _human_bytes(measured["bytes"]))
                sort_key = measured["files"]
            tag_text = ("  [%s]" % ", ".join(tags)) if tags else ""
            row = "%s  %-44s %s%s" % (indent, entry + "/", stats, tag_text)
            children = []
            if depth >= 2 and "excluded" not in tags:
                children = _survey_rows(full, 1, deadline, file_cap, large_count, indent=indent + "    ")
            dir_rows.append((sort_key, entry, row, children))
        # Biggest folders first: the point of a survey is to see where the bulk is.
        dir_rows.sort(key=lambda item: (-item[0], item[1]))
        lines = []
        for _key, _name, row, children in dir_rows:
            lines.append(row)
            lines.extend(children)
        lines.extend(file_rows)
        return lines

    def _run_ls(path=".", depth=1, survey=None):
        """List files and subdirectories inside ``path``.

        ``depth=2`` adds one indented level. ``survey=True`` turns the listing into a scope
        map: per-folder file counts and sizes (biggest first) with tags for nested git
        repos, dependency caches, sync folders, excluded folders, and large trees. It is
        bounded by ``survey_wall_seconds`` and ``survey_file_cap`` so surveying a home
        folder takes seconds, not minutes.

        When ``survey`` is omitted, a read-only role (scout, researcher) listing the
        workspace root gets the survey anyway: that first look is exactly when scope
        matters, and V7c playtests showed scouts opening with a plain ``ls``. An explicit
        ``survey=false`` is honored.
        """
        try:
            check_abort(runtime_ctx)
            abs_target, rel_path = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                config=runtime_ctx.get("config"),
                home_dir=runtime_ctx.get("home_dir"),
                exclude_paths=runtime_ctx.get("exclude_paths"),
            )
            if not os.path.exists(abs_target):
                return "Error: path not found: %s" % rel_path
            if not os.path.isdir(abs_target):
                return "%s (%d bytes)" % (rel_path, os.path.getsize(abs_target))
            norm_depth = 2 if int(depth or 1) >= 2 else 1
            if survey is None:
                at_root = os.path.realpath(abs_target) == os.path.realpath(runtime_ctx["cwd"])
                survey = at_root and runtime_ctx.get("role") in ("scout", "researcher")

            if not survey:
                items = _list_plain(abs_target, norm_depth)
                return finalize_tool_output("ls", "\n".join(items) if items else "(empty)", runtime_ctx)

            wall_s = float(_config_value(runtime_ctx, "survey_wall_seconds", 6))
            file_cap = int(_config_value(runtime_ctx, "survey_file_cap", 20000))
            large_count = int(_config_value(runtime_ctx, "survey_large_file_count", 5000))
            deadline = time.monotonic() + wall_s
            rows = _survey_rows(abs_target, norm_depth, deadline, file_cap, large_count)
            header = "[Survey: %s | depth %d | folders biggest first]" % (rel_path or ".", norm_depth)
            footer = (
                "Next: search inside the smallest folders that can hold the answer; skip tagged "
                "folders unless the task names them."
            )
            body = "\n".join([header] + (rows or ["  (empty)"]) + [footer])
            return finalize_tool_output("ls", body, runtime_ctx)
        except ToolError as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="ls",
        description=(
            "List entries in a workspace directory (with trailing '/' on folders). survey=true maps "
            "scope first: per-folder file counts and sizes with tags for nested repos, caches, and "
            "sync folders."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative directory path (default '.')."},
                "depth": {"type": "integer", "description": "1 (default) or 2 for one extra level."},
                "survey": {"type": "boolean", "description": "Report per-folder counts, sizes, and tags."},
            },
        },
        fn=_run_ls,
    )
    tool.concurrent_safe = True
    return tool


def make_repo_map_tool(runtime_ctx):
    """Build ``repo_map`` combining AST symbol extraction, ``import_centrality``, and ``VectorIndex``."""

    def _run_repo_map(query="", path=".", top_k=12):
        """Rank repository modules and symbols relevant to ``query``."""
        try:
            check_abort(runtime_ctx)
            # ``@self/``, ``@coder/``, and ``@studio/`` reads are allowed so the agent can map
            # its own engine, terminal interface, and browser IDE without a specialist.
            abs_target, _ = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                config=runtime_ctx.get("config"),
                home_dir=runtime_ctx.get("home_dir"),
                exclude_paths=runtime_ctx.get("exclude_paths"),
            )
            # A named file is a request about that file, so the map is built from its
            # directory and then narrowed to it. Building the map from a file path directly
            # walks nothing and answers with an empty index.
            named_file = os.path.basename(abs_target) if os.path.isfile(abs_target) else ""
            map_root = os.path.dirname(abs_target) if named_file else abs_target
            entries = build_repo_map(map_root)
            if named_file:
                matching = [entry for entry in entries if os.path.basename(entry["path"]) == named_file]
                if matching:
                    entries = matching
            vindex = runtime_ctx.get("vector_index")
            if vindex is not None and entries:
                symbol_chunks = []
                for entry in entries:
                    if not entry["symbols"]:
                        continue
                    summary_lines = [entry["path"]] + [
                        "%s %s" % (s["signature"], s.get("doc", "")) for s in entry["symbols"]
                    ]
                    symbol_chunks.append({
                        "start_line": 1,
                        "end_line": entry["line_count"],
                        "text": "\n".join(summary_lines),
                    })
                    vindex.ingest_chunks([symbol_chunks[-1]], kind="repo_symbol", path=entry["path"])

            rendered = format_repo_map(
                entries,
                vector_index=vindex,
                query=str(query or ""),
                top_k=max(1, min(30, int(top_k or 12))),
            )
            return finalize_tool_output("repo_map", rendered, runtime_ctx)
        except ToolError as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="repo_map",
        description=(
            "Return top-ranked repository files with class/function signatures and line spans, "
            "scored by 0.7 * query similarity + 0.3 * import centrality."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Concept, symbol, or subsystem query."},
                "path": {"type": "string", "description": "Subtree to map (default '.')."},
                "top_k": {"type": "integer", "description": "Number of top modules to return (default 12)."},
            },
        },
        fn=_run_repo_map,
    )
    tool.concurrent_safe = True
    return tool


def make_repo_outline_tool(runtime_ctx):
    """Build ``repo_outline`` (<1,500 tokens) for Depth 0 Strategist orientation without raw file dumps."""
    import ast as _ast
    import subprocess as _sp

    _SKIP = {".git", ".hotfix", ".tfc", "__pycache__", "node_modules", ".venv", "venv", "dist", "build"}

    def _file_outline(abs_target, rel_root):
        """Outline one source file: its symbols plus a bounded head, never its siblings.

        ``repo_outline("@self/roles/gateway.py")`` used to walk the parent directory and list
        every neighbor, which told the agent nothing about the file it named. Naming a file is
        a request for that file, so this renders exactly that: the symbol spans and the first
        lines, bounded to the same budget as the directory form.
        """
        from hotfix_harness.index.symbols import extract_code_outline, format_symbol_outline

        try:
            with open(abs_target, "r", encoding="utf-8", errors="replace") as handle:
                body = handle.read(65536)
        except OSError as exc:
            return "Error: could not read %s: %s" % (rel_root, exc)

        all_lines = body.splitlines()
        label = rel_root or os.path.basename(abs_target)
        sections = ["[File Outline: %s | %d lines, %d bytes]" % (label, len(all_lines), os.path.getsize(abs_target))]
        symbols, _imports = extract_code_outline(body, os.path.basename(abs_target))
        sections.append("Symbols:\n" + format_symbol_outline(symbols, max_items=40))
        head_lines = [
            "%6d|%s" % (idx + 1, line[:160])
            for idx, line in enumerate(all_lines[:60])
        ]
        if head_lines:
            sections.append("Head (first %d lines):\n%s" % (len(head_lines), "\n".join(head_lines)))
        if len(all_lines) > 60:
            sections.append(
                "[... %d more lines; call read_slice(path=%r, start_line=%d) for the exact window]"
                % (len(all_lines) - 60, label, 61)
            )
        combined = "\n\n".join(sections)
        if len(combined) > 4600:
            combined = combined[:4600].rstrip() + "\n... [outline capped at <1,500 tokens]"
        return combined

    def _run_repo_outline(path=".", query=""):
        """Return bounded directory tree, top-level entrypoints/constants, and git status (<1,500 tokens)."""
        try:
            check_abort(runtime_ctx)
            from hotfix_harness.config import is_unscoped_home_cwd

            # ``@self/``, ``@coder/``, ``@studio/``, and ``@forge/`` reads make the harness
            # legible to itself from any working directory.
            abs_target, rel_root = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                config=runtime_ctx.get("config"),
                home_dir=runtime_ctx.get("home_dir"),
                exclude_paths=runtime_ctx.get("exclude_paths"),
            )
            if not os.path.exists(abs_target):
                return "Error: path not found: %s" % rel_root
            if os.path.isfile(abs_target):
                return _file_outline(abs_target, rel_root)

            lines = ["[Repository Outline: %s]" % (rel_root or ".")]
            abs_dir = abs_target
            # A home-directory listing shows the person's own folders: Documents, Desktop, and
            # every dot-directory of their configuration. Only the home listing hides dot
            # entries; a real workspace keeps them, because there they are project files.
            skip_dot_entries = is_unscoped_home_cwd(abs_dir)

            tree_lines = []
            try:
                top_entries = sorted(os.listdir(abs_dir))
            except OSError:
                top_entries = []
            for entry in top_entries[:40]:
                if entry in _SKIP or entry in HIDDEN_HARNESS_META_FILES or entry.endswith(".pyc"):
                    continue
                if skip_dot_entries and entry.startswith("."):
                    continue
                full = os.path.join(abs_dir, entry)
                if os.path.isdir(full):
                    tree_lines.append("  %s/" % entry)
                    try:
                        sub_entries = [s for s in sorted(os.listdir(full)) if s not in _SKIP and not s.endswith(".pyc")]
                    except OSError:
                        sub_entries = []
                    if skip_dot_entries:
                        sub_entries = [s for s in sub_entries if not s.startswith(".")]
                    for sub in sub_entries[:12]:
                        sub_full = os.path.join(full, sub)
                        tree_lines.append("    %s%s" % (sub, "/" if os.path.isdir(sub_full) else ""))
                    if len(sub_entries) > 12:
                        tree_lines.append("    ... (+%d more)" % (len(sub_entries) - 12))
                else:
                    tree_lines.append("  %s" % entry)
            if tree_lines:
                lines.append("Layout:\n" + "\n".join(tree_lines[:60]))

            entries = build_repo_map(abs_dir)
            rendered_map = format_repo_map(entries, vector_index=runtime_ctx.get("vector_index"), query=str(query or ""), top_k=10)
            if rendered_map:
                lines.append("Key Modules & Symbols:\n" + rendered_map[:2200])

            const_summaries = []
            for entry in entries[:8]:
                rel_p = entry["path"]
                if not rel_p.endswith(".py"):
                    continue
                full_p = os.path.join(abs_dir, rel_p)
                try:
                    with open(full_p, "r", encoding="utf-8", errors="replace") as handle:
                        src = handle.read(16384)
                    mod = _ast.parse(src)
                    assigns = []
                    for node in mod.body:
                        if isinstance(node, _ast.Assign):
                            for tgt in node.targets:
                                if isinstance(tgt, _ast.Name) and tgt.id.isupper():
                                    val_repr = _ast.unparse(node.value) if hasattr(_ast, "unparse") else ""
                                    assigns.append("%s = %s" % (tgt.id, val_repr[:40]) if val_repr else tgt.id)
                    if assigns:
                        const_summaries.append("  %s constants: %s" % (rel_p, ", ".join(assigns[:8])))
                except Exception:
                    continue
            if const_summaries:
                lines.append("Module Constants:\n" + "\n".join(const_summaries))

            git_proc = _sp.run(["git", "status", "--short"], cwd=runtime_ctx["cwd"], capture_output=True, text=True)
            if git_proc.returncode == 0:
                status_lines = [
                    ln for ln in git_proc.stdout.splitlines()
                    if ".hotfix/" not in ln and ".tfc/" not in ln and ".sage_baseline_tests.json" not in ln
                ][:15]
                lines.append("Git Status: " + (", ".join(s.strip() for s in status_lines) if status_lines else "clean"))

            combined = "\n\n".join(lines)
            if len(combined) > 4600:
                combined = combined[:4600].rstrip() + "\n... [outline capped at <1,500 tokens; delegate to scout for deep file inspection]"
            return combined
        except ToolError as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="repo_outline",
        description=(
            "Return a compact <1,500-token architectural outline: a 2-level directory tree, top-level "
            "entrypoints/symbols, and git status. Given a file path (including '@self/<module>.py', "
            "'@coder/<module>.py', '@studio/<module>.py', or '@forge/<version>/...'), outline that file's symbols and head "
            "instead of its parent directory. Delegate to 'scout' via delegate_task whenever you need to "
            "read raw source code or grep across many files."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory, file, or '@self/'/'@coder/'/'@studio/'/'@forge/' path (default '.')."},
                "query": {"type": "string", "description": "Optional focus query to rank relevant modules."},
            },
        },
        fn=_run_repo_outline,
    )
    tool.concurrent_safe = True
    return tool


def make_search_artifact_tool(runtime_ctx):
    """Build ``search_artifact`` querying ``VectorIndex`` (NumPy cosine or BM25) over Plane B."""

    def _run_search_artifact(query, artifact_id=None, top_k=5):
        """Retrieve top matching 40-line slices across offloaded artifacts and epoch archives."""
        check_abort(runtime_ctx)
        vindex = runtime_ctx.get("vector_index")
        if vindex is None:
            return "Error: vector_index is not configured."
        if not query or not str(query).strip():
            return "Error: query must be non-empty."

        hits = vindex.search(
            query=str(query),
            top_k=max(1, min(15, int(top_k or 5))),
            artifact_id=artifact_id,
        )
        if not hits:
            return "(no matching slices found for %r)" % query

        blocks = []
        for idx, hit in enumerate(hits, start=1):
            clipped_lines = [
                (ln[:300] + "..." if len(ln) > 300 else ln)
                for ln in str(hit.get("text") or "").splitlines()[:25]
            ]
            snippet = "\n".join(clipped_lines)
            if len(snippet) > 1400:
                snippet = snippet[:1400].rstrip() + "..."
            blocks.append(
                "[Match %d | score=%.4f | artifact=%s | lines %d-%d]\n%s"
                % (
                    idx,
                    hit.get("score", 0.0),
                    hit.get("artifact_id") or hit.get("path") or "indexed",
                    hit.get("start_line", 1),
                    hit.get("end_line", 1),
                    snippet,
                )
            )
        return finalize_tool_output("search_artifact", "\n\n".join(blocks), runtime_ctx)

    tool = TOOL(
        name="search_artifact",
        description=(
            "Semantic and lexical search over offloaded Plane B artifacts and archived epochs. "
            "Returns the highest-scoring 40-line slices with exact line numbers."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query for the target error, symbol, or fact."},
                "artifact_id": {"type": "string", "description": "Optional specific artifact_id to restrict search."},
                "top_k": {"type": "integer", "description": "Maximum slices to return (default 5)."},
            },
            "required": ["query"],
        },
        fn=_run_search_artifact,
    )
    tool.concurrent_safe = True
    return tool
