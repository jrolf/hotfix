"""Capabilities registry: one list of services the coder can connect.

``services.json`` is the source. The skill, the Keys screen, key detection, and
the request tool all read this list. Adding a service is one entry and one guide.
"""

import json
import os


HERE = os.path.dirname(os.path.abspath(__file__))
SERVICES_PATH = os.path.join(HERE, "services.json")
SKILLS_ROOT = os.path.dirname(HERE)


def load_services():
    """Return the 22 service entries from ``services.json``.

    Example::

        entries = load_services()
        assert entries[0]["id"] == "github"
    """
    with open(SERVICES_PATH, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        return []
    return data


# The installed Coder's source folder; ``manage_version`` copies it.
CODER_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def client_skill_dirs():
    """Return the skill roots the coder adds to an interactive session."""
    return [SKILLS_ROOT]


def client_identity_dirs():
    """Return the identity layers the coder adds to an interactive session."""
    return [os.path.join(CODER_ROOT, "identity")]


def client_credential_slots():
    """Return credential slot dicts for every secret named in the registry.

    Built-in names such as ``BRAVE_API_KEY`` stay in the harness list. Extra
    names land in the Integrations group unless the entry says otherwise.
    """
    slots = []
    seen = set()
    for entry in load_services():
        category = "Web" if entry.get("id") in ("brave", "jina") else "Integrations"
        for secret in entry.get("secrets") or []:
            name = str(secret or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            slots.append({
                "name": name,
                "label": str(entry.get("name") or name),
                "category": category,
                "purpose": str(entry.get("purpose") or ""),
            })
    return slots


def client_session_settings():
    """Return the session config keys the coder passes when it builds a session."""
    return {
        "skill_dirs": client_skill_dirs(),
        "identity_dirs": client_identity_dirs(),
        "coder_root": CODER_ROOT,
        "credential_slots": client_credential_slots(),
        "services": load_services(),
        "secret_patterns": [
            {"service": e["id"], "name": e["name"], "pattern": e["key_pattern"]}
            for e in load_services()
            if e.get("key_pattern")
        ],
    }
