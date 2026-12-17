"""Layered role disposition and Zone 2 project instruction loader for TFC V2."""

import os

from hotfix_harness.config import project_hotfix_dir, project_legacy_tfc_dir, hotfix_home


PROMPT_DIR = os.path.dirname(os.path.abspath(__file__))
SHIPPED_ROLES_DIR = os.path.join(PROMPT_DIR, "roles")


def load_role_disposition(role, cwd=None, home_dir=None, zone1_frozen=True):
    """Load the system disposition for ``role`` with layered override support.

    When ``zone1_frozen`` is True (default for cross-project Radix KV caching), checks
    ``<HOTFIX_HOME>/prompt/roles/<role>.md`` then shipped ``tfc/prompt/roles/<role>.md``. Project
    overrides under ``<cwd>/.tfc/prompt/roles/<role>.md`` are appended to Zone 2 via
    ``load_project_role_addendum`` so Zone 1 bytes remain 100% project-independent!
    A 0-byte override file cleanly disables the layer it overrides.
    """
    filename = "%s.md" % str(role)
    global_override = os.path.join(home_dir or hotfix_home(), "prompt", "roles", filename)
    shipped = os.path.join(SHIPPED_ROLES_DIR, filename)

    if not zone1_frozen and cwd:
        proj_override = os.path.join(project_hotfix_dir(cwd), "prompt", "roles", filename)
        if not os.path.exists(proj_override):
            proj_override = os.path.join(project_legacy_tfc_dir(cwd), "prompt", "roles", filename)
        if os.path.exists(proj_override):
            with open(proj_override, "r", encoding="utf-8") as handle:
                return handle.read().strip()

    if os.path.exists(global_override):
        with open(global_override, "r", encoding="utf-8") as handle:
            return handle.read().strip()

    if os.path.exists(shipped):
        with open(shipped, "r", encoding="utf-8") as handle:
            return handle.read().strip()

    return "You are the %s specialist." % role


def load_project_role_addendum(role, cwd=None):
    """Return optional project-local ``<cwd>/.tfc/prompt/roles/<role>.md`` text for Zone 2."""
    if not cwd:
        return ""
    for base in (project_hotfix_dir(cwd), project_legacy_tfc_dir(cwd)):
        proj_override = os.path.join(base, "prompt", "roles", "%s.md" % str(role))
        if not os.path.exists(proj_override):
            continue
        try:
            with open(proj_override, "r", encoding="utf-8") as handle:
                return handle.read().strip()
        except OSError:
            continue
    return ""


def load_project_instructions(cwd=None, max_chars=8000):
    """Load ``AGENTS.md`` / ``CLAUDE.md`` from ``cwd`` for Zone 2 context pinning."""
    if not cwd:
        return ""
    parts = []
    for fname in ("AGENTS.md", "CLAUDE.md"):
        candidate = os.path.join(cwd, fname)
        if os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8", errors="replace") as handle:
                    text = handle.read(max_chars).strip()
                if text:
                    parts.append("<project_instructions file=\"%s\">\n%s\n</project_instructions>" % (fname, text))
            except OSError:
                continue
    return "\n\n".join(parts)
