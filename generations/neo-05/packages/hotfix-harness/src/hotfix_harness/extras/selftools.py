"""Knowing itself and changing a copy of itself: ``introspect_self``, ``lookup_trace``, ``manage_version``.

``manage_version`` copies the running harness and Coder into
``~/.hotfix/versions/hotfix-<name>``, checks the copy, and hands back the command
that opens it. The running version and the frozen folders are never edited.
"""

import json
import os
import sys

from hotfix_harness.config import hotfix_home
from hotfix_harness.conversation.store import default_sessions_dir, find_trace
from hotfix_harness.extras.interact import suspend
from hotfix_harness.extras.toolkit import entry, outcome
from hotfix_harness.neo.tools import TOOL_ORDER
from hotfix_harness.sovereignty.redact import redact_object
from hotfix_harness.tools.common import coder_package_root, harness_package_root


def _forge():
    """Return the version forge, imported late: it reads the package version at import."""
    from hotfix_harness.ext import version_forge

    return version_forge


SECTIONS = ("summary", "identity", "architecture", "tools", "config", "versions", "runtime", "extensions")
DELETE_KIND = "version_delete"


def coder_root(session):
    """Return the running Coder's source folder, as the host named it, or ``""``."""
    named = str(session.config.get("coder_root") or os.environ.get("HOTFIX_CODER_ROOT") or "")
    if named and os.path.isdir(named):
        return named
    return coder_package_root() or ""


def report(session, home_dir, section="summary"):
    """Return the secret-scrubbed facts about the running Hotfix for ``section``.

    Example::

        report(session, home_dir, "versions")["versions"]
    """
    from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__

    home = home_dir or hotfix_home()
    out = {
        "identity": {
            "harness": HARNESS_GENERATION,
            "harness_id": HARNESS_ID,
            "version": __version__,
            "mode": session.mode,
            "profile": session.profile,
            "workspace_cwd": session.cwd,
            "model": session.config.get("default_model"),
            "provider": session.config.get("default_provider"),
            "self_source_root": harness_package_root(),
            "coder_source_root": coder_root(session),
            "hotfix_home": home,
        }
    }
    if section in ("summary", "tools"):
        names = list(TOOL_ORDER)
        tools = session.extras.get("tools")
        if tools is not None:
            agent = {"depth": 0}
            names.extend(item["schema"]["function"]["name"] for item in tools(agent, session.mode))
        out["tools"] = names
    if section in ("summary", "extensions"):
        out["extensions"] = session.list_capabilities()
        out["problems"] = dict(session.problems)
    if section == "architecture":
        out["loop"] = "One agent loop. delegate starts clones of it; each clone may delegate once more."
        out["modules"] = sorted(
            name for name in os.listdir(harness_package_root()) if not name.startswith(("_", "."))
        )
        out["read_hint"] = "Read the source folders above with file_read or file_search."
    if section == "config":
        out["config"] = {
            key: value
            for key, value in sorted(session.config.items())
            if "secret" not in key.lower() and "key" not in key.lower()
            and isinstance(value, (str, int, float, bool, list, dict, type(None)))
        }
    if section == "versions":
        out["versions"] = _forge().list_forged_versions(home_dir=home)
        out["versions_folder"] = _forge().versions_root(home_dir=home)
    if section == "runtime":
        out["python"] = {"executable": sys.executable, "version": sys.version.split()[0]}
    if section == "identity":
        out["read"] = "@identity/SOUL.md, ORIGIN.md, NATURE.md, COLLABORATION.md (with file_read)"
        out["override_folder"] = os.path.join(home, "prompt", "identity")
    return redact_object(out)


def launch_command(name):
    """Return the command that opens the custom version ``name``."""
    return "hotfix launch --harness %s --coder %s" % (name, name)


