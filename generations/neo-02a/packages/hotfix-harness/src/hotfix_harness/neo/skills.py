"""NEO workspace skills: shape triggers, catalog injection, and on-demand reads.

Builtin playbooks live under ``neo/skills/<name>/SKILL.md``. Interactive sessions
may also load ``~/.hotfix/skills`` and trusted project ``.hotfix/skills``.
Eval sessions with ``--bare`` still load builtins; they skip home and project trees.

This module stays inside the NEO boundary. It does not import ``hotfix_harness.prompt``.
"""

import json
import os
import re


_BUILTIN_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills")
_BUILTIN_NAMES = (
    "repo-with-tests",
    "single-file-contract",
    "contained-workspace",
    "chained-substeps",
)
# Virtual path the catalog documents for on-demand loads.
CATALOG_READ_PREFIX = ".hotfix/neo-skills/"
CATALOG_LINE_BUDGET = 1200
LOADED_BODY_CHARS = 4500
LOADED_BODY_PER_SKILL = 1400

_FORBIDDEN_BODY_RE = re.compile(
    r"sage_|"
    r"\bSAGE-\d+|\bSAGE_\d+|\bTerminal-Bench\b|\bAstropy\b|\bSphinx\b|\bOpenLibrary\b|"
    r"hidden.?test|gold\s+file",
    re.IGNORECASE,
)

_FRONTMATTER_SPLIT = re.compile(r"^---\s*$", re.MULTILINE)
_READ_VIRTUAL_RE = re.compile(
    r"^\.hotfix/neo-skills/([a-z0-9_-]+)/SKILL\.md$",
    re.IGNORECASE,
)

_SOURCE_EXT_RE = re.compile(
    r"\.(py|js|jsx|ts|tsx|go|rs|java|c|cc|cpp|h|hpp|rb|php|cs|swift|kt|m|mm)$",
    re.IGNORECASE,
)
def skills_enabled(config):
    """Return True when the ``neo_skills`` switch is on (missing key means on).

    Example::

        >>> skills_enabled({})
        True
        >>> skills_enabled({"neo_skills": False})
        False
    """
    if not config:
        return True
    if "neo_skills" not in config:
        return True
    return bool(config.get("neo_skills"))


def validate_skill_body(text):
    """Return ``None`` when ``text`` is clean, else a short violation reason.

    Builtin and custom bodies must not encode benchmark answers or task ids.
    """
    body = str(text or "")
    match = _FORBIDDEN_BODY_RE.search(body)
    if match:
        return "forbidden token %r" % match.group(0)
    return None


def workspace_shapes(cwd):
    """Return a dict of builtin shape names to booleans for ``cwd``.

    Shapes are general workspace fingerprints, never SAGE task ids.
    """
    root = os.path.realpath(cwd or "")
    shapes = {name: False for name in _BUILTIN_NAMES}
    if not root or not os.path.isdir(root):
        return shapes

    shapes["repo-with-tests"] = _shape_repo_with_tests(root)
    shapes["single-file-contract"] = _shape_single_file_contract(root)
    shapes["contained-workspace"] = _shape_contained_workspace(root)
    shapes["chained-substeps"] = _shape_chained_substeps(root)
    return shapes


def discover_skills(cwd, config=None, home_dir=None):
    """Return merged skill dicts (builtin first, then home, then trusted project).

    Each dict has ``name``, ``description``, ``trigger``, ``body``, and ``source``.
    """
    config = config or {}
    by_name = {}
    for name in _BUILTIN_NAMES:
        parsed = _load_skill_file(os.path.join(_BUILTIN_ROOT, name, "SKILL.md"), source="builtin")
        if parsed:
            by_name[parsed["name"]] = parsed

    if config.get("bare"):
        return _sorted_skills(by_name)

    profile = str(config.get("profile") or "eval").lower()
    home = _hotfix_home(home_dir)
    _load_skills_root(os.path.join(home, "skills"), by_name, source="home")

    if profile != "eval" and _repo_trusted(cwd, home):
        project_skills = os.path.join(root_hotfix_dir(cwd), "skills")
        _load_skills_root(project_skills, by_name, source="project")

    return _sorted_skills(by_name)


def prepare_prefix(cwd, config=None, home_dir=None):
    """Return ``(prefix_text, events)`` for matched skills at turn start.

    ``prefix_text`` holds a short catalog plus full bodies for triggers that
    fired. ``events`` is a list of ``hotfix_neo_skill`` records.
    """
    config = config or {}
    if not skills_enabled(config):
        return "", []

    shapes = workspace_shapes(cwd)
    catalog = discover_skills(cwd, config=config, home_dir=home_dir)
    events = []
    matched = []
    for skill in catalog:
        name = skill["name"]
        if name in shapes and shapes[name]:
            matched.append(skill)
            events.append(_skill_event(skill, reason="workspace_shape", shape=name))

    catalog_text = _format_catalog(catalog, cwd)
    bodies_text = _format_loaded_bodies(matched)

    parts = []
    if catalog_text:
        parts.append(catalog_text)
    if bodies_text:
        parts.append(bodies_text)
    return "\n\n".join(parts).strip(), events


