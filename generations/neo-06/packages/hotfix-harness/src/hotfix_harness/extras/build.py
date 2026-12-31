"""Assemble one session's ``extras`` dict from the feature modules.

The kernel sees only the dict. Each feature module contributes tools, prompt
text, slash expansion, or a handler for the answer to its own question card.
An eval session gets one thing only: the skills shipped inside the harness.
"""

import os

from hotfix_harness.extras import (
    agents,
    capabilities,
    conversation,
    custom_tools,
    home,
    identity,
    import_tool,
    keys,
    mcp_tools,
    restore,
    selftools,
    steer,
    web_tools,
    worktrees,
)
from hotfix_harness.extras.toolkit import entry
from hotfix_harness.neo.tools import TOOL_ORDER
from hotfix_harness.prompt import rules
from hotfix_harness.speech import SpeechGate


def _before_turn(session, home_dir, message):
    """Clear per-turn limits and return the records to place before the message."""
    for reset in session.turn_resets:
        reset()
    return identity.records(message, home_dir) + identity.turn_notice(session)


def build_extras(session, cwd, config, home_dir, skills=None):
    """Return the ``extras`` dict for ``session``.

    ``skills`` is the loader's ``{"catalog", "expand", "find", "errors"}`` or
    ``None``. Feature modules register, on the session:

    - ``session.extra_providers``: ``fn(agent, mode)`` returning seam entries.
    - ``session.prefix_parts``: ``fn(mode)`` returning prompt text.
    - ``session.resume_handlers``: ``{card kind: fn(pending, text) -> text}``.

    Example::

        session.extras = build_extras(session, cwd, config, home_dir)
    """
    session.extra_providers = []
    session.prefix_parts = []
    session.resume_handlers = {}
    session.turn_resets = []
    session.problems = {}
    session.report_problem = lambda what, why: _report_problem(session, what, why)
    if config.get("bare"):
        return {}
    interactive = str(config.get("profile") or "eval").lower() == "interactive"
    if not interactive:
        return _skill_extras(skills) if skills is not None else {}

    masker = keys.register(session)
    web_tools.register(session, home_dir)
    close_mcp = mcp_tools.register(session, cwd, home_dir)
    capabilities.register(session, home_dir)
    import_tool.register(session, home_dir)
    conversation.register(session, home_dir)
    checkpoints = restore.register(session, home_dir)
    selftools.register(session, home_dir)

    def _agents():
        found = agents.load_agents(cwd, home_dir=home_dir, trusted=session.trusted)
        from hotfix_harness.plays.specialists import roster_agents
        roster = []
        policy = getattr(session, "policy", None) or {}
        if isinstance(policy, dict):
            roster = policy.get("specialists") or []
        found.update(roster_agents(roster))
        return found

    session.prefix_parts.append(lambda mode: identity.prefix(session, home_dir, mode))
    session.prefix_parts.append(lambda mode: home.prefix(cwd))
    session.prefix_parts.append(lambda mode: rules.always_rules_text(cwd, home_dir=home_dir, trusted=session.trusted))
    session.prefix_parts.append(lambda mode: agents.catalog(_agents()))
    if skills is not None:
        session.prefix_parts.append(lambda mode: skills["catalog"]())
    session.prefix_parts.append(lambda mode: _problem_text(session))
    session.list_capabilities = lambda: _list_capabilities(session, cwd, home_dir, skills, _agents())

    def _tools(agent, mode):
        entries = []
        for provider in session.extra_providers:
            entries.extend(provider(agent, mode) or [])
        if skills is not None:
            entries.extend(_search_entries(skills))
        taken = set(TOOL_ORDER)
        taken.update(item["schema"]["function"]["name"] for item in entries)
        entries.extend(custom_tools.entries(session, cwd, home_dir, taken))
        return entries

    def _prefix(mode):
        parts = [str(part(mode) or "").strip() for part in session.prefix_parts]
        return "\n\n".join(part for part in parts if part)

    def _expand(message):
        expanded = agents.expand(message, _agents())
        if expanded != message or skills is None:
            return expanded
        return skills["expand"](message)

    def _knows_command(name):
        if name in _agents():
            return True
        return skills is not None and any(skill["name"] == name for skill in skills["find"]())

    def _resume(text):
        suspension = session.memory.get_suspension() or {}
        pending = suspension.get("pending") or {}
        handler = session.resume_handlers.get(str(pending.get("kind") or ""))
        if handler is None:
            return text
        return handler(pending, text)

    def _before_tool(name, args):
        refusal = keys.before_tool(name, args)
        if not refusal:
            checkpoints.remember(name, args)
        return refusal

    extras = {
        "tools": _tools,
        "prefix": _prefix,
        "expand": _expand,
        "knows_command": _knows_command,
        "resume": _resume,
        "redact": masker,
        "before_tool": _before_tool,
        "checkpoint": checkpoints.before_change,
        "turn_end": checkpoints.close_turn,
        "close": close_mcp,
        "write_guard": lambda label: home.write_guard(cwd, session.config, label),
        "agents": _agents,
        "before_turn": lambda message: _before_turn(session, home_dir, message),
        "voice": SpeechGate,
        "steer": lambda message: steer.start(session, message, voice=SpeechGate),
        "after_read": rules.make_rule_injector(cwd, home_dir=home_dir, is_trusted=lambda: session.trusted),
    }
    skill_alias = _skill_alias(skills) if skills is not None else None

    def _read_alias(path):
        found = identity.read_alias(path, home_dir)
        if found or skill_alias is None:
            return found
        return skill_alias(path)

    extras["read_alias"] = _read_alias
    if config.get("neo_isolate_clones", True):
        extras["isolation"] = worktrees.Isolation(session, home_dir, checkpoints).box
    return extras


