"""Search & structural discovery tools: ``grep``, ``find``, ``ls``, ``repo_map``, ``search_artifact``."""

import fnmatch
import os
import re
import shutil
import subprocess
import time

from thoughtflow import TOOL

from hotfix_harness.index.symbols import HIDDEN_HARNESS_META_FILES, SKIP_DIRS, build_repo_map, format_repo_map
from hotfix_harness.tools.common import ToolError, check_abort, finalize_tool_output, resolve_workspace_path


# Home-directory folders that are huge, slow, and never code. A search rooted at the home
# folder skips them so a vague "find my file" cannot spend minutes in Photos or Library.
HOME_TRAPS = {"Library", "Pictures", "Music", "Movies", "Applications", ".Trash"}

# Wall-time cap for a single grep subprocess, polled so Esc (abort) still lands quickly.
GREP_WALL_SECONDS = 15.0


def _skip_dirs_for(root_real):
    """Return the directory names to prune below ``root_real`` (adds ``HOME_TRAPS`` for the home folder)."""
    if root_real == os.path.realpath(os.path.expanduser("~")):
        return set(SKIP_DIRS) | HOME_TRAPS
    return set(SKIP_DIRS)


def _run_polled(cmd, cwd, runtime_ctx, wall_seconds=GREP_WALL_SECONDS):
    """Run ``cmd`` and return its stdout, checking the abort flag every quarter second.

    Raises ``ToolError`` through ``check_abort`` when the person pressed Esc, and kills the
    process (returning what it had printed so far) when ``wall_seconds`` pass.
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
                    return stdout or ""
    except BaseException:
        process.kill()
        process.wait()
        raise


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
        """Search files for ``pattern`` with progressive discovery modes and 240-column guards."""
        try:
            check_abort(runtime_ctx)
            if not pattern:
                return "Error: pattern must be non-empty."
            abs_target, rel_label = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                home_dir=runtime_ctx.get("home_dir"),
            )
            if not os.path.exists(abs_target):
                return "Error: path not found: %s" % rel_label

            norm_mode = str(mode or "content").strip().lower()
            if norm_mode not in ("content", "files_only", "count"):
                norm_mode = "content"
            cap = max(1, min(300, int(max_hits or 80)))
            ctx_n = max(0, min(5, int(context_lines or 0)))

            is_self = str(rel_label).startswith(("@self", "@coder", "@forge", "~/.hotfix"))
            if is_self:
                base_root = abs_target if os.path.isdir(abs_target) else os.path.dirname(abs_target)
                rel_prefix = rel_label if os.path.isdir(abs_target) else os.path.dirname(rel_label)
            else:
                base_root = os.path.realpath(runtime_ctx["cwd"])
                rel_prefix = "."
            root_prefix = base_root.rstrip(os.sep) + os.sep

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
                if fixed_strings:
                    cmd.append("-F")
                if case_insensitive:
                    cmd.append("-i")
                if os.path.realpath(abs_target) == os.path.realpath(os.path.expanduser("~")):
                    for trap in sorted(HOME_TRAPS):
                        cmd.extend(["--glob", "!%s/**" % trap])
                if file_glob:
                    cmd.extend(["--glob", str(file_glob)])
                if exclude_glob:
                    raw_ex = str(exclude_glob).strip()
                    cmd.extend(["--glob", raw_ex if raw_ex.startswith("!") else ("!" + raw_ex)])
                cmd.extend(["-e", str(pattern), abs_target])
                stdout = _run_polled(cmd, runtime_ctx["cwd"], runtime_ctx)
                out_lines = []
                for raw in stdout.splitlines()[:cap]:
                    cleaned = _format_rel(raw, root_prefix, rel_prefix)
                    if len(cleaned) > 280:
                        cleaned = cleaned[:280] + " ... [truncated >240 cols]"
                    out_lines.append(cleaned)
                if not out_lines:
                    return "(no matches for %r)" % pattern
                return finalize_tool_output("grep", "\n".join(out_lines), runtime_ctx)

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
                if fixed_strings:
                    gcmd.append("-F")
                if case_insensitive:
                    gcmd.append("-i")
                gcmd.extend(["-e", str(pattern), "--", abs_target, ":!.tfc", ":!.hotfix", ":!.sage_baseline_tests.json"])
                if file_glob:
                    gcmd.append(str(file_glob))
                stdout = _run_polled(gcmd, base_root, runtime_ctx)
                if stdout.strip():
                    out_lines = [
                        (ln[:260] + " ... [truncated]" if len(ln) > 260 else ln)
                        for ln in stdout.splitlines()[:cap]
                    ]
                    return finalize_tool_output("grep", "\n".join(out_lines), runtime_ctx)

            # Tier 3: Pure-Python fallback supporting all modes, flags, and 240-column guards.
            flags = re.IGNORECASE if case_insensitive else 0
            compiled = re.compile(re.escape(str(pattern)) if fixed_strings else str(pattern), flags)
            hits = []
            targets = []
            if os.path.isfile(abs_target):
                targets.append(abs_target)
            else:
                skip = _skip_dirs_for(os.path.realpath(abs_target)) | {".hotfix", ".tfc"}
                for cur_root, dirs, files in os.walk(abs_target):
                    check_abort(runtime_ctx)
                    dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
                    for fname in sorted(files):
                        if fname in HIDDEN_HARNESS_META_FILES:
                            continue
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

            if not hits:
                return "(no matches for %r)" % pattern
            return finalize_tool_output("grep", "\n".join(hits[:cap]), runtime_ctx)
        except (ToolError, re.error) as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="grep",
        description=(
            "Search files for a regex or literal string. Prefer mode='files_only' or mode='count' first "
            "for wide discovery before reading full content; enforces a 240-column minified-line guard."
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


def make_find_tool(runtime_ctx):
    """Build ``find`` matching relative file paths by glob."""

    def _run_find(pattern="*", path=".", max_results=120):
        """Find workspace files matching ``pattern`` under ``path``."""
        try:
            check_abort(runtime_ctx)
            abs_target, rel_root = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                home_dir=runtime_ctx.get("home_dir"),
            )
            cap = max(1, min(500, int(max_results or 120)))
            results = []
            is_self = str(rel_root).startswith(("@self", "@coder", "@forge", "~/.hotfix"))
            root_real = abs_target if is_self else os.path.realpath(runtime_ctx["cwd"])

            skip = _skip_dirs_for(os.path.realpath(abs_target)) | {".hotfix", ".tfc"}
            for cur_root, dirs, files in os.walk(abs_target):
                check_abort(runtime_ctx)
                dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
                for fname in sorted(files):
                    if fname in HIDDEN_HARNESS_META_FILES:
                        continue
                    rel_sub = os.path.relpath(os.path.join(cur_root, fname), root_real).replace(os.sep, "/")
                    rel = ("%s/%s" % (rel_root.rstrip("/"), rel_sub)) if is_self else rel_sub
                    if fnmatch.fnmatch(fname, pattern) or fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(rel_sub, pattern):
                        results.append(rel)
                        if len(results) >= cap:
                            break
                if len(results) >= cap:
                    break
            if not results:
                return "(no files matching %r)" % pattern
            return finalize_tool_output("find", "\n".join(results), runtime_ctx)
        except ToolError as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="find",
        description="Find files in the workspace matching a filename or path glob.",
        parameters={
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Glob pattern (for example '*.py' or '*auth*')."},
                "path": {"type": "string", "description": "Starting directory (default '.')."},
                "max_results": {"type": "integer", "description": "Max paths returned (default 120)."},
            },
        },
        fn=_run_find,
    )
    tool.concurrent_safe = True
    return tool


def make_ls_tool(runtime_ctx):
    """Build ``ls`` listing immediate directory entries."""

    def _run_ls(path="."):
        """List files and subdirectories inside ``path``."""
        try:
            check_abort(runtime_ctx)
            abs_target, rel_path = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                home_dir=runtime_ctx.get("home_dir"),
            )
            if not os.path.exists(abs_target):
                return "Error: path not found: %s" % rel_path
            if not os.path.isdir(abs_target):
                return "%s (%d bytes)" % (rel_path, os.path.getsize(abs_target))

            items = []
            for entry in sorted(os.listdir(abs_target)):
                if entry in (".tfc", ".hotfix", ".git") or entry in HIDDEN_HARNESS_META_FILES:
                    continue
                full = os.path.join(abs_target, entry)
                suffix = "/" if os.path.isdir(full) else ""
                items.append(entry + suffix)
            return finalize_tool_output("ls", "\n".join(items) if items else "(empty)", runtime_ctx)
        except ToolError as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="ls",
        description="List immediate entries in a workspace directory (with trailing '/' on folders).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative directory path (default '.')."},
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
            # ``@self/`` and ``@coder/`` reads are allowed so the agent can map its own engine
            # and interface without a specialist, which is what a "where is X handled" question
            # about its own harness needs.
            abs_target, _ = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                home_dir=runtime_ctx.get("home_dir"),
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

            # ``@self/``, ``@coder/``, and ``@forge/`` reads make the harness legible to itself
            # from any working directory, which is the whole point of a self-aware agent.
            abs_target, rel_root = resolve_workspace_path(
                runtime_ctx["cwd"],
                path or ".",
                allow_self_read=True,
                home_dir=runtime_ctx.get("home_dir"),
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
            "'@coder/<module>.py', or '@forge/<version>/...'), outline that file's symbols and head "
            "instead of its parent directory. Delegate to 'scout' via delegate_task whenever you need to "
            "read raw source code or grep across many files."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory, file, or '@self/'/'@coder/'/'@forge/' path (default '.')."},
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
