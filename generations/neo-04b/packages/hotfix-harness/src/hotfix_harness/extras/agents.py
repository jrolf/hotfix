"""Custom agents: one Markdown file per agent in ``agents/``.

Frontmatter names the agent (``name``, ``description``, ``tools``) and the body
is its instructions. An agent with no ``tools`` line has every tool a normal
clone has; one with a list is held to it.
"""

import os
import re

from hotfix_harness.config import hotfix_home, project_hotfix_dir
from hotfix_harness.prompt.frontmatter import first_summary_line, parse_frontmatter


def load_agents(cwd=None, home_dir=None, trusted=False):
    """Return ``{name: {"description", "prompt", "tools", "path"}}``; a project's agent wins by name.

    Example::

        agents = load_agents(cwd, trusted=True)
    """
    folders = [os.path.join(home_dir or hotfix_home(), "agents")]
    if cwd and trusted:
        folders.append(os.path.join(project_hotfix_dir(cwd), "agents"))
    agents = {}
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if fname.startswith(".") or not fname.endswith(".md"):
                continue
            path = os.path.join(folder, fname)
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                meta, body = parse_frontmatter(handle.read())
            body = body.strip()
            if not body:
                continue
            tools = meta.get("tools")
            if isinstance(tools, str):
                tools = [item for item in re.split(r"[,\s\[\]]+", tools) if item]
            name = str(meta.get("name") or fname[:-3]).strip().lower()
            agents[name] = {
                "description": str(meta.get("description") or "").strip() or first_summary_line(body),
                "prompt": body,
                "tools": tools or None,
                "path": path,
            }
    return agents


def catalog(agents):
    """Return the prompt block listing the custom agents, or ``""``."""
    if not agents:
        return ""
    lines = ["Custom agents the person defined (run one with delegate and its agent argument):"]
    for name in sorted(agents):
        lines.append("- %s: %s" % (name, agents[name]["description"]))
    return "\n".join(lines)


def expand(message, agents):
    """Turn ``/agent-name task`` into an instruction to delegate; other text is unchanged."""
    first, _, rest = str(message).strip().partition(" ")
    name = first[1:].lower()
    if not first.startswith("/") or name not in agents:
        return message
    return "[Agent /%s]\nUse delegate with agent=%s for this task, then report its answer: %s" % (name, name, rest.strip())
