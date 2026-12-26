"""Hidden environment notices for Hotfix Coder sessions.

The agent that answers a person often cannot see which harness, model, or
thinking level is live. Config files and earlier replies go stale the moment
the person switches any of those. Coder already knows the live values, because
it is the process that launched or hosted the harness.

This module writes a short notice onto the person's next user message when a
session starts, when the environment changes, or when the notice would fall
out of a NEO carry window. The system prefix stays unchanged, so prefix cache
stays warm. The person never sees the notice: display paths strip it before
drawing the transcript.

``engine_host.py`` cannot import this module. The child host may talk only to
the standard library and the hosted ``hotfix_harness``. The wrap therefore
lives on the Coder side: in-process engines and ``RemoteEngine.submit``.
"""

NOTICE_HEADER = "[Hotfix environment]"
# NEO carries the last 20 user and assistant messages. Eight turns is sixteen
# of those messages, which leaves room for the latest notice to stay in reach.
REATTACH_AFTER_TURNS = 8
NOTICE_STATE_ATTR = "_hotfix_environment_notice_state"


def environment_fingerprint(engine):
    """Return a stable string of the live harness, model, and thinking level.

    Two fingerprints compare equal only when the agent is still running in the
    same environment. Missing engine methods fall back to session config so an
    older hosted harness still produces a fingerprint.

    Example::

        >>> class Engine:
        ...     harness = {"id": "neo-01a", "label": "NEO-01A", "version": "0.1.0"}
        ...     session = type("S", (), {"config": {"default_provider": "openrouter", "default_model": "m", "default_thinking_level": "high"}})()
        >>> "neo-01a" in environment_fingerprint(Engine())
        True
    """
    facts = environment_facts(engine)
    parts = [
        facts["harness_id"],
        facts["harness_label"],
        facts["harness_version"],
        facts["coder_version"],
        facts["provider"],
        facts["model"],
        facts["thinking"],
    ]
    return "|".join(parts)


def environment_facts(engine):
    """Return the live environment fields the notice prints.

    ``engine`` may be an in-process ``SessionEngine`` or a hosted
    ``RemoteEngine``. ``current_model`` and ``thinking_view`` are used when
    the engine has them. Otherwise the session config supplies provider,
    model, and thinking.
    """
    harness = _harness_identity(engine)
    provider, model, thinking = _model_facts(engine)
    return {
        "harness_id": harness["id"],
        "harness_label": harness["label"],
        "harness_version": harness["version"],
        "coder_version": _coder_version(),
        "provider": provider,
        "model": model,
        "thinking": thinking,
    }


def format_environment_notice(engine):
    """Return the hidden notice text for ``engine``'s current environment.

    The first line is ``NOTICE_HEADER`` so display code can strip the block
    without parsing the fields. The last line tells the agent that earlier
    replies may describe an older environment.

    Example::

        >>> class Engine:
        ...     harness = {"id": "hfx-v7c", "label": "HFX-V7C", "version": "0.16.3"}
        ...     session = type("S", (), {"config": {"default_provider": "openrouter", "default_model": "m", "default_thinking_level": "low"}})()
        >>> format_environment_notice(Engine()).startswith("[Hotfix environment]")
        True
    """
    facts = environment_facts(engine)
    lines = [
        NOTICE_HEADER,
        "Harness: %s (%s), hotfix-harness %s" % (
            facts["harness_label"],
            facts["harness_id"],
            facts["harness_version"] or "unknown",
        ),
        "Interface: hotfix-coder %s" % (facts["coder_version"] or "unknown"),
        "Model: %s / %s" % (facts["provider"] or "unknown", facts["model"] or "unknown"),
        "Thinking: %s" % (facts["thinking"] or "unknown"),
        "This is the current environment. Earlier messages may describe an older one.",
    ]
    return "\n".join(lines)


def attach_environment_notice(engine, text):
    """Return ``text`` with the current notice prepended when the agent needs it.

    Empty text is returned unchanged so the engine's empty-message check still
    fires. The notice is attached on the first submit, when the fingerprint
    changes, and again after ``REATTACH_AFTER_TURNS`` submits so a NEO carry
    window cannot drop the latest notice.
    """
    message = str(text or "")
    if not message.strip():
        return message

    state = _notice_state(engine)
    fingerprint = environment_fingerprint(engine)
    needs_notice = (
        not state.get("attached")
        or state.get("fingerprint") != fingerprint
        or int(state.get("turns_since_attach") or 0) >= REATTACH_AFTER_TURNS
    )
    if not needs_notice:
        state["turns_since_attach"] = int(state.get("turns_since_attach") or 0) + 1
        return message

    state["attached"] = True
    state["fingerprint"] = fingerprint
    state["turns_since_attach"] = 0
    notice = format_environment_notice(engine)
    return notice + "\n\n" + message


