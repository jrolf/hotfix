"""Search & structural discovery tools: ``grep``, ``find``, ``ls``, ``repo_map``, ``search_artifact``."""

import fnmatch
import os
import re
import shutil
import subprocess
import time

from thoughtflow import TOOL

from hotfix_harness.index.symbols import SKIP_DIRS, build_repo_map, format_repo_map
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
    """Build ``grep`` backed by ``rg`` when available, with pure-Python regex fallback."""

    def _run_grep(pattern, path=".", file_glob=None, max_hits=80):
        """Search workspace files for regex ``pattern`` and return ``file:line: match`` lines."""
        try:
            check_abort(runtime_ctx)
            if not pattern:
                return "Error: pattern must be non-empty."
            abs_target, _ = resolve_workspace_path(runtime_ctx["cwd"], path or ".")
            cap = max(1, min(300, int(max_hits or 80)))

            rg_bin = shutil.which("rg")
            if rg_bin and os.path.exists(abs_target):
                cmd = [rg_bin, "-n", "--no-heading", "--color", "never", "-m", str(cap), "--glob", "!.tfc/**"]
                if os.path.realpath(abs_target) == os.path.realpath(os.path.expanduser("~")):
                    for trap in sorted(HOME_TRAPS):
                        cmd.extend(["--glob", "!%s/**" % trap])
                if file_glob:
                    cmd.extend(["--glob", str(file_glob)])
                cmd.extend(["-e", str(pattern), abs_target])
                stdout = _run_polled(cmd, runtime_ctx["cwd"], runtime_ctx)
                lines = []
                root_prefix = os.path.realpath(runtime_ctx["cwd"]) + os.sep
                for raw in stdout.splitlines()[:cap]:
                    cleaned = raw[len(root_prefix):] if raw.startswith(root_prefix) else raw
                    lines.append(cleaned)
                if not lines:
                    return "(no matches for %r)" % pattern
                return finalize_tool_output("grep", "\n".join(lines), runtime_ctx)

            # Pure-Python fallback when ripgrep is absent.
            compiled = re.compile(str(pattern))
            hits = []
            targets = []
            if os.path.isfile(abs_target):
                targets.append(abs_target)
            else:
                skip = _skip_dirs_for(os.path.realpath(abs_target))
                for cur_root, dirs, files in os.walk(abs_target):
                    check_abort(runtime_ctx)
                    dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
                    for fname in sorted(files):
                        if file_glob and not fnmatch.fnmatch(fname, file_glob):
                            continue
                        targets.append(os.path.join(cur_root, fname))

            for fpath in targets:
                try:
                    with open(fpath, "r", encoding="utf-8", errors="replace") as handle:
                        for lineno, line in enumerate(handle, start=1):
                            if compiled.search(line):
                                rel = os.path.relpath(fpath, os.path.realpath(runtime_ctx["cwd"]))
                                hits.append("%s:%d:%s" % (rel, lineno, line.rstrip()[:180]))
                                if len(hits) >= cap:
                                    break
                except OSError:
                    continue
                if len(hits) >= cap:
                    break

            if not hits:
                return "(no matches for %r)" % pattern
            return finalize_tool_output("grep", "\n".join(hits), runtime_ctx)
        except (ToolError, re.error) as exc:
            return "Error: %s" % exc

    return TOOL(
        name="grep",
        description="Search workspace files for a regular expression and return file:line matches.",
        parameters={
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regular expression pattern."},
                "path": {"type": "string", "description": "Subdirectory or file to search (default '.')."},
                "file_glob": {"type": "string", "description": "Optional filename glob such as '*.py'."},
                "max_hits": {"type": "integer", "description": "Maximum matches to return (default 80)."},
            },
            "required": ["pattern"],
        },
        fn=_run_grep,
    )


def make_find_tool(runtime_ctx):
    """Build ``find`` matching relative file paths by glob."""

    def _run_find(pattern="*", path=".", max_results=120):
        """Find workspace files matching ``pattern`` under ``path``."""
        try:
            check_abort(runtime_ctx)
            abs_target, _ = resolve_workspace_path(runtime_ctx["cwd"], path or ".")
            cap = max(1, min(500, int(max_results or 120)))
            results = []
            root_real = os.path.realpath(runtime_ctx["cwd"])

            skip = _skip_dirs_for(os.path.realpath(abs_target))
            for cur_root, dirs, files in os.walk(abs_target):
                check_abort(runtime_ctx)
                dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
                for fname in sorted(files):
                    rel = os.path.relpath(os.path.join(cur_root, fname), root_real).replace(os.sep, "/")
                    if fnmatch.fnmatch(fname, pattern) or fnmatch.fnmatch(rel, pattern):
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

    return TOOL(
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


def make_ls_tool(runtime_ctx):
    """Build ``ls`` listing immediate directory entries."""

    def _run_ls(path="."):
        """List files and subdirectories inside ``path``."""
        try:
            check_abort(runtime_ctx)
            abs_target, rel_path = resolve_workspace_path(runtime_ctx["cwd"], path or ".")
            if not os.path.exists(abs_target):
                return "Error: path not found: %s" % rel_path
            if not os.path.isdir(abs_target):
                return "%s (%d bytes)" % (rel_path, os.path.getsize(abs_target))

            items = []
            for entry in sorted(os.listdir(abs_target)):
                if entry == ".tfc" or entry == ".git":
                    continue
                full = os.path.join(abs_target, entry)
                suffix = "/" if os.path.isdir(full) else ""
                items.append(entry + suffix)
            return finalize_tool_output("ls", "\n".join(items) if items else "(empty)", runtime_ctx)
        except ToolError as exc:
            return "Error: %s" % exc

    return TOOL(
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


def make_repo_map_tool(runtime_ctx):
    """Build ``repo_map`` combining AST symbol extraction, ``import_centrality``, and ``VectorIndex``."""

    def _run_repo_map(query="", path=".", top_k=12):
        """Rank repository modules and symbols relevant to ``query``."""
        try:
            check_abort(runtime_ctx)
            abs_target, _ = resolve_workspace_path(runtime_ctx["cwd"], path or ".")
            entries = build_repo_map(abs_target)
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

    return TOOL(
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

    return TOOL(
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