def _skill_extras(skills):
    """Return the eval extras: the harness's own skills, listed, readable, and runnable by name."""
    return {
        "prefix": lambda mode: skills["catalog"](),
        "expand": skills["expand"],
        "knows_command": lambda name: any(skill["name"] == name for skill in skills["find"]()),
        "read_alias": _skill_alias(skills),
    }


def _skill_alias(skills):
    """Return ``fn(path)`` resolving ``@skill/<folder>`` to the harness skill file."""

    def _resolve(path):
        if not path.startswith("@skill/"):
            return ""
        for skill in skills["find"]():
            if skill["path"] == path:
                return skills["file"](path)
        return ""

    return _resolve


def _search_entries(skills):
    """Return ``skill_search`` when more skills exist than the prompt lists."""
    found = [skill for skill in skills["find"]() if skill.get("model_invocable", True)]
    if len(found) <= skills["limit"]:
        return []

    def _search(ctx, args):
        words = str(args.get("query") or "").lower().split()
        lines = []
        for skill in skills["find"]():
            text = ("%s %s" % (skill["name"], skill["trigger"])).lower()
            if all(word in text for word in words):
                lines.append("- %s [%s]: %s (%s)" % (skill["name"], skill["source"], skill["trigger"], skill["path"]))
        return "\n".join(lines[:40]) or "No skill matches."

    parameters = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
    return [entry("skill_search", "Search all available skills by words in their name or purpose.", parameters, _search, parallel=True)]


def _report_problem(session, what, why):
    """Record a skill or tool that could not load, and tell the person once."""
    if session.problems.get(what) == why:
        return
    session.problems[what] = why
    session.emit_event({"type": "hotfix_notice", "text": "Could not load %s: %s" % (what, why)})


def _problem_text(session):
    """Return the prompt block naming what failed to load."""
    if not session.problems:
        return ""
    lines = ["These could not be loaded (tell the person if it matters):"]
    for what, why in sorted(session.problems.items()):
        lines.append("- %s: %s" % (what, why))
    return "\n".join(lines)


def _list_capabilities(session, cwd, home_dir, skills, found_agents):
    """Return the active skills, rules, custom tools, and agents, each with where it came from."""
    context = {"cwd": cwd, "config": session.config, "home_dir": home_dir}
    tools, problems = custom_tools.discover(context, cwd=cwd, home_dir=home_dir, trusted=session.trusted)
    listed = []
    errors = []
    if skills is not None:
        for skill in skills["find"](errors=errors):
            listed.append({"name": skill["name"], "source": skill["source"], "path": skill["path"]})
    manager = getattr(session, "mcp_manager", None)
    active_rules = rules.load_rules(cwd, home_dir=home_dir, trusted=session.trusted)
    return {
        "skills": listed,
        "rules": [{"name": r["name"], "source": r["scope"], "path": r["path"], "always": r["always"]} for r in active_rules],
        "custom_tools": sorted(tools),
        "mcp_servers": manager.status_rows() if manager is not None else [],
        "agents": [{"name": name, "path": os.path.abspath(found_agents[name]["path"])} for name in sorted(found_agents)],
        "load_errors": errors + ["%s: %s" % item for item in sorted(problems.items())],
    }
