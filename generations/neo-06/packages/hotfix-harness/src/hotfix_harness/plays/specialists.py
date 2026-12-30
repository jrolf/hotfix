"""Load the built-in specialist Markdown files and filter them by roster."""

import os

from hotfix_harness.prompt.frontmatter import first_summary_line, parse_frontmatter


HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.join(HERE, "specialists")


def load_specialists():
    """Return ``{name: definition}`` for every built-in specialist."""
    found = {}
    if not os.path.isdir(FOLDER):
        return found
    for fname in sorted(os.listdir(FOLDER)):
        if not fname.endswith(".md") or fname == "README.md":
            continue
        path = os.path.join(FOLDER, fname)
        with open(path, "r", encoding="utf-8") as handle:
            meta, body = parse_frontmatter(handle.read())
        name = str(meta.get("name") or fname[:-3]).strip().lower()
        tools = meta.get("tools")
        found[name] = {
            "description": str(meta.get("description") or "").strip() or first_summary_line(body),
            "prompt": body.strip(),
            "tools": tools or None,
            "path": path,
        }
    return found


def roster_agents(roster):
    """Return the specialist definitions named in ``roster``."""
    wanted = [str(name).strip().lower() for name in (roster or [])]
    loaded = load_specialists()
    return {name: loaded[name] for name in wanted if name in loaded}
