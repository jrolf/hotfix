"""Credential slots for the TUI keys screen, ``/keys``, and the Strategist's guidance.

A *slot* is just a secret name (``BRAVE_API_KEY``). Values live in the mode-0600
``<HOTFIX_HOME>/secrets.json`` (see ``secrets.py``); this module only decides WHICH names to
show and reports their status. Raw values never leave ``secrets.py``: every dict returned
here carries a masked hint at most.

Slots come from three places, merged by name:

```text
slots = KNOWN_CREDENTIAL_SLOTS + $VAR placeholders in mcp.json files + names already in secrets.json
```
"""

import json
import os
import re

from hotfix_harness.config import project_hotfix_dir, project_legacy_tfc_dir, hotfix_home
from hotfix_harness.sovereignty.secrets import (
    delete_secret,
    get_secret,
    list_secret_names,
    resolve_secret_with_source,
    set_secret,
)

# The built-in slots, grouped for display. ``purpose`` is one plain sentence a person can act on.
KNOWN_CREDENTIAL_SLOTS = [
    {"name": "OPENROUTER_API_KEY", "label": "OpenRouter", "category": "Models", "purpose": "Remote models through OpenRouter."},
    {"name": "ANTHROPIC_API_KEY", "label": "Anthropic", "category": "Models", "purpose": "Claude models through the native Anthropic Messages API."},
    {"name": "GEMINI_API_KEY", "label": "Google Gemini", "category": "Models", "purpose": "Gemini models through the native Gemini API. GOOGLE_API_KEY also works."},
    {"name": "OPENAI_API_KEY", "label": "OpenAI", "category": "Models", "purpose": "OpenAI models through api.openai.com."},
    {"name": "CEREBRAS_API_KEY", "label": "Cerebras", "category": "Models", "purpose": "Cerebras models through api.cerebras.ai."},
    {"name": "GROQ_API_KEY", "label": "Groq", "category": "Models", "purpose": "Groq models through api.groq.com."},
    {"name": "DEEPSEEK_API_KEY", "label": "DeepSeek", "category": "Models", "purpose": "DeepSeek models through api.deepseek.com."},
    {"name": "AI_SERVER_API_KEY", "label": "AI-SERVER-01 (this Mac)", "category": "Models", "purpose": "Local MLX model server."},
    {"name": "AI_SERVER_MBP_API_KEY", "label": "AI-SERVER-MBP (Tailscale)", "category": "Models", "purpose": "MLX server on the other Mac."},
    # The recommended web pair, in the order a person should register them. Brave
    # returns real organic results and Jina returns pages as Markdown, which is
    # what a model can read without re-deriving structure from markup.
    {"name": "BRAVE_API_KEY", "label": "Brave Search", "category": "Web", "purpose": "Powers web_search. This is the first key to add for web research."},
    {"name": "JINA_API_KEY", "label": "Jina Reader", "category": "Web", "purpose": "Powers web_fetch as clean Markdown. Optional: fetching works keyless at a lower rate limit."},
    {"name": "EXA_API_KEY", "label": "Exa", "category": "Web", "purpose": "Alternative search provider, used only when Brave is not set."},
    {"name": "GOOGLE_SEARCH_API_KEY", "label": "Google Custom Search key", "category": "Web", "purpose": "Alternative search provider. Needs GOOGLE_SEARCH_CX too."},
    {"name": "GOOGLE_SEARCH_CX", "label": "Google Custom Search engine id", "category": "Web", "purpose": "Pairs with GOOGLE_SEARCH_API_KEY."},
]

_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z0-9_]+)\}|\$([A-Za-z0-9_]+)")
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def secrets_file_path(home_dir=None):
    """Return the path of the mode-0600 secrets file (``~/.hotfix/secrets.json`` by default)."""
    return os.path.join(home_dir or hotfix_home(), "secrets.json")


def mcp_config_paths(cwd=None, trusted=False, home_dir=None):
    """Return the ``mcp.json`` files the harness reads (the project one only when ``trusted``)."""
    paths = [os.path.join(home_dir or hotfix_home(), "mcp.json")]
    if trusted and cwd:
        paths.append(os.path.join(project_hotfix_dir(cwd), "mcp.json"))
        paths.append(os.path.join(project_legacy_tfc_dir(cwd), "mcp.json"))
    return paths


def discover_mcp_slots(cwd=None, trusted=False, home_dir=None):
    """Return ``{name: server_name}`` for every ``$VAR`` / ``${VAR}`` placeholder in the MCP configs.

    Only urls, headers, and env values are scanned (the places ``mcp_router`` expands).
    """
    found = {}
    for path in mcp_config_paths(cwd=cwd, trusted=trusted, home_dir=home_dir):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                doc = json.load(handle)
        except (OSError, ValueError):
            continue
        servers = doc.get("mcpServers") if isinstance(doc, dict) else None
        if not isinstance(servers, dict):
            continue
        for server_name, entry in servers.items():
            if not isinstance(entry, dict):
                continue
            values = [entry.get("url")]
            values.extend((entry.get("headers") or {}).values())
            values.extend((entry.get("env") or {}).values())
            for value in values:
                if not isinstance(value, str):
                    continue
                for match in _PLACEHOLDER_RE.finditer(value):
                    found.setdefault(match.group(1) or match.group(2), str(server_name))
    return found


def _masked_hint(value):
    """Show only the last four characters of a long secret (enough to recognize it), else ``set``."""
    if len(value) >= 12:
        return "..." + value[-4:]
    return "set"


