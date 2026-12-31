"""``import_setup``: bring rules, skills, commands, agents, and MCP servers from Cursor, Claude, and ``.agents``.

``scan`` shows what was found and whether a Hotfix file already exists.
``apply`` asks first. Source files are only read, existing Hotfix files are
kept unless ``replace`` is set, and keys in MCP settings become references.
"""

import json

from hotfix_harness.extras.importer import apply_import, summarize_external
from hotfix_harness.extras.interact import suspend
from hotfix_harness.extras.toolkit import entry, finalize, outcome


APPROVE = "Import"
CANCEL = "Cancel"
CARD_ITEMS = 40


def _found(session, home_dir, scope):
    """Return the grouped summary of what other tools keep."""
    return summarize_external(cwd=session.cwd, scope=scope, home_dir=getattr(session, "_external_user_home", None), tfc_home_dir=home_dir)


def run(session, home_dir, ctx, args):
    """Scan, or ask to apply an import."""
    action = str(args.get("action") or "scan").lower()
    scope = str(args.get("scope") or "user").lower()
    if scope not in ("user", "project"):
        return outcome("scope must be user or project.", True, "bad_args")
    summary = _found(session, home_dir, scope)
    if action == "scan":
        return outcome(finalize(json.dumps(summary, indent=2), ctx))
    names = [str(n) for n in args.get("names") or [] if str(n) != "all"]
    kinds = [str(k) for k in args.get("kinds") or []]
    replace = bool(args.get("replace"))
    lines = []
    for group in summary["groups"]:
        for item in group["items"]:
            if (names and item["name"] not in names) or (kinds and group["kind"] not in kinds):
                continue
            if item["status"] == "available":
                lines.append("- new: %s %s %s" % (group["ecosystem"], group["kind"], item["name"]))
            elif replace:
                lines.append("- REPLACE: %s %s %s" % (group["ecosystem"], group["kind"], item["name"]))
    if not lines:
        return outcome("Nothing to import: everything matching is already in Hotfix.")
    more = ["- and %d more" % (len(lines) - CARD_ITEMS)] if len(lines) > CARD_ITEMS else []
    target = "~/.hotfix" if scope == "user" else "this project's .hotfix"
    question = "Copy %d item(s) into %s?\n\n%s" % (len(lines), target, "\n".join(lines[:CARD_ITEMS] + more))
    extra = {"kind": "import_approval", "scope": scope, "names": names, "kinds": kinds, "replace": replace}
    return suspend(session, question, [APPROVE, CANCEL], extra, ctx=ctx)


def resume(session, home_dir, pending, text):
    """Apply an approved import and report what was copied and what was not, with reasons."""
    if str(text).strip().lower() != APPROVE.lower():
        return "%s [Nothing was imported]" % text
    result = apply_import(
        cwd=session.cwd,
        scope=pending.get("scope") or "user",
        force=bool(pending.get("replace")),
        home_dir=getattr(session, "_external_user_home", None),
        tfc_home_dir=home_dir,
        kinds=pending.get("kinds") or None,
        names=pending.get("names") or None,
    )
    report = {
        "imported": [item["dest_path"] for item in result["imported"]],
        "skipped": result["skipped"],
        "warnings": result["warnings"],
    }
    return "%s [Import finished: %s]" % (text, json.dumps(report))


def register(session, home_dir):
    """Attach ``import_setup`` and its approval handler to ``session``."""
    schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["scan", "apply"]},
            "scope": {"type": "string", "enum": ["user", "project"]},
            "names": {"type": "array", "items": {"type": "string"}},
            "kinds": {"type": "array", "items": {"type": "string", "enum": ["skill", "rule", "agent", "command", "mcp"]}},
            "replace": {"type": "boolean"},
        },
        "required": ["action"],
    }
    tool = entry(
        "import_setup",
        "Find the skills, rules, commands, agents, and MCP servers the person has in Cursor, Claude Code, "
        "or .agents folders (scan), and copy them into Hotfix with their approval (apply). Never search "
        "the disk for them by hand.",
        schema,
        lambda ctx, args: run(session, home_dir, ctx, args),
        mutating=True,
    )
    session.extra_providers.append(lambda agent, mode: [tool] if agent["depth"] == 0 else [])
    session.resume_handlers["import_approval"] = lambda pending, text: resume(session, home_dir, pending, text)
