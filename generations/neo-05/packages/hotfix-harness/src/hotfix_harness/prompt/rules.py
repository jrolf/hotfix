"""Standing rules: ``rules/*.md`` from the person's Hotfix folder and a trusted project.

A rule applies always, or only to files matching its ``globs``. Always rules go
in the prompt; glob rules (and a subfolder's ``AGENTS.md``) are appended once
to the read that first touches a matching file. Ported from Hotfix.

When rules disagree the more specific one wins: a folder's over the project's,
the project's over the person's, and the person's direct request over all.
"""

import fnmatch
import os

from hotfix_harness.config import hotfix_home, project_hotfix_dir, project_legacy_tfc_dir
from hotfix_harness.extras.toolkit import estimate_tokens
from hotfix_harness.prompt.frontmatter import first_summary_line, parse_frontmatter


# Always rules past this size are listed by path instead of included.
ALWAYS_CAP_TOKENS = 1800
RULE_CHARS = 4000
PRECEDENCE = (
    "When rules disagree, a folder's rules beat the project's, the project's beat the person's "
    "general rules, and what the person asks for directly beats them all."
)


def _parse_rule_file(path, scope):
    """Parse one rule file into a plain dict, or ``None`` when it has no text."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        meta, body = parse_frontmatter(handle.read())
    body = body.strip()
    if not body:
        return None
    globs = meta.get("globs") or meta.get("paths") or []
    if isinstance(globs, str):
        globs = globs.split(",")
    globs = [str(g).strip() for g in globs if str(g).strip()]
    always = bool(meta.get("always") or meta.get("alwaysApply"))
    # A rule with no globs applies always unless it says otherwise.
    if not globs and meta.get("always") is not False and meta.get("alwaysApply") is not False:
        always = True
    return {
        "name": os.path.splitext(os.path.basename(path))[0],
        "path": path,
        "scope": scope,
        "always": always,
        "globs": globs,
        "description": str(meta.get("description") or "").strip() or first_summary_line(body),
        "body": body,
    }


def load_rules(cwd, home_dir=None, trusted=False):
    """Return the rules in effect, the person's first so later (project) ones win by name.

    Example::

        rules = load_rules(cwd, trusted=True)
    """
    roots = [("yours", os.path.join(home_dir or hotfix_home(), "rules"))]
    if cwd and trusted:
        roots.append(("project", os.path.join(project_legacy_tfc_dir(cwd), "rules")))
        roots.append(("project", os.path.join(project_hotfix_dir(cwd), "rules")))
    by_name = {}
    for scope, folder in roots:
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if fname.startswith(".") or not fname.endswith((".md", ".txt")):
                continue
            rule = _parse_rule_file(os.path.join(folder, fname), scope)
            if rule:
                by_name.pop(rule["name"], None)
                by_name[rule["name"]] = rule
    return list(by_name.values())


def always_rules_text(cwd, home_dir=None, trusted=False):
    """Return the prompt block for always rules, or ``""`` when there are none."""
    included = []
    listed = []
    used = 0
    for rule in load_rules(cwd, home_dir=home_dir, trusted=trusted):
        if not rule["always"]:
            continue
        block = "[Rule (%s): %s]\n%s" % (rule["scope"], rule["name"], rule["body"])
        tokens = estimate_tokens(block)
        if used + tokens <= ALWAYS_CAP_TOKENS:
            included.append(block)
            used += tokens
        else:
            listed.append("- %s: %s (read %s with file_read)" % (rule["name"], rule["description"], rule["path"]))
    if listed:
        included.append("More rules that also always apply:\n" + "\n".join(listed))
    if not included:
        return ""
    return "\n\n".join([PRECEDENCE] + included)


def _folder_instructions(cwd, label, fired):
    """Return unseen ``AGENTS.md`` files from the folders between ``cwd`` and the file."""
    root = os.path.realpath(cwd)
    folder = os.path.dirname(os.path.realpath(os.path.join(root, label)))
    chain = []
    while folder.startswith(root + os.sep):
        candidate = os.path.join(folder, "AGENTS.md")
        if os.path.isfile(candidate) and candidate not in fired:
            chain.append(candidate)
        folder = os.path.dirname(folder)
    out = []
    for path in reversed(chain):
        fired.add(path)
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read().strip()
        if text:
            name = os.path.relpath(path, root)
            if len(text) > RULE_CHARS:
                text = text[:RULE_CHARS] + "\n[truncated at %d of %d characters; read %s for the rest]" % (RULE_CHARS, len(text), name)
            out.append("[%s]\n%s" % (name, text))
    return out


def make_rule_injector(cwd, home_dir=None, is_trusted=None):
    """Return ``on_read(agent_id, label) -> text``, firing each rule once per agent.

    ``is_trusted()`` is asked on every read so granting trust takes effect at once.
    """
    seen = {}

    def _on_read(agent_id, label):
        trusted = bool(is_trusted()) if is_trusted is not None else False
        fired = seen.setdefault(agent_id, set())
        name = str(label).replace(os.sep, "/")
        out = []
        for rule in load_rules(cwd, home_dir=home_dir, trusted=trusted):
            if rule["always"] or rule["path"] in fired:
                continue
            if any(fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(os.path.basename(name), pat) for pat in rule["globs"]):
                fired.add(rule["path"])
                out.append("[Rule (%s): %s]\n%s" % (rule["scope"], rule["name"], rule["body"][:RULE_CHARS]))
        if not os.path.isabs(name) and not name.startswith("@"):
            out.extend(_folder_instructions(cwd, name, fired))
        return "\n\n".join(out)

    return _on_read
