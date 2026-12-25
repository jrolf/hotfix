"""AST and regex symbol outline extractor and import-centrality ``repo_map`` builder.

Provides two core capabilities for the ``50k`` Context MMU and ``scout`` / ``architect`` tools:
  1. ``extract_code_outline(text, filename)``: Produces concise class/function signatures with
     ``start_line-end_line`` spans and first-line docstrings for pre-ingestion Dual-Rep digests
     and ``inspect_artifact_meta``.
  2. ``build_repo_map(root_dir, ...)``: Walks source files (skipping ``.git``, ``.venv``,
     ``node_modules``, ``.tfc``), extracts symbol cards and cross-file import edges, computes
     normalized in-degree ``import_centrality``, and ranks modules for ``0.7 * relevance +
     0.3 * import_centrality`` retrieval.
"""

import ast
import os
import re


SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build", ".tfc", ".hotfix",
})

HIDDEN_HARNESS_META_FILES = frozenset({
    "secrets.json",
    ".sage_baseline_tests.json",
})

SOURCE_EXTENSIONS = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs",
    ".scala", ".java", ".kt", ".c", ".h", ".cc", ".cpp", ".hpp",
    ".rb", ".php", ".cs", ".swift", ".sh",
})

_TS_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(class|interface|type|function|const)\s+([A-Za-z_$][A-Za-z0-9_$]*)"
)
_GO_SYMBOL_RE = re.compile(r"^\s*(func|type)\s+(?:\([^)]+\)\s*)?([A-Za-z_][A-Za-z0-9_]*)")
_RS_SYMBOL_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(fn|struct|enum|trait|impl)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_PY_FALLBACK_RE = re.compile(r"^(\s*)(?:async\s+)?(def|class)\s+([A-Za-z_][A-Za-z0-9_]*)\s*([(:].*)?$")
_IMPORT_SPEC_RE = re.compile(r"""(?:from|import)\s+['"]?([A-Za-z0-9_./-]+)['"]?""")


def _first_doc_line(node):
    """Extract the first non-empty docstring line from a Python AST node."""
    doc = ast.get_docstring(node)
    if not doc:
        return ""
    for line in doc.splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned[:120]
    return ""


