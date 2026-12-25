"""Syntax-aware structural code search tool ``ast_search`` (``ast-grep`` + pure-Python ``ast`` fallback)."""

import ast
import json
import os
import re
import subprocess

from thoughtflow import TOOL

from hotfix_harness.index.symbols import HIDDEN_HARNESS_META_FILES, SKIP_DIRS, SOURCE_EXTENSIONS, extract_code_outline
from hotfix_harness.tools.common import (
    EXTERNAL_READ_PREFIXES,
    ToolError,
    check_abort,
    finalize_tool_output,
    is_external_label,
    resolve_workspace_path,
)
from hotfix_harness.tools.toolchain import ensure_recon_toolchain


_EXT_TO_LANG = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".rs": "rust",
    ".go": "go",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".java": "java",
}

_META_CALL_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\(")
_META_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)")
_META_CLASS_RE = re.compile(r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)")


def _callee_dotted_name(node):
    """Extract dotted function/method name from an ``ast.Call.func`` node."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _callee_dotted_name(node.value)
        return ("%s.%s" % (prefix, node.attr)) if prefix else node.attr
    return ""


def _python_ast_search(abs_target, root_real, pattern, kind="any", max_hits=60, runtime_ctx=None):
    """Search Python AST nodes structurally across ``abs_target`` without external binaries."""
    raw_pat = str(pattern or "").strip()
    inferred_kind = str(kind or "any").strip().lower()
    target_symbol = raw_pat

    m_def = _META_DEF_RE.match(raw_pat)
    m_cls = _META_CLASS_RE.match(raw_pat)
    m_call = _META_CALL_RE.match(raw_pat)
    if m_def:
        inferred_kind = "function"
        target_symbol = m_def.group(1)
    elif m_cls:
        inferred_kind = "class"
        target_symbol = m_cls.group(1)
    elif m_call:
        inferred_kind = "call"
        target_symbol = m_call.group(1)
    else:
        # Strip ast-grep metavariables ($X, $$$ARGS) if present.
        cleaned = re.sub(r"\$\$?\$?[A-Za-z0-9_]*", "", raw_pat).strip(" ():,.")
        if cleaned:
            target_symbol = cleaned

    needle_lower = target_symbol.lower()
    py_files = []
    if os.path.isfile(abs_target):
        if abs_target.endswith(".py"):
            py_files.append(abs_target)
    else:
        for cur_root, dirs, files in os.walk(abs_target):
            if runtime_ctx is not None:
                check_abort(runtime_ctx)
            dirs[:] = sorted(
                d for d in dirs
                if d not in SKIP_DIRS and d not in (".hotfix", ".tfc") and not d.startswith(".")
            )
            for fname in sorted(files):
                if fname in HIDDEN_HARNESS_META_FILES:
                    continue
                if fname.endswith(".py"):
                    py_files.append(os.path.join(cur_root, fname))

    hits = []
    for fpath in py_files:
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as handle:
                src = handle.read()
            tree = ast.parse(src, filename=fpath)
        except (SyntaxError, ValueError, OSError):
            continue
        lines = src.splitlines()
        rel = os.path.relpath(fpath, root_real).replace(os.sep, "/")

        for node in ast.walk(tree):
            if inferred_kind in ("any", "function") and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if needle_lower in node.name.lower():
                    start = node.lineno
                    end = getattr(node, "end_lineno", start) or start
                    sig_line = lines[start - 1].strip()[:180] if 1 <= start <= len(lines) else node.name
                    hits.append((rel, start, "%s:%d-%d: [function] %s" % (rel, start, end, sig_line)))
            elif inferred_kind in ("any", "class") and isinstance(node, ast.ClassDef):
                if needle_lower in node.name.lower():
                    start = node.lineno
                    end = getattr(node, "end_lineno", start) or start
                    sig_line = lines[start - 1].strip()[:180] if 1 <= start <= len(lines) else node.name
                    hits.append((rel, start, "%s:%d-%d: [class] %s" % (rel, start, end, sig_line)))
            elif inferred_kind in ("any", "call") and isinstance(node, ast.Call):
                callee = _callee_dotted_name(node.func)
                if callee and (
                    callee.lower() == needle_lower
                    or callee.lower().endswith("." + needle_lower)
                    or needle_lower in callee.lower()
                ):
                    start = node.lineno
                    end = getattr(node, "end_lineno", start) or start
                    snippet = lines[start - 1].strip()[:180] if 1 <= start <= len(lines) else callee
                    hits.append((rel, start, "%s:%d-%d: [call] %s" % (rel, start, end, snippet)))
            elif inferred_kind in ("any", "import") and isinstance(node, (ast.Import, ast.ImportFrom)):
                mod_name = getattr(node, "module", "") or ""
                alias_names = [a.name for a in getattr(node, "names", [])]
                joined = " ".join([mod_name] + alias_names).lower()
                if needle_lower in joined:
                    start = node.lineno
                    snippet = lines[start - 1].strip()[:180] if 1 <= start <= len(lines) else joined
                    hits.append((rel, start, "%s:%d-%d: [import] %s" % (rel, start, start, snippet)))

        if len(hits) >= max_hits:
            break

    hits.sort(key=lambda item: (item[0], item[1]))
    deduped = []
    seen = set()
    for _, _, text in hits:
        if text not in seen:
            seen.add(text)
            deduped.append(text)
            if len(deduped) >= max_hits:
                break
    return deduped


def _outline_symbol_fallback(abs_target, root_real, pattern, max_hits=60, runtime_ctx=None):
    """Fallback structural symbol search across non-Python source files via ``extract_code_outline``."""
    needle = str(pattern or "").strip().lower()
    hits = []
    targets = [abs_target] if os.path.isfile(abs_target) else []
    if not targets:
        for cur_root, dirs, files in os.walk(abs_target):
            if runtime_ctx is not None:
                check_abort(runtime_ctx)
            dirs[:] = sorted(
                d for d in dirs
                if d not in SKIP_DIRS and d not in (".hotfix", ".tfc") and not d.startswith(".")
            )
            for fname in sorted(files):
                if fname in HIDDEN_HARNESS_META_FILES:
                    continue
                _, ext = os.path.splitext(fname.lower())
                if ext in SOURCE_EXTENSIONS and ext != ".py":
                    targets.append(os.path.join(cur_root, fname))
    for fpath in targets:
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as handle:
                src = handle.read()
        except OSError:
            continue
        rel = os.path.relpath(fpath, root_real).replace(os.sep, "/")
        symbols, _ = extract_code_outline(src, rel)
        for sym in symbols:
            if needle in sym["name"].lower() or needle in sym["signature"].lower():
                hits.append(
                    "%s:%d-%d: [%s] %s"
                    % (rel, sym["start_line"], sym["end_line"], sym["kind"], sym["signature"][:180])
                )
                if len(hits) >= max_hits:
                    return hits
    return hits


def make_ast_search_tool(runtime_ctx):
    """Build ``ast_search`` backed by ``ast-grep --json=stream`` + pure-Python ``ast`` fallback."""

    def _run_ast_search(pattern, path=".", lang="", kind="any", max_hits=60):
        """Run syntax-aware structural search across workspace code."""
        try:
            check_abort(runtime_ctx)
            raw_pat = str(pattern or "").strip()
            if not raw_pat:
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
                return "Error: path not found: %s" % path
            cap = max(1, min(200, int(max_hits or 60)))
            is_self = is_external_label(rel_label)
            if is_self:
                root_real = abs_target if os.path.isdir(abs_target) else os.path.dirname(abs_target)
                rel_prefix = rel_label if os.path.isdir(abs_target) else os.path.dirname(rel_label)
            else:
                root_real = os.path.realpath(runtime_ctx["cwd"])
                rel_prefix = ""

            def _with_prefix(hits_list):
                if not rel_prefix:
                    return hits_list
                out = []
                for h in hits_list:
                    if h.startswith("./"):
                        h = h[2:]
                    out.append("%s/%s" % (rel_prefix.rstrip("/"), h))
                return out

            toolchain = ensure_recon_toolchain(home_dir=runtime_ctx.get("home_dir"))
            sg_info = (toolchain.get("tools") or {}).get("ast-grep") or {}
            sg_bin = sg_info.get("path") if sg_info.get("available") else None

            lang_norm = str(lang or "").strip().lower()
            if not lang_norm and os.path.isfile(abs_target):
                _, ext = os.path.splitext(abs_target.lower())
                lang_norm = _EXT_TO_LANG.get(ext, "")

            # Use ast-grep when structural pattern syntax ($, (), def/class/fn) or explicit lang is provided.
            is_structural_pat = any(tok in raw_pat for tok in ("$", "(", "{", "def ", "class ", "fn ", "func ", "import "))
            if sg_bin and (is_structural_pat or lang_norm):
                cmd = [sg_bin, "run", "--json=stream", "-p", raw_pat]
                if lang_norm:
                    cmd.extend(["-l", lang_norm])
                cmd.append(abs_target)
                try:
                    proc = subprocess.run(
                        cmd,
                        cwd=runtime_ctx["cwd"],
                        capture_output=True,
                        text=True,
                        timeout=12.0,
                    )
                    sg_hits = []
                    for line in (proc.stdout or "").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                        except ValueError:
                            continue
                        f_raw = str(rec.get("file") or "")
                        f_abs = f_raw if os.path.isabs(f_raw) else os.path.join(runtime_ctx["cwd"], f_raw)
                        rel = os.path.relpath(os.path.realpath(f_abs), root_real).replace(os.sep, "/")
                        if rel.startswith((".hotfix/", ".tfc/")) or os.path.basename(rel) in HIDDEN_HARNESS_META_FILES:
                            continue
                        rng = rec.get("range") or {}
                        s_line = int(((rng.get("start") or {}).get("line") or 0)) + 1
                        e_line = int(((rng.get("end") or {}).get("line") or (s_line - 1))) + 1
                        snippet = " ".join(str(rec.get("text") or "").splitlines())[:180]
                        sg_hits.append("%s:%d-%d: %s" % (rel, s_line, max(s_line, e_line), snippet))
                        if len(sg_hits) >= cap:
                            break
                    if sg_hits:
                        return finalize_tool_output("ast_search", "\n".join(_with_prefix(sg_hits)), runtime_ctx)
                except subprocess.TimeoutExpired:
                    pass

            # Tier 2: Pure-Python AST structural search + multi-language symbol outline fallback.
            hits = []
            if not lang_norm or lang_norm in ("python", "py"):
                hits.extend(
                    _python_ast_search(
                        abs_target,
                        root_real=root_real,
                        pattern=raw_pat,
                        kind=kind,
                        max_hits=cap,
                        runtime_ctx=runtime_ctx,
                    )
                )
            if len(hits) < cap and lang_norm not in ("python", "py"):
                hits.extend(
                    _outline_symbol_fallback(
                        abs_target,
                        root_real=root_real,
                        pattern=raw_pat,
                        max_hits=cap - len(hits),
                        runtime_ctx=runtime_ctx,
                    )
                )

            if not hits:
                return "(no structural AST matches for %r)" % raw_pat
            return finalize_tool_output("ast_search", "\n".join(_with_prefix(hits[:cap])), runtime_ctx)
        except ToolError as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="ast_search",
        description=(
            "Syntax-aware structural code search for function/class definitions, call sites, and imports "
            "(powered by ast-grep when installed plus pure-Python AST and multi-language symbol fallbacks). "
            "Accepts either a symbol name ('execute_specialist_loop') or an ast-grep pattern ('fn($$$ARGS)')."
        ),
        parameters={
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Symbol name or structural AST pattern (e.g. 'MMUAgent' or 'run_stages($$$ARGS)').",
                },
                "path": {"type": "string", "description": "Directory or file scope (default '.')."},
                "lang": {"type": "string", "description": "Optional language ('python', 'typescript', 'go', 'rust')."},
                "kind": {
                    "type": "string",
                    "enum": ["any", "function", "class", "call", "import"],
                    "description": "Optional AST node kind filter (default 'any').",
                },
                "max_hits": {"type": "integer", "description": "Maximum structural matches (default 60)."},
            },
            "required": ["pattern"],
        },
        fn=_run_ast_search,
    )
    tool.concurrent_safe = True
    return tool