def try_read_skill_path(cwd, config, raw_path, home_dir=None, emit=None):
    """Return skill body text when ``raw_path`` is a virtual catalog read.

    Returns ``None`` when the path is not a skill read or skills are disabled.
    """
    if not skills_enabled(config or {}):
        return None
    rel = str(raw_path or "").strip().replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    match = _READ_VIRTUAL_RE.match(rel)
    if not match:
        return None
    name = match.group(1).lower()
    catalog = discover_skills(cwd, config=config or {}, home_dir=home_dir)
    skill = None
    for row in catalog:
        if row["name"] == name:
            skill = row
            break
    if skill is None:
        return "No builtin or installed skill named %r. See the NEO skills catalog in the system prefix." % name
    violation = validate_skill_body(skill["body"])
    if violation:
        return "Skill %r is blocked: %s" % (name, violation)
    if emit is not None:
        emit(_skill_event(skill, reason="catalog_read", shape=""))
    return skill["body"]


# ---------------------------------------------------------------------- shapes

def _shape_repo_with_tests(root):
    """Return True when the tree looks like a project with runnable tests."""
    if os.path.isdir(os.path.join(root, "tests")):
        return True
    if os.path.isdir(os.path.join(root, "test")):
        return True
    return _has_test_runner_metadata(root)


