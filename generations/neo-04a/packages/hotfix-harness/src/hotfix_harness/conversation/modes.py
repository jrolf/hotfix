"""Canonical interaction mode catalog and Zone 4 prompt-card rendering.

This module is the single source of truth for Hotfix's seven interaction modes:
``coder`` (default), ``thinker``, ``planner``, ``inventor``, ``explorer``, ``executor``,
and ``breaker``. Clients (Neo V5, Hotfix Studio, RPC) read ``public_mode_catalog()``
instead of hardcoding mode lists.

Two personality fields calibrate Hotfix's identity layer (``prompt/identity/SOUL.md``) per
mode. Both have code that reads them, which is why they are fields rather than prose:

- ``radar``: whether a one- or two-sentence adjacent-improvement pitch may close a reply.
  Rendered as a line in the Zone 4 notice, since ``SOUL.md`` defers to "when the mode
  allows radar".
- ``voice``: how much personality shows, ``full`` or ``focused``.
- ``next_steps``: whether the Strategist gets the ``suggest_next_steps`` tool, which turns
  2 or 3 inferred next moves into clickable chips. Planner is off because ``propose_plan``
  is how it closes.

Everything else about a mode's stance lives in its prompt card (``prompt/modes/<id>.md``).

``REPLY_REMINDER`` closes every notice. ``SOUL.md`` states the full communication discipline
in frozen Zone 1, but the notice sits at the very end of the prompt, where small local models
weigh instructions most, so a one-line restatement there holds the reply shape in long
sessions. It is the same for every mode; mode cards tune the shape around it (for example
"one report at the end").
"""

from hotfix_harness.prompt.assemble import load_mode_card


LEGACY_MODE_ALIASES = {
    "agent": "coder",
    "auto": "coder",
    "plan": "planner",
    "ask": "thinker",
}

LEGACY_MODES = ("agent", "plan", "auto", "ask")

REPLY_REMINDER = "Reply: bottom line first, the smallest sufficient answer, then stop."

# Canonical reply-language display names for Zone 4 ``render_language_line``.
# Kept in sync with ``hotfix_coder.neo_v7.i18n.LANGUAGES`` (verified by tests).
LANGUAGE_NAMES = {
    "en": "English",
    "es-419": "Latin American Spanish",
    "pt-BR": "Brazilian Portuguese",
    "fr": "French",
    "de": "German",
    "ja": "Japanese",
    "zh-Hans": "Simplified Chinese",
}


def render_language_line(language):
    """Return the Zone 4 reply-language directive, or ``None`` for default English.

    Returning ``None`` for ``None``, empty string, ``"en"``, or any unknown code
    keeps default English runs and evals byte-identical to pre-i18n prompts.
    """
    code = str(language or "").strip()
    if not code or code == "en":
        return None
    name = LANGUAGE_NAMES.get(code)
    if not name:
        return None
    return "Language: reply to the user in %s (keep code, paths, and symbols as-is)." % name

MODE_SPECS = [
    {
        "id": "coder",
        "label": "Coder",
        "voice": "full",
        "summary": "Collaborate and execute.",
        "promise": "I will adapt to what you need.",
        "guard": "none",
        "badge": "",
        "soft_timebox": True,
        "radar": True,
        "next_steps": True,
    },
    {
        "id": "thinker",
        "label": "Thinker",
        "voice": "full",
        "summary": "Discuss and understand.",
        "promise": "I will preserve your environment while we think.",
        "guard": "read_only",
        "badge": "READ ONLY",
        "soft_timebox": True,
        "radar": True,
        "next_steps": True,
    },
    {
        "id": "planner",
        "label": "Planner",
        "voice": "focused",
        "summary": "Clarify and organize.",
        "promise": "I will resolve uncertainty before we execute.",
        "guard": "plan_only",
        "badge": "PLAN ONLY",
        "soft_timebox": True,
        "radar": False,
        "next_steps": False,
    },
    {
        "id": "inventor",
        "label": "Inventor",
        "voice": "full",
        "summary": "Imagine and create.",
        "promise": "I will expand your imagination.",
        "guard": "none",
        "badge": "",
        "soft_timebox": True,
        "radar": False,
        "next_steps": True,
    },
    {
        "id": "explorer",
        "label": "Explorer",
        "voice": "focused",
        "summary": "Investigate and discover.",
        "promise": "I will actively seek the information you need.",
        "guard": "none",
        "badge": "",
        "soft_timebox": False,
        "radar": False,
        "next_steps": True,
    },
    {
        "id": "executor",
        "label": "Executor",
        "voice": "focused",
        "summary": "Execute without interruption.",
        "promise": "I will get the work done with minimal demands on you.",
        "guard": "none",
        "badge": "",
        "soft_timebox": False,
        "radar": False,
        "next_steps": True,
    },
    {
        "id": "breaker",
        "label": "Breaker",
        "voice": "focused",
        "summary": "Challenge and strengthen.",
        "promise": "I will challenge your thinking in pursuit of a stronger result.",
        "guard": "none",
        "badge": "",
        "soft_timebox": True,
        "radar": False,
        "next_steps": True,
    },
]

_SPEC_BY_ID = {spec["id"]: spec for spec in MODE_SPECS}


def mode_ids():
    """Return the tuple of canonical mode IDs in display order."""
    return tuple(spec["id"] for spec in MODE_SPECS)


def canonical_mode(mode):
    """Map ``mode`` (including legacy aliases) to a canonical mode ID, defaulting to ``coder``."""
    raw = str(mode or "").strip().lower()
    if raw in _SPEC_BY_ID:
        return raw
    if raw in LEGACY_MODE_ALIASES:
        return LEGACY_MODE_ALIASES[raw]
    return "coder"


def get_mode_spec(mode):
    """Return a copy of the mode spec dict for ``mode`` (accepting legacy aliases)."""
    cid = canonical_mode(mode)
    return dict(_SPEC_BY_ID[cid])


def public_mode_catalog():
    """Return the client-facing mode list (id, label, summary, badge, guard)."""
    out = []
    for spec in MODE_SPECS:
        out.append(
            {
                "id": spec["id"],
                "label": spec["label"],
                "summary": spec["summary"],
                "badge": spec["badge"],
                "guard": spec["guard"],
            }
        )
    return out


def render_mode_notice(mode, cwd=None, home_dir=None, language=None):
    """Render the Zone 4 session-mode header, prompt card, personality line, and reply reminder.

    When ``language`` is a supported non-English code, a single ``Language:`` line is
    inserted after the personality line and before ``REPLY_REMINDER``. For ``None``,
    ``"en"``, or unknown codes, output is byte-identical to the default notice.

    Example output for Executor::

        ## Session mode: Executor
        Execute without interruption. ...
        Personality: radar off; next steps on.
        Reply: bottom line first, the smallest sufficient answer, then stop.
    """
    spec = get_mode_spec(mode)
    header = "## Session mode: %s" % spec["label"]
    if spec["badge"]:
        header += " (%s)" % spec["badge"].lower()
    personality = "Personality: radar %s; next steps %s." % (
        "on" if spec["radar"] else "off",
        "on" if spec["next_steps"] else "off",
    )
    lines = [header]
    card = load_mode_card(spec["id"], cwd=cwd, home_dir=home_dir)
    if card:
        lines.append(card)
    lines.append(personality)
    lang_line = render_language_line(language)
    if lang_line:
        lines.append(lang_line)
    lines.append(REPLY_REMINDER)
    return "\n".join(lines)