def strip_environment_notice(text):
    """Return ``text`` without a leading environment notice.

    Display, resume, edit, and save paths call this so the person sees only
    what they typed. Text that does not start with ``NOTICE_HEADER`` is
    returned unchanged.

    Example::

        >>> strip_environment_notice("hello")
        'hello'
    """
    raw = str(text or "")
    if not raw.startswith(NOTICE_HEADER):
        return raw
    parts = raw.split("\n\n", 1)
    if len(parts) == 2:
        return parts[1]
    return ""


def strip_environment_notices_from_transcript(markdown):
    """Return Markdown conversation text with environment notices removed.

    ``transcript_markdown`` writes each person turn as ``## YOU`` followed by
    the stored user message. When that message begins with the notice, this
    keeps the heading and the person's own words.
    """
    text = str(markdown or "")
    if NOTICE_HEADER not in text:
        return text
    marker = "## YOU\n\n"
    pieces = text.split(marker)
    if len(pieces) == 1:
        return strip_environment_notice(text)
    out = [pieces[0]]
    for piece in pieces[1:]:
        out.append(marker)
        # The notice sits at the start of the person section, before the next heading.
        out.append(strip_environment_notice(piece))
    return "".join(out)


def wrap_engine_submit(engine):
    """Replace ``engine.submit`` with a wrapper that attaches the notice.

    The same engine object is returned. Engines without ``submit``, and
    engines that were already wrapped, are left alone. The original
    ``submit`` still receives empty text unchanged.
    """
    if engine is None:
        return engine
    if getattr(engine, NOTICE_STATE_ATTR, None) is not None:
        return engine
    original = getattr(engine, "submit", None)
    if not callable(original):
        return engine

    setattr(engine, NOTICE_STATE_ATTR, {
        "attached": False,
        "fingerprint": "",
        "turns_since_attach": 0,
    })

    def submit(text, *args, **kwargs):
        """Attach the environment notice when needed, then call the real submit."""
        return original(attach_environment_notice(engine, text), *args, **kwargs)

    engine.submit = submit
    return engine


def _notice_state(engine):
    """Return the per-engine notice record, creating it when wrap was skipped."""
    state = getattr(engine, NOTICE_STATE_ATTR, None)
    if isinstance(state, dict):
        return state
    state = {
        "attached": False,
        "fingerprint": "",
        "turns_since_attach": 0,
    }
    try:
        setattr(engine, NOTICE_STATE_ATTR, state)
    except Exception:
        pass
    return state


def _harness_identity(engine):
    """Return ``{"id", "label", "version"}`` for the harness answering ``engine``."""
    harness = getattr(engine, "harness", None)
    if isinstance(harness, dict) and (harness.get("id") or harness.get("label")):
        return {
            "id": str(harness.get("id") or ""),
            "label": str(harness.get("label") or harness.get("id") or ""),
            "version": str(harness.get("version") or ""),
        }
    try:
        from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__

        return {
            "id": str(HARNESS_ID),
            "label": str(HARNESS_GENERATION),
            "version": str(__version__),
        }
    except Exception:
        return {"id": "", "label": "", "version": ""}


def _model_facts(engine):
    """Return ``(provider, model, thinking)`` from the engine or its session config."""
    provider = ""
    model = ""
    thinking = ""

    current = getattr(engine, "current_model", None)
    if callable(current):
        try:
            view = current() or {}
        except Exception:
            view = {}
        if isinstance(view, dict):
            provider = str(view.get("provider") or "")
            model = str(view.get("model") or "")
            thinking = str(view.get("thinking_effective") or "")

    if not thinking:
        thinking_view = getattr(engine, "thinking_view", None)
        if callable(thinking_view):
            try:
                view = thinking_view() or {}
            except Exception:
                view = {}
            if isinstance(view, dict):
                thinking = str(view.get("thinking_effective") or "")

    config = {}
    session = getattr(engine, "session", None)
    if session is not None:
        config = getattr(session, "config", None) or {}
    if not isinstance(config, dict):
        config = {}
    if not provider:
        provider = str(config.get("default_provider") or "")
    if not model:
        model = str(config.get("default_model") or "")
    if not thinking:
        thinking = str(config.get("default_thinking_level") or "")
    return provider, model, thinking


def _coder_version():
    """Return the installed ``hotfix_coder`` version, or ``""`` when it cannot be read."""
    try:
        from hotfix_coder import __version__

        return str(__version__ or "")
    except Exception:
        return ""
