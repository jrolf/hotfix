"""Who Hotfix is, for interactive sessions: the soul, the harness block, and the client's layer.

Documents resolve in three places: the person's ``~/.hotfix/prompt/identity/``
(wins per file, empty disables), the harness's ``prompt/identity/``, and the
layers a client names in ``identity_dirs`` (Hotfix Coder's ``CODER.md``).
"""

import os

from hotfix_harness.conversation.modes import get_mode_spec
from hotfix_harness.prompt.assemble import load_identity_doc
from hotfix_harness.prompt.identity_router import match_identity_topics


ALIAS = "@identity/"


def client_dirs(config):
    """Return the identity folders the client named, from config or ``HOTFIX_IDENTITY_DIRS``."""
    named = list(config.get("identity_dirs") or [])
    named.extend(os.environ.get("HOTFIX_IDENTITY_DIRS", "").split(os.pathsep))
    out = []
    for folder in named:
        if folder and folder not in out and os.path.isdir(folder):
            out.append(folder)
    return out


def _client_layer(config):
    """Return every document in the client's identity folders, joined."""
    parts = []
    for folder in client_dirs(config):
        for fname in sorted(os.listdir(folder)):
            if fname.endswith(".md") and fname != "README.md":
                with open(os.path.join(folder, fname), "r", encoding="utf-8") as handle:
                    parts.append(handle.read().strip())
    return "\n\n".join(part for part in parts if part)


def harness_block(session, mode):
    """Return the ``<harness_identity>`` block for the running harness, model, and mode."""
    from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__

    lines = [
        "<harness_identity>",
        "harness: %s (id %s, version %s)" % (HARNESS_GENERATION, HARNESS_ID, __version__),
        "active_model: %s" % (session.config.get("default_model") or "unknown"),
        "mode: %s" % get_mode_spec(mode)["label"],
        "workspace_cwd: %s" % session.cwd,
        "</harness_identity>",
    ]
    return "\n".join(lines)


def prefix(session, home_dir, mode):
    """Return the identity part of the interactive prompt for ``mode``."""
    spec = get_mode_spec(mode)
    personality = "Personality: voice %s; radar %s; next steps %s." % (
        spec["voice"],
        "on" if spec["radar"] else "off",
        "on" if spec["next_steps"] else "off",
    )
    parts = [
        load_identity_doc("SOUL.md", home_dir=home_dir),
        _client_layer(session.config),
        harness_block(session, mode),
        personality,
    ]
    return "\n\n".join(part for part in parts if part)


WORK_NOTICE = (
    "Before you start on the message below: if it splits into two or more independent pieces of real work, "
    "your first action after a quick look is one `delegate` call per piece, all in the same step, and you do "
    "not write those pieces yourself. If its answer depends on current or outside information, run "
    "`web_search` first, then fetch what you need, and cite the links."
)
NEXT_STEPS_NOTICE = (
    "Finished work or a meaningful answer is only complete with next steps: in the same step as your reply, "
    "call `suggest_next_steps` with 2 to 5 specific moves, written in the language of the message below. "
    "A reply without that call is unfinished. Skip it for trivial replies, and do not list the steps in "
    "your text."
)


def turn_notice(session):
    """Return this turn's reminders as chat messages.

    The reminder sits beside the message in the model's context only, never in
    the saved conversation. Delegation, searching, and next-step buttons are
    choices the model makes; a line next to the request is followed far more
    reliably than one deep in the system prompt. Eval sessions never get it.

    Example::

        owner["messages"].extend(turn_notice(session))
    """
    parts = ["[Harness notice]", WORK_NOTICE]
    spec = get_mode_spec(session.mode)
    if spec["next_steps"] and "next_steps" in session.client_capabilities:
        parts.append(NEXT_STEPS_NOTICE)
    return [{"role": "user", "content": " ".join(parts)}]


def records(message, home_dir):
    """Return the chat messages that ground an identity question, or ``[]``.

    Example::

        owner["messages"].extend(records("who built you?", home_dir))
    """
    out = []
    for name in match_identity_topics(message):
        body = load_identity_doc(name, home_dir=home_dir)
        if body:
            text = "[Identity reference %s%s; ground your answer in it and do not improvise beyond it]\n\n%s"
            out.append({"role": "user", "content": text % (ALIAS, name, body)})
    return out


def read_alias(path, home_dir):
    """Return the file behind ``@identity/<FILE>.md``, or ``""``."""
    if not path.startswith(ALIAS):
        return ""
    from hotfix_harness.prompt.assemble import identity_doc_source

    return identity_doc_source(os.path.basename(path), home_dir=home_dir)
