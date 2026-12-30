"""``manage_skill``: add, list, or remove a skill, rule, tool, or agent, with the person's approval.

Nothing is written until the person approves the question card, which shows
where it goes and what it contains. A one-shot run has nobody to ask, so it
installs nothing.
"""

import json
import os
import re

from hotfix_harness.config import hotfix_home, project_hotfix_dir
from hotfix_harness.extras.custom_tools import source_errors
from hotfix_harness.extras.interact import suspend
from hotfix_harness.extras.toolkit import entry, outcome
from hotfix_harness.prompt.frontmatter import parse_frontmatter


KINDS = {
    "skill": ("skills", "%s", "SKILL.md"),
    "rule": ("rules", "%s.md"),
    "tool": ("tools", "%s.py"),
    "agent": ("agents", "%s.md"),
}
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
APPROVE = "Approve"
CANCEL = "Cancel"
PREVIEW_CHARS = 4000


def target_path(session, kind, name, scope, home_dir):
    """Return where ``(kind, name, scope)`` lives."""
    base = project_hotfix_dir(session.cwd) if scope == "project" else (home_dir or hotfix_home())
    parts = KINDS[kind]
    return os.path.join(base, parts[0], parts[1] % name, *parts[2:])


def payload_errors(kind, name, content, config=None):
    """Return why a proposal cannot be installed, or ``[]``."""
    if kind not in KINDS:
        return ["kind must be one of %s." % ", ".join(sorted(KINDS))]
    if not _SLUG_RE.match(name):
        return ["name must be lowercase letters, digits, '-' or '_'."]
    if not str(content or "").strip():
        return ["content is empty."]
    if kind == "tool":
        return source_errors(content, config)
    if not parse_frontmatter(content)[1].strip():
        return ["The file has no instructions after its frontmatter."]
    return []


def manage(session, home_dir, ctx, args):
    """Run one ``manage_skill`` action and return its outcome."""
    action = str(args.get("action") or "list").strip().lower()
    kind = str(args.get("kind") or "skill").strip().lower()
    name = str(args.get("name") or "").strip().lower()
    scope = "project" if str(args.get("scope") or "").lower() == "project" else "user"
    if action == "list":
        return outcome(json.dumps(session.list_capabilities(), indent=2, sort_keys=True))
    if action not in ("propose", "install", "remove"):
        return outcome("action must be list, propose, install, or remove.", True, "bad_args")
    if scope == "project" and not session.trusted:
        return outcome("This workspace is not trusted; use scope='user' or ask the person to trust it.", True, "untrusted")
    content = str(args.get("content") or "")
    if action == "remove":
        if kind not in KINDS or not _SLUG_RE.match(name):
            return outcome("Give the kind and name to remove.", True, "bad_args")
        path = target_path(session, kind, name, scope, home_dir)
        if not os.path.isfile(path):
            return outcome("No such file: %s" % path, True, "not_found")
        question = "Delete the %s '%s' (%s)?" % (kind, name, path)
    else:
        errors = payload_errors(kind, name, content, session.config)
        if errors:
            return outcome("Not installed. " + " ".join(errors), True, "invalid")
        path = target_path(session, kind, name, scope, home_dir)
        preview = content.strip()
        if len(preview) > PREVIEW_CHARS:
            preview = preview[:PREVIEW_CHARS] + "\n[preview truncated at %d of %d characters]" % (PREVIEW_CHARS, len(preview))
        verb = "Replace" if os.path.exists(path) else "Install"
        question = "%s %s '%s' (%s)?\n\n%s" % (verb, kind, name, path, preview)
    extra = {"kind": "capability_approval", "action": action, "path": path, "content": content}
    return suspend(session, question, [APPROVE, CANCEL], extra, ctx=ctx)


def resume(pending, text):
    """Apply an approved proposal; anything but approval leaves the disk untouched."""
    path = str(pending.get("path") or "")
    if str(text).strip().lower() != APPROVE.lower() or not path:
        return "%s [Nothing was changed at %s]" % (text, path)
    if pending.get("action") == "remove":
        os.remove(path)
        return "%s [Removed %s]" % (text, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(pending.get("content") or ""))
    return "%s [Installed %s. It is available from your next step; try it once.]" % (text, path)


def register(session, home_dir):
    """Attach ``manage_skill`` and its approval handler to ``session``."""
    string = {"type": "string"}
    schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "propose", "install", "remove"]},
            "kind": {"type": "string", "enum": sorted(KINDS)},
            "name": string,
            "content": {"type": "string", "description": "Markdown with frontmatter, or Python source for a tool."},
            "scope": {"type": "string", "enum": ["user", "project"]},
        },
        "required": ["action"],
    }
    tool = entry(
        "manage_skill",
        "List, install, or remove the person's skills, rules, tools, and agents. Installing shows the "
        "content and asks the person first. A tool file defines TOOL_SPEC and run(args, context).",
        schema,
        lambda ctx, args: manage(session, home_dir, ctx, args),
        mutating=True,
    )
    session.extra_providers.append(lambda agent, mode: [tool] if agent["depth"] == 0 else [])
    session.resume_handlers["capability_approval"] = resume
