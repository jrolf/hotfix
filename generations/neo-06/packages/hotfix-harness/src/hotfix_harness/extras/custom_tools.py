"""Custom tools: one Python file per tool in ``tools/``, loaded fresh each turn.

A file defines ``TOOL_SPEC`` (name, description, parameters) and
``run(args, context)``, or ``build_tools(context)`` returning
``thoughtflow.TOOL`` objects. Sources are checked before they are imported. A
file that fails is reported by name and error, and the others still load.
"""

import ast
import importlib.util
import os

from thoughtflow import TOOL

from hotfix_harness.config import BANNED_PROVIDER_WORDS, hotfix_home, project_hotfix_dir, project_legacy_tfc_dir
from hotfix_harness.extras.toolkit import adapt


BANNED_CALL_NAMES = frozenset({"eval", "exec", "__import__", "compile"})
BANNED_IMPORT_ROOTS = frozenset({"ctypes", "marshal", "pickle", "shelve"})


def source_errors(source, config=None):
    """Return why a tool source may not be loaded, or ``[]``.

    Example::

        >>> source_errors("import pickle")
        ["Disallowed import 'pickle'."]
    """
    errors = []
    low = str(source or "").lower()
    banned = (config or {}).get("disallowed_local_backends", BANNED_PROVIDER_WORDS)
    for word in banned or ():
        if str(word).lower() in low:
            errors.append("References the disallowed backend %r." % word)
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return ["SyntaxError: %s" % exc]
    for node in ast.walk(tree):
        modules = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module]
        for module in modules:
            root = str(module or "").split(".")[0]
            if root in BANNED_IMPORT_ROOTS:
                errors.append("Disallowed import %r." % root)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in BANNED_CALL_NAMES:
            errors.append("Disallowed call %r." % node.func.id)
    return errors


def _load_file(path, context):
    """Import one tool file and return its ``TOOL`` objects; raise ``ValueError`` when it cannot be used."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        source = handle.read()
    errors = source_errors(source, context.get("config"))
    if errors:
        raise ValueError(" ".join(errors))
    stem = os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location("hotfix_custom_tool_%s" % stem, path)
    module = importlib.util.module_from_spec(spec)
    # Run the checked text itself, so a stale bytecode cache never serves an old edit.
    exec(compile(source, path, "exec"), module.__dict__)
    if callable(getattr(module, "build_tools", None)):
        return [tool for tool in module.build_tools(context) or [] if isinstance(tool, TOOL)]
    tool_spec = getattr(module, "TOOL_SPEC", None)
    run = getattr(module, "run", None)
    if not isinstance(tool_spec, dict) or not callable(run):
        raise ValueError("Define TOOL_SPEC and run(args, context), or build_tools(context).")

    def _invoke(**kwargs):
        return run(kwargs, context)

    return [TOOL(
        name=str(tool_spec.get("name") or stem),
        description=str(tool_spec.get("description") or "Custom tool."),
        parameters=tool_spec.get("parameters") or {"type": "object", "properties": {}},
        fn=_invoke,
    )]


def discover(context, cwd=None, home_dir=None, trusted=False):
    """Return ``(tools_by_name, problems)`` from the person's and a trusted project's folders."""
    folders = [os.path.join(home_dir or hotfix_home(), "tools")]
    if cwd and trusted:
        folders.append(os.path.join(project_legacy_tfc_dir(cwd), "tools"))
        folders.append(os.path.join(project_hotfix_dir(cwd), "tools"))
    tools = {}
    problems = {}
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if fname.startswith((".", "_")) or not fname.endswith(".py"):
                continue
            path = os.path.join(folder, fname)
            try:
                for tool in _load_file(path, context):
                    tools[tool.name] = tool
            except Exception as exc:
                problems[path] = "%s: %s" % (type(exc).__name__, exc)
    return tools, problems


def entries(session, cwd, home_dir, reserved):
    """Return seam entries for the custom tools; report broken files and name clashes."""
    context = {"cwd": cwd, "config": session.config, "home_dir": home_dir}
    tools, problems = discover(context, cwd=cwd, home_dir=home_dir, trusted=session.trusted)
    for path, error in problems.items():
        session.report_problem("tool %s" % path, error)
    out = []
    for name, tool in sorted(tools.items()):
        if name in reserved:
            session.report_problem("tool %s" % name, "a built-in tool already has this name")
            continue
        out.append(adapt(tool, mutating=True))
    return out