def _passed(session, name, home):
    """Run the self-check on version ``name`` and report it, offering to launch on success."""
    result = _forge().test_harness_version(name, home_dir=home, run_unit_tests=False)
    if not result.get("ok"):
        why = result.get("error") or json.dumps(result, default=str)[:2000]
        return outcome("Version %s failed its check: %s" % (name, why), True, "version_check_failed")
    command = launch_command(name)
    session.emit_event({"type": "hotfix_launch_offer", "command": command})
    return "Version %s passed its check. Open it with: %s" % (name, command)


def _manage(session, home_dir, ctx, args):
    """Fork, test, list, or delete a custom version."""
    home = home_dir or hotfix_home()
    action = str(args.get("action") or "list").strip().lower()
    name = str(args.get("name") or "").strip()
    if action == "list":
        rows = ["%s verified=%s %s" % (r.get("id"), bool(r.get("verified")), r.get("path")) for r in _forge().list_forged_versions(home_dir=home)]
        return "\n".join(rows) or "No custom versions yet."
    if not name:
        return outcome("Give the version a name.", True, "bad_args")
    if action == "fork":
        root = coder_root(session)
        made = _forge().fork_harness_version(name, summary=str(args.get("summary") or ""), home_dir=home, coder_root=root or None)
        if not made.get("ok"):
            return outcome(str(made.get("error")), True, "fork_failed")
        path = made["manifest"]["pythonpath"]
        return (
            "Copied into %s (harness%s). Edit files there, then run manage_version with action test."
            % (path, " and Coder" if root else " only; the Coder source was not found")
        )
    if action == "test":
        return _passed(session, name, home)
    if action == "delete":
        question = "Delete the custom version %s? Its changes are lost." % name
        return suspend(session, question, ["Delete it", "Keep it"], {"kind": DELETE_KIND, "version": name}, ctx=ctx)
    return outcome("Unknown action %r." % action, True, "bad_args")


def register(session, home_dir):
    """Attach the self-inspection tools to ``session``."""
    string = {"type": "string"}

    def _resume_delete(pending, text):
        if str(text).strip().lower() not in ("delete it", "yes"):
            return text
        result = _forge().delete_forged_version(pending["version"], home_dir=home_dir or hotfix_home())
        done = "was deleted" if result.get("ok") else "could not be deleted: %s" % result.get("error")
        return "The person approved. Version %s %s." % (pending["version"], done)

    def _trace(args):
        engine = getattr(session, "_bound_engine", None)
        folder = getattr(engine, "sessions_dir", None) or session.config.get("sessions_dir") or default_sessions_dir()
        found = find_trace(folder, str(args.get("trace_id") or ""), current_session_id=session.session_id, cwd=session.cwd)
        return json.dumps(found, indent=2, default=str)

    introspect = entry(
        "introspect_self",
        "Facts about your own running version: identity, source folders, tools, skills, rules, agents, MCP "
        "servers, config, and custom versions. Use it instead of guessing about yourself.",
        {"type": "object", "properties": {"section": {"type": "string", "enum": list(SECTIONS)}}},
        lambda ctx, args: json.dumps(report(session, home_dir, str(args.get("section") or "summary")), indent=2, default=str),
    )
    lookup = entry(
        "lookup_trace",
        "Find a trace ID from a turn footer in the session logs and return what happened in that turn.",
        {"type": "object", "properties": {"trace_id": string}, "required": ["trace_id"]},
        lambda ctx, args: _trace(args),
    )
    manage = entry(
        "manage_version",
        "Make and check a custom copy of yourself (harness and Coder) without touching the running one. "
        "Actions: fork, test, list, delete.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["fork", "test", "list", "delete"]},
                "name": string,
                "summary": string,
            },
            "required": ["action"],
        },
        lambda ctx, args: _manage(session, home_dir, ctx, args),
        mutating=True,
    )
    session.resume_handlers[DELETE_KIND] = _resume_delete
    session.extra_providers.append(lambda agent, mode: [introspect, lookup] + ([manage] if agent["depth"] == 0 else []))
