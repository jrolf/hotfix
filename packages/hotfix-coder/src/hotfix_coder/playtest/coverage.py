"""The coverage map for a playtest batch.

The inventory is built from the product's own registries: modes, key
bindings, palettes, languages, and generation ids, plus a short list of
surfaces that have no registry. An item counts as reached when a session
record shows it. A new mode or key binding therefore shows up as never
reached on the day it lands, without anyone editing this file.
"""

import json
import os


# Surfaces the registries do not name. Each one is reached by a fact the
# driver already records: a screen class, a slash line, or a settings key.
HAND_ITEMS = (
    ("surface", "first-run", "First-run setup"),
    ("surface", "fork", "Fork a turn into a new window"),
    ("surface", "undo", "Undo a message"),
    ("surface", "edit", "Edit a sent message"),
    ("surface", "review", "Review changes"),
    ("surface", "new-chat", "New Chat menu"),
    ("surface", "save-chat", "Save Chat menu"),
    ("surface", "rename", "Rename the session"),
    ("surface", "resume", "Resume a session"),
    ("surface", "steer", "Steer a running turn"),
    ("surface", "stop", "Stop a running turn"),
    ("surface", "next-steps", "Use a next-step row"),
)


def inventory():
    """Return the coverage items the current product exposes.

    Each item is ``{"id", "kind", "label"}``. The id is stable, so a later
    batch can say whether an earlier batch reached it.
    """
    items = []
    items.extend(_modes())
    items.extend(_bindings())
    items.extend(_palettes())
    items.extend(_languages())
    items.extend(_generations())
    for kind, ident, label in HAND_ITEMS:
        items.append({"id": "%s:%s" % (kind, ident), "kind": kind, "label": label})
    return items


def _modes():
    """Return one item per interaction mode."""
    from hotfix_harness.conversation.modes import mode_ids

    items = []
    for mode_id in mode_ids():
        items.append({"id": "mode:%s" % mode_id, "kind": "mode", "label": mode_id})
    return items


def _bindings():
    """Return one item per Neo V7 key binding."""
    from hotfix_coder.neo_v7.app import NeoV7App

    items = []
    for binding in NeoV7App.BINDINGS:
        key = str(getattr(binding, "key", "") or "")
        action = str(getattr(binding, "action", "") or "")
        if not key:
            continue
        items.append({
            "id": "key:%s" % key,
            "kind": "key",
            "label": "%s (%s)" % (key, action or "binding"),
        })
    return items


def _palettes():
    """Return one item per Neo V7 theme."""
    from hotfix_coder.neo_v7.tokens import PALETTES

    items = []
    for name in PALETTES:
        items.append({"id": "theme:%s" % name, "kind": "theme", "label": name})
    return items


def _languages():
    """Return one item per interface language."""
    from hotfix_coder.neo_v7.i18n import language_ids

    items = []
    for code in language_ids():
        items.append({"id": "language:%s" % code, "kind": "language", "label": code})
    return items


def _generations():
    """Return one item per registered harness generation."""
    from hotfix_coder.playtest.world import repo_root

    path = os.path.join(
        repo_root(), "packages", "hotfix-harness", "src", "hotfix_harness", "data", "generations.json",
    )
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    items = []
    for row in data.get("generations") or []:
        ident = str(row.get("id") or "")
        if ident:
            items.append({"id": "generation:%s" % ident, "kind": "generation", "label": ident})
    return items


def reached_ids(record):
    """Return the inventory ids this session record shows were reached."""
    found = set()
    for action in record.get("actions") or []:
        snap = action.get("engine") or {}
        mode = str(snap.get("mode") or "")
        if mode:
            found.add("mode:%s" % mode)
        key = str(action.get("key") or "")
        if action.get("action") == "press" and key:
            found.add("key:%s" % key)
        screen_class = str(action.get("screen_class") or "")
        if screen_class == "OnboardingScreen" or action.get("settle") == "onboarding":
            found.add("surface:first-run")
        viewport = str(action.get("viewport") or "")
        if "Optional Next Steps" in viewport:
            found.add("surface:next-steps")
        if "Review Changes" in viewport:
            found.add("surface:review")
        if "Open in a new window" in viewport:
            found.add("surface:new-chat")
        if "Save as Markdown" in viewport:
            found.add("surface:save-chat")
        if action.get("action") == "say" and str(action.get("text") or "").startswith("/"):
            command = str(action.get("text") or "").split()[0]
            found.add("slash:%s" % command)
        if "Enter interrupts and sends" in viewport and action.get("settle") == "tick":
            found.add("surface:steer")
    final = record.get("engine") or {}
    if final.get("mode"):
        found.add("mode:%s" % final.get("mode"))
    if final.get("harness"):
        found.add("generation:%s" % final.get("harness"))
    if record.get("generation_id"):
        found.add("generation:%s" % record.get("generation_id"))
    if str(record.get("surface") or "") == "onboarding":
        found.add("surface:first-run")
    blob = "\n".join([
        str(record.get("screen") or ""),
        str(record.get("opening_screen") or ""),
    ])
    if "Optional Next Steps" in blob:
        found.add("surface:next-steps")
    return found


def write_coverage(batch_dir, records, vault_dir):
    """Write ``coverage.md`` for this batch and append the cumulative ledger.

    ``records`` is a list of session record dicts. The ledger lives in the
    vault so the next draw can prefer items no batch has reached.
    """
    items = inventory()
    reached = set()
    for record in records:
        reached.update(reached_ids(record))
    lines = ["# Coverage", ""]
    missing = []
    for item in items:
        mark = "reached" if item["id"] in reached else "never reached"
        lines.append("- %s: %s (%s)" % (item["id"], item["label"], mark))
        if item["id"] not in reached:
            missing.append(item["id"])
    lines.append("")
    lines.append("%s of %s items were reached in this batch." % (len(items) - len(missing), len(items)))
    os.makedirs(batch_dir, exist_ok=True)
    path = os.path.join(batch_dir, "coverage.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines).rstrip() + "\n")
    ledger = os.path.join(vault_dir, "coverage.jsonl")
    with open(ledger, "a", encoding="utf-8") as handle:
        for item_id in sorted(reached):
            handle.write(json.dumps({"id": item_id, "batch": os.path.basename(batch_dir)}) + "\n")
    return path


def never_reached(vault_dir):
    """Return inventory ids that the cumulative ledger has never recorded."""
    seen = set()
    path = os.path.join(vault_dir, "coverage.jsonl")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("id"):
                    seen.add(row["id"])
    missing = []
    for item in inventory():
        if item["id"] not in seen:
            missing.append(item["id"])
    return missing