def _has_test_runner_metadata(root):
    """Return True when common test-runner markers exist at the repo root."""
    markers = (
        "pytest.ini",
        "tox.ini",
        "noxfile.py",
        "Cargo.toml",
        "go.mod",
    )
    for name in markers:
        if os.path.isfile(os.path.join(root, name)):
            return True
    pyproject = os.path.join(root, "pyproject.toml")
    if os.path.isfile(pyproject):
        try:
            with open(pyproject, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read().lower()
        except OSError:
            text = ""
        if "pytest" in text or "[tool.pytest" in text:
            return True
    setup_cfg = os.path.join(root, "setup.cfg")
    if os.path.isfile(setup_cfg):
        try:
            with open(setup_cfg, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read().lower()
        except OSError:
            text = ""
        if "[tool:pytest]" in text or "pytest" in text:
            return True
    makefile = os.path.join(root, "Makefile")
    if os.path.isfile(makefile):
        try:
            with open(makefile, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read().lower()
        except OSError:
            text = ""
        if re.search(r"\btest\b", text):
            return True
    package_json = os.path.join(root, "package.json")
    if os.path.isfile(package_json):
        try:
            with open(package_json, "r", encoding="utf-8", errors="replace") as handle:
                data = json.loads(handle.read())
        except (OSError, ValueError):
            data = {}
        scripts = data.get("scripts") if isinstance(data, dict) else {}
        if isinstance(scripts, dict):
            for key in scripts:
                if "test" in str(key).lower():
                    return True
    return False


def _shape_single_file_contract(root):
    """Return True for TASK.md plus one primary solution source file."""
    task_md = os.path.join(root, "TASK.md")
    if not os.path.isfile(task_md):
        return False
    candidates = []
    for name in sorted(os.listdir(root)):
        if name.startswith("."):
            continue
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        if not _SOURCE_EXT_RE.search(name):
            continue
        if name.lower() in ("task.md",):
            continue
        candidates.append(name)
    if len(candidates) == 1:
        return True
    solution = os.path.join(root, "solution.py")
    return os.path.isfile(solution)


def _shape_contained_workspace(root):
    """Return True when a mirror dir or exec wrapper is present."""
    if os.path.isfile(os.path.join(root, "tb_exec")):
        return True
    if os.path.isdir(os.path.join(root, "container_workdir")):
        return True
    return False


def _shape_chained_substeps(root):
    """Return True when ``solution.py`` has multiple stub functions."""
    path = os.path.join(root, "solution.py")
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return False
    func_lines = re.findall(r"^\s*def\s+[A-Za-z_][A-Za-z0-9_]*\s*\(", text, re.MULTILINE)
    if len(func_lines) < 2:
        return False
    stub_markers = re.findall(
        r"^\s*(pass|\.\.\.|raise\s+NotImplementedError\b)",
        text,
        re.MULTILINE | re.IGNORECASE,
    )
    return len(stub_markers) >= 2


# ---------------------------------------------------------------------- loading

def _load_skills_root(root, by_name, source):
    """Load every ``<name>/SKILL.md`` under ``root`` into ``by_name``."""
    if not root or not os.path.isdir(root):
        return
    for entry in sorted(os.listdir(root)):
        if entry.startswith("."):
            continue
        path = os.path.join(root, entry, "SKILL.md")
        if not os.path.isfile(path):
            continue
        parsed = _load_skill_file(path, source=source)
        if parsed:
            by_name[parsed["name"]] = parsed


def _load_skill_file(path, source="builtin"):
    """Parse one ``SKILL.md`` file into a skill dict, or return ``None``."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            raw = handle.read()
    except OSError:
        return None
    meta, body = _parse_frontmatter(raw)
    body = body.strip()
    if not body:
        return None
    default_name = os.path.basename(os.path.dirname(path))
    name = str(meta.get("name") or default_name).strip().lower()
    trigger = str(meta.get("trigger") or meta.get("description") or "").strip()
    description = str(meta.get("description") or trigger or _first_line(body)).strip()
    violation = validate_skill_body(body)
    if violation:
        body = "[skill body blocked: %s]" % violation
    return {
        "name": name,
        "trigger": trigger or description,
        "description": description,
        "body": body,
        "source": source,
        "path": path,
    }


def _parse_frontmatter(text):
    """Return ``(meta_dict, body)`` for a small YAML-like frontmatter block."""
    raw = str(text or "")
    if not raw.startswith("---"):
        return {}, raw
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}, raw
    meta = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip().lower()] = value.strip().strip('"').strip("'")
    body = "\n".join(lines[end + 1 :])
    return meta, body


def _first_line(text):
    """Return the first non-empty line of ``text``."""
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return ""


def _sorted_skills(by_name):
    """Return skills sorted with builtins first, then the rest by name."""
    out = []
    seen = set()
    for name in _BUILTIN_NAMES:
        if name in by_name:
            out.append(by_name[name])
            seen.add(name)
    for name in sorted(by_name):
        if name not in seen:
            out.append(by_name[name])
    return out


def _format_catalog(catalog, cwd):
    """Return the short catalog section injected into the frozen prefix."""
    if not catalog:
        return ""
    lines = ["## NEO skills catalog", "One-line playbooks for this workspace shape."]
    used = sum(len(line) for line in lines)
    for skill in catalog:
        row = "- %s: %s" % (skill["name"], skill["description"])
        if used + len(row) > CATALOG_LINE_BUDGET:
            lines.append("- ... additional skills omitted to save prefix space")
            break
        lines.append(row)
        used += len(row)
    lines.append(
        "Bodies for matching shapes are included below. To load another skill by name, "
        'read ``%s<name>/SKILL.md`` (for example ``%srepo-with-tests/SKILL.md``).'
        % (CATALOG_READ_PREFIX, CATALOG_READ_PREFIX)
    )
    return "\n".join(lines)


def _format_loaded_bodies(matched):
    """Return full text for matched skills, capped so the prefix stays short."""
    if not matched:
        return ""
    lines = ["## Loaded skill bodies"]
    budget = LOADED_BODY_CHARS
    for skill in matched:
        header = "### %s" % skill["name"]
        body = skill["body"]
        if len(body) > LOADED_BODY_PER_SKILL:
            body = body[:LOADED_BODY_PER_SKILL] + "\n[truncated]"
        block = header + "\n" + body
        if len(block) > budget:
            lines.append("### %s\n[body omitted: prefix cap]" % skill["name"])
            break
        lines.append(block)
        budget -= len(block)
    return "\n\n".join(lines)


def _skill_event(skill, reason, shape):
    """Return one ``hotfix_neo_skill`` event dict."""
    return {
        "type": "hotfix_neo_skill",
        "name": skill["name"],
        "trigger": skill.get("trigger") or skill.get("description") or "",
        "reason": reason,
        "shape": shape or "",
        "source": skill.get("source") or "",
    }


# ---------------------------------------------------------------------- trust / paths

def _hotfix_home(home_dir=None):
    """Return the Hotfix home directory without importing adopted config."""
    if home_dir:
        return os.path.realpath(home_dir)
    env = os.environ.get("HOTFIX_HOME") or os.environ.get("TFC_HOME") or ""
    if env:
        return os.path.realpath(os.path.expanduser(env))
    return os.path.realpath(os.path.join(os.path.expanduser("~"), ".hotfix"))


def root_hotfix_dir(cwd):
    """Return ``<cwd>/.hotfix`` when that directory exists or may be created."""
    return os.path.join(os.path.realpath(cwd or ""), ".hotfix")


def _repo_trusted(cwd, home):
    """Return True when project-local skills may load (interactive untrusted gate)."""
    if not cwd:
        return False
    if _is_unscoped_home_cwd(cwd):
        return False
    real = os.path.realpath(os.path.abspath(cwd))
    untrusted_path = os.path.join(home, "untrusted_repos.json")
    untrusted = _load_json_dict(untrusted_path)
    for revoked_root in untrusted:
        if real == revoked_root or real.startswith(revoked_root + os.sep):
            return False
    return True


def _is_unscoped_home_cwd(cwd):
    """Return True when ``cwd`` is the user home directory itself."""
    home = os.path.realpath(os.path.expanduser("~"))
    here = os.path.realpath(os.path.abspath(cwd))
    return here == home


def _load_json_dict(path):
    """Load a JSON object from ``path``, or return ``{}``."""
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}