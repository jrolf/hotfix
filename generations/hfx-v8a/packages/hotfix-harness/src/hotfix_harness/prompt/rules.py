"""Two-trigger rule loader and cache-safe Zone 3 injector for TFC V3.

At runtime, TFC V3 reads rules strictly from ``<HOTFIX_HOME>/rules/*.md`` and
``<cwd>/.tfc/rules/*.md`` (plus root and lazy subtree ``AGENTS.md``). It NEVER reads
``.cursor/``, ``.agents/``, or ``.claude/`` directly; external configs enter via
``tfc import apply``.

Two deterministic triggers:
  1. ``always`` rules: injected into Zone 2 under ``zone2_rules_cap_tokens`` (default 1,800).
     Rules that do not fit within the cap are demoted to compact one-line pointers so Zone 2
     never inflates uncontrollably.
  2. ``globs`` rules + lazy subtree ``AGENTS.md``: injected once into Zone 3 tool results
     when a matching file path is touched.
"""

import fnmatch
import os

from hotfix_harness.config import hotfix_home, project_hotfix_dir, project_legacy_tfc_dir
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.prompt.frontmatter import first_summary_line, parse_frontmatter
from hotfix_harness.relpath import normalize_rel_path


def _parse_rule_file(path, source_scope="project"):
    """Parse a Markdown rule file into a normalized plain dict."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            raw = handle.read()
    except OSError:
        return None

    meta, body = parse_frontmatter(raw)
    body_clean = body.strip()
    if not body_clean:
        return None

    raw_globs = meta.get("globs") or meta.get("paths") or []
    if isinstance(raw_globs, str):
        globs = [g.strip() for g in raw_globs.split(",") if g.strip()]
    elif isinstance(raw_globs, list):
        globs = [str(g).strip() for g in raw_globs if str(g).strip()]
    else:
        globs = []

    always_flag = bool(meta.get("always") or meta.get("alwaysApply"))
    # A rule with neither globs nor explicit always=false defaults to always-on.
    if not globs and meta.get("always") is not False and meta.get("alwaysApply") is not False:
        always_flag = True

    stem = os.path.splitext(os.path.basename(path))[0]
    desc = str(meta.get("description") or "").strip() or first_summary_line(body_clean)
    return {
        "name": stem,
        "filename": os.path.basename(path),
        "path": path,
        "scope": source_scope,
        "always": always_flag,
        "globs": globs,
        "description": desc,
        "body": body_clean,
    }


def _normalize_inline_rule(raw, idx):
    """Normalize an inline rule dict from ``team.json`` into the standard rule shape."""
    if not isinstance(raw, dict):
        return None
    body = str(raw.get("body") or "").strip()
    if not body:
        return None
    globs = raw.get("globs") or []
    if isinstance(globs, str):
        globs = [g.strip() for g in globs.split(",") if g.strip()]
    else:
        globs = [str(g).strip() for g in globs if str(g).strip()]
    always = bool(raw.get("always", not globs))
    name = str(raw.get("name") or ("team_rule_%d" % idx)).strip()
    return {
        "name": name,
        "filename": name + ".md",
        "path": "<team.json>",
        "scope": "team",
        "always": always,
        "globs": globs,
        "description": str(raw.get("description") or "").strip() or first_summary_line(body),
        "body": body,
    }


def load_workspace_rules(cwd, home_dir=None, bare=False, trusted=True, inline_rules=None, hermetic=False):
    """Load rules from optional ``inline_rules`` and (unless ``bare``/``hermetic``) ``.tfc/rules``."""
    if bare:
        return []

    by_name = {}
    for idx, raw in enumerate(inline_rules or []):
        parsed = _normalize_inline_rule(raw, idx)
        if parsed:
            by_name[parsed["name"]] = parsed

    if not hermetic:
        roots = [("user", os.path.join(home_dir or hotfix_home(), "rules"))]
        if cwd and trusted:
            roots.append(("project", os.path.join(project_hotfix_dir(cwd), "rules")))
            legacy = os.path.join(project_legacy_tfc_dir(cwd), "rules")
            if os.path.isdir(legacy):
                roots.append(("project-legacy", legacy))

        for scope_label, folder in roots:
            if not os.path.isdir(folder):
                continue
            for fname in sorted(os.listdir(folder)):
                if fname.startswith(".") or not fname.endswith((".md", ".txt")):
                    continue
                parsed = _parse_rule_file(os.path.join(folder, fname), source_scope=scope_label)
                if parsed:
                    by_name[parsed["name"]] = parsed

    return [by_name[k] for k in sorted(by_name.keys())]


def load_always_rules(cwd, home_dir=None, cap_tokens=1800, bare=False, trusted=True, model_id=None, inline_rules=None, hermetic=False):
    """Compile Zone 2 ``always`` rules under ``cap_tokens``, demoting overflow to pointers."""
    rules = [
        r
        for r in load_workspace_rules(
            cwd,
            home_dir=home_dir,
            bare=bare,
            trusted=trusted,
            inline_rules=inline_rules,
            hermetic=hermetic,
        )
        if r["always"]
    ]
    if not rules:
        return ""

    cal = default_calibrator()
    cap = max(200, int(cap_tokens or 1800))
    included = []
    demoted = []
    used = 0

    for rule in rules:
        block = "[Rule: %s]\n%s" % (rule["name"], rule["body"])
        tok = cal.estimate_text(block, model_id=model_id)
        if used + tok <= cap:
            included.append(block)
            used += tok
        else:
            demoted.append("- %s: %s (read on demand: %s)" % (rule["name"], rule["description"], rule["path"]))

    parts = list(included)
    if demoted:
        parts.append("Additional Always Rules (demoted to pointers to respect Zone 2 budget):\n" + "\n".join(demoted))
    return "\n\n".join(parts).strip()


def _collect_subtree_agents_md(cwd, rel_path, fired_paths):
    """Walk ancestor directories between ``rel_path`` and ``cwd`` for unseen subtree ``AGENTS.md``."""
    if not cwd or not rel_path:
        return []
    abs_cwd = os.path.realpath(cwd)
    target = rel_path if os.path.isabs(rel_path) else os.path.join(abs_cwd, rel_path)
    cur_dir = os.path.realpath(os.path.dirname(target))

    # Collect from shallowest subtree down to touched file's directory, excluding root cwd/AGENTS.md.
    chain = []
    while cur_dir != abs_cwd and cur_dir.startswith(abs_cwd + os.sep):
        cand = os.path.join(cur_dir, "AGENTS.md")
        if os.path.isfile(cand) and cand not in fired_paths:
            chain.append(cand)
        parent = os.path.dirname(cur_dir)
        if parent == cur_dir:
            break
        cur_dir = parent

    chain.reverse()
    out = []
    for cand in chain:
        fired_paths.add(cand)
        try:
            with open(cand, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read().strip()
        except OSError:
            continue
        if text:
            rel_cand = os.path.relpath(cand, abs_cwd).replace(os.sep, "/")
            out.append("[%s]\n%s" % (rel_cand, text[:1600]))
    return out


def make_rule_injector(cwd, home_dir=None, bare=False, trusted=True, inline_rules=None, hermetic=False):
    """Return a stateful ``on_file_read(rel_path) -> str`` callback firing each rule/subtree once."""
    if bare:
        return lambda _rel_path: ""

    all_rules = load_workspace_rules(
        cwd,
        home_dir=home_dir,
        bare=False,
        trusted=trusted,
        inline_rules=inline_rules,
        hermetic=hermetic,
    )
    glob_rules = [r for r in all_rules if r["globs"]]
    fired_rules = set()
    fired_agents = set()

    def _on_read(rel_path):
        norm = normalize_rel_path(str(rel_path or "").replace(os.sep, "/"))
        matched_bodies = []

        for rule in glob_rules:
            if rule["name"] in fired_rules:
                continue
            if any(
                fnmatch.fnmatch(norm, pat) or fnmatch.fnmatch(os.path.basename(norm), pat)
                for pat in rule["globs"]
            ):
                fired_rules.add(rule["name"])
                matched_bodies.append("[Rule: %s]\n%s" % (rule["name"], rule["body"][:1600]))

        if trusted:
            matched_bodies.extend(_collect_subtree_agents_md(cwd, norm, fired_agents))

        return "\n\n".join(matched_bodies)

    return _on_read