def _extract_python_ast(text):
    """Extract top-level classes, methods, functions, and imports from Python source via ``ast``."""
    tree = ast.parse(text)
    symbols = []
    imports = []

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.module:
                imports.append(node.module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [arg.arg for arg in node.args.args]
            sig = "def %s(%s)" % (node.name, ", ".join(args[:6]))
            end_line = getattr(node, "end_lineno", node.lineno)
            symbols.append({
                "kind": "function",
                "name": node.name,
                "signature": sig,
                "start_line": node.lineno,
                "end_line": end_line,
                "doc": _first_doc_line(node),
            })
        elif isinstance(node, ast.ClassDef):
            end_line = getattr(node, "end_lineno", node.lineno)
            methods = []
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods.append(item.name)
            method_note = (" [methods: %s]" % ", ".join(methods[:8])) if methods else ""
            symbols.append({
                "kind": "class",
                "name": node.name,
                "signature": "class %s%s" % (node.name, method_note),
                "start_line": node.lineno,
                "end_line": end_line,
                "doc": _first_doc_line(node),
            })
    return symbols, imports


def _extract_regex_symbols(text, ext):
    """Fallback line-scanner symbol and import extractor for non-Python or syntax-broken files."""
    lines = text.splitlines()
    symbols = []
    imports = []

    pattern = _PY_FALLBACK_RE
    if ext in (".ts", ".tsx", ".js", ".jsx"):
        pattern = _TS_SYMBOL_RE
    elif ext == ".go":
        pattern = _GO_SYMBOL_RE
    elif ext == ".rs":
        pattern = _RS_SYMBOL_RE

    for idx, line in enumerate(lines, start=1):
        imp_match = _IMPORT_SPEC_RE.search(line)
        if imp_match:
            imports.append(imp_match.group(1))

        match = pattern.match(line)
        if not match:
            continue
        if pattern is _PY_FALLBACK_RE:
            indent, kind, name, tail = match.groups()
            if len(indent) > 4:
                continue
            sig = "%s %s%s" % (kind, name, (tail or "").strip()[:60])
        else:
            kind, name = match.group(1), match.group(2)
            sig = line.strip()[:90]
        symbols.append({
            "kind": kind,
            "name": name,
            "signature": sig,
            "start_line": idx,
            "end_line": min(len(lines), idx + 25),
            "doc": "",
        })
    return symbols, imports


def extract_code_outline(text, filename="snippet.py"):
    """Return ``(symbols_list, imports_list)`` for ``text`` based on ``filename`` extension."""
    _, ext = os.path.splitext(str(filename or "").lower())
    if ext == ".py" or not ext:
        try:
            return _extract_python_ast(text)
        except SyntaxError:
            return _extract_regex_symbols(text, ".py")
    return _extract_regex_symbols(text, ext)


def format_symbol_outline(symbols, max_items=25):
    """Format a list of symbol dicts into compact ``Lstart-Lend: signature`` lines."""
    if not symbols:
        return "(no top-level symbols detected)"
    lines = []
    for sym in symbols[:max_items]:
        doc_suffix = (" - %s" % sym["doc"]) if sym.get("doc") else ""
        lines.append(
            "  L%d-L%d: %s%s"
            % (sym["start_line"], sym["end_line"], sym["signature"], doc_suffix)
        )
    if len(symbols) > max_items:
        lines.append("  ... (%d more symbols)" % (len(symbols) - max_items))
    return "\n".join(lines)


def build_repo_map(root_dir, max_files=1500):
    """Scan ``root_dir`` and return plain-dict file symbol entries with ``import_centrality``."""
    root = os.path.abspath(root_dir)
    entries = []
    module_to_relpath = {}

    for current_root, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for fname in sorted(files):
            if fname in HIDDEN_HARNESS_META_FILES:
                continue
            _, ext = os.path.splitext(fname.lower())
            if ext not in SOURCE_EXTENSIONS:
                continue
            full_path = os.path.join(current_root, fname)
            rel_path = os.path.relpath(full_path, root)
            try:
                if os.path.getsize(full_path) > 512 * 1024:
                    continue
                with open(full_path, "r", encoding="utf-8", errors="replace") as handle:
                    body = handle.read()
            except OSError:
                continue

            symbols, imports = extract_code_outline(body, fname)
            stem_dotted = os.path.splitext(rel_path)[0].replace(os.sep, ".")
            module_to_relpath[stem_dotted] = rel_path
            module_to_relpath[os.path.basename(os.path.splitext(rel_path)[0])] = rel_path

            entries.append({
                "path": rel_path,
                "line_count": len(body.splitlines()),
                "symbols": symbols,
                "imports": imports,
                "in_degree": 0,
                "centrality": 0.0,
            })
            if len(entries) >= max_files:
                break
        if len(entries) >= max_files:
            break

    by_path = {entry["path"]: entry for entry in entries}
    for entry in entries:
        seen_targets = set()
        for raw_imp in entry["imports"]:
            cleaned = raw_imp.strip("./").replace("/", ".")
            target_path = module_to_relpath.get(cleaned)
            if not target_path and "." in cleaned:
                tail = cleaned.split(".")[-1]
                target_path = module_to_relpath.get(tail)
            if target_path and target_path != entry["path"] and target_path not in seen_targets:
                seen_targets.add(target_path)
                by_path[target_path]["in_degree"] += 1

    max_deg = max((entry["in_degree"] for entry in entries), default=0)
    for entry in entries:
        if max_deg > 0:
            entry["centrality"] = round(float(entry["in_degree"]) / float(max_deg), 4)
        else:
            entry["centrality"] = 0.0
    return entries


def format_repo_map(entries, vector_index=None, query="", top_k=10):
    """Rank ``entries`` by ``0.7 * relevance + 0.3 * centrality`` and render a compact text map."""
    if not entries:
        return "(no source files indexed)"

    query_scores = {}
    if query:
        if vector_index is not None:
            hits = vector_index.search(query, top_k=max(top_k * 3, 20), kind="repo_symbol")
            for hit in hits:
                path = hit.get("path")
                if path:
                    query_scores[path] = max(query_scores.get(path, 0.0), float(hit.get("score", 0.0)))
        if not query_scores:
            tokens = [tok for tok in re.split(r"[^a-zA-Z0-9_]+", query.lower()) if len(tok) >= 2]
            for entry in entries:
                haystack = (
                    entry["path"].lower()
                    + " "
                    + " ".join(s["name"].lower() + " " + s.get("doc", "").lower() for s in entry["symbols"])
                )
                matched = sum(1 for tok in tokens if tok in haystack)
                if tokens:
                    query_scores[entry["path"]] = float(matched) / float(len(tokens))

    scored = []
    for entry in entries:
        rel = query_scores.get(entry["path"], 0.0)
        combined = (0.70 * rel + 0.30 * entry["centrality"]) if query else entry["centrality"]
        scored.append((combined, entry["line_count"], entry))

    scored.sort(key=lambda item: (-item[0], item[2]["path"]))
    lines = []
    for score, _, entry in scored[:top_k]:
        lines.append("%s (%d lines, score=%.3f):" % (entry["path"], entry["line_count"], score))
        lines.append(format_symbol_outline(entry["symbols"], max_items=10))
    return "\n".join(lines)