def describe_credentials(cwd=None, trusted=False, home_dir=None, env=None, extra_slots=None):
    """Return redacted status rows for every credential slot, grouped-sortable by ``category``.

    Each row: ``name``, ``label``, ``category``, ``purpose``, ``configured`` (bool), ``source``
    (``secrets.json`` / ``environment`` / ``workspace .env`` / ``Keychain`` / ``AI-SERVER helper``
    / ``not set``), and ``masked_hint``. ``in_file`` says whether the value is in secrets.json
    (the only place the TUI can clear).

    ``extra_slots`` is a list of slot dicts a client adds (``name``, and optionally
    ``label``, ``category``, ``purpose``). A name that is already built in is left
    alone, so Brave and Jina keep their existing rows.

    Example::

        >>> rows = describe_credentials()                       # doctest: +SKIP
        >>> [r["name"] for r in rows if not r["configured"]]    # doctest: +SKIP
        ['BRAVE_API_KEY', 'EXA_API_KEY']
    """
    slots = [dict(slot) for slot in KNOWN_CREDENTIAL_SLOTS]
    known = {slot["name"] for slot in slots}
    for slot in extra_slots or []:
        if not isinstance(slot, dict):
            continue
        name = str(slot.get("name") or "").strip()
        if not name or name in known:
            continue
        slots.append({
            "name": name,
            "label": str(slot.get("label") or name),
            "category": str(slot.get("category") or "Integrations"),
            "purpose": str(slot.get("purpose") or ""),
        })
        known.add(name)
    for name, server in sorted(discover_mcp_slots(cwd=cwd, trusted=trusted, home_dir=home_dir).items()):
        if name not in known:
            slots.append({"name": name, "label": name, "category": "MCP servers", "purpose": "Used by MCP server %s." % server})
            known.add(name)
    for name in list_secret_names(home_dir=home_dir):
        if name not in known:
            slots.append({"name": name, "label": name, "category": "Custom", "purpose": "Saved in secrets.json."})
            known.add(name)

    stored = set(list_secret_names(home_dir=home_dir))
    rows = []
    for slot in slots:
        value, source = resolve_secret_with_source(slot["name"], env=env, home_dir=home_dir)
        if not value and slot["name"] == "AI_SERVER_API_KEY":
            # Imported lazily: llm_factory pulls in thoughtflow, which this module otherwise avoids.
            from hotfix_harness.llm_factory import _resolve_ai_server_key

            value = _resolve_ai_server_key()
            source = "AI-SERVER helper" if value else ""
        row = dict(slot)
        row["configured"] = bool(value)
        row["source"] = source if value else "not set"
        row["masked_hint"] = _masked_hint(value) if value else ""
        row["in_file"] = slot["name"] in stored
        rows.append(row)
    return rows


def save_credential(name, value, home_dir=None):
    """Validate ``name`` and store ``value`` in secrets.json (mode 0600); raises ``ValueError`` on bad input."""
    clean = str(name or "").strip()
    if not _NAME_RE.match(clean):
        raise ValueError("Credential names use letters, digits, and underscores (for example BRAVE_API_KEY).")
    if not str(value or "").strip():
        raise ValueError("Enter a value, or use Clear to remove the key.")
    set_secret(clean, str(value).strip(), home_dir=home_dir)
    return clean


def clear_credential(name, home_dir=None):
    """Remove ``name`` from secrets.json; True when it was there. Env and .env values are untouched."""
    return delete_secret(name, home_dir=home_dir)


def credentials_help_text(cwd=None, trusted=False, home_dir=None, extra_slots=None):
    """Plain-text status table plus every way to set a key (used by ``/keys`` outside the TUI)."""
    lines = ["API credentials (values are never shown):"]
    category = None
    for row in describe_credentials(cwd=cwd, trusted=trusted, home_dir=home_dir, extra_slots=extra_slots):
        if row["category"] != category:
            category = row["category"]
            lines.append("  %s" % category)
        state = "set via %s (%s)" % (row["source"], row["masked_hint"]) if row["configured"] else "not set"
        lines.append("    %-24s %s" % (row["name"], state))
    path = secrets_file_path(home_dir)
    lines.extend([
        "Set one: open Settings, Keys, or type /keys, or run: hotfix secrets set <NAME>",
        "Or edit %s (mode 0600) as JSON: {\"BRAVE_API_KEY\": \"...\"}" % path,
        "MCP servers read keys through $NAME placeholders in %s." % os.path.join(home_dir or hotfix_home(), "mcp.json"),
        web_stack_readiness_line(cwd=cwd, trusted=trusted, home_dir=home_dir),
    ])
    return "\n".join(lines)


def web_stack_readiness(cwd=None, trusted=False, home_dir=None, env=None):
    """Return ``{"search", "fetch", "line"}`` describing the web stack's readiness.

    ``search`` is the search provider name in use (``brave``, ``exa``,
    ``google``, or ``none``); ``fetch`` is ``jina`` when a key is registered and
    ``jina-keyless`` otherwise, because the reader works without one at a lower
    rate limit. The line is one sentence a person can act on, and it names the
    pair this harness recommends rather than listing alternatives.
    """
    from hotfix_harness.tools.web import pick_search_provider

    search = str(pick_search_provider(home_dir=home_dir, env=env).get("provider") or "none")
    fetch = "jina" if get_secret("JINA_API_KEY", env=env, home_dir=home_dir, check_keychain=False) else "jina-keyless"
    if search == "none":
        line = "Web: search needs BRAVE_API_KEY (add it in Settings, Keys, or /keys); fetch works keyless through Jina Reader."
    else:
        line = "Web: search via %s; fetch via %s." % (search, fetch)
    return {"search": search, "fetch": fetch, "line": line}


def web_stack_readiness_line(cwd=None, trusted=False, home_dir=None):
    """Return just the one-line web readiness sentence for the keys screen and setup output."""
    return web_stack_readiness(cwd=cwd, trusted=trusted, home_dir=home_dir)["line"]
