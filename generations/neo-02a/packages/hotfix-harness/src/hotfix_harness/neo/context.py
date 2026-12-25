"""What the model sees: the frozen prefix, the carried conversation, and the context cap.

The system prefix is built once per agent. Carried turns are earlier replies
only. The context cap elides old tool results and never drops messages, so
tool call ids stay paired with their results.
"""

import os
import platform
import time


CHARS_PER_TOKEN = 3.5
ELIDE_AT_FRACTION = 0.80
ELIDE_TO_FRACTION = 0.50
KEEP_RECENT_STEPS = 6
INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md", ".hotfix/AGENTS.md")
INSTRUCTION_CHARS = 6000
LISTING_ENTRIES = 60

_PROMPT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompt.md")


def estimate_tokens(messages):
    """Return a rough token count for a message list (characters divided by 3.5).

    Example::

        >>> estimate_tokens([{"role": "user", "content": "x" * 35}])
        10
    """
    chars = 0
    for message in messages:
        chars += len(str(message.get("content") or ""))
        for call in message.get("tool_calls") or []:
            chars += len(str((call.get("function") or {}).get("arguments") or ""))
    return int(chars / CHARS_PER_TOKEN)


def load_prompt():
    """Return the kernel system prompt text (``prompt.md``)."""
    with open(_PROMPT_PATH, "r", encoding="utf-8") as handle:
        return handle.read().strip()


def workspace_facts(cwd):
    """Return a short fact sheet about the workspace: path, platform, date, top-level entries."""
    try:
        names = sorted(os.listdir(cwd))
    except OSError:
        names = []
    shown = []
    for name in names:
        if name in (".git", "__pycache__", "node_modules", ".venv"):
            continue
        if os.path.isdir(os.path.join(cwd, name)):
            shown.append(name + "/")
        else:
            shown.append(name)
    more = ""
    if len(shown) > LISTING_ENTRIES:
        more = " (+%d more)" % (len(shown) - LISTING_ENTRIES)
    lines = [
        "## Workspace",
        "- Directory: %s" % cwd,
        "- Platform: %s %s, Python %s" % (platform.system(), platform.machine(), platform.python_version()),
        "- Date: %s" % time.strftime("%Y-%m-%d"),
        "- Git repository: %s" % ("yes" if os.path.isdir(os.path.join(cwd, ".git")) else "no"),
        "- Top level: %s%s" % (", ".join(shown[:LISTING_ENTRIES]) or "(empty)", more),
    ]
    return "\n".join(lines)


def project_instructions(cwd):
    """Return the first project instructions file found (capped), or ``""``."""
    for name in INSTRUCTION_FILES:
        path = os.path.join(cwd, name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(INSTRUCTION_CHARS + 1)
        except OSError:
            continue
        if len(text) > INSTRUCTION_CHARS:
            text = text[:INSTRUCTION_CHARS] + "\n[truncated]"
        return "## Project instructions (%s)\n%s" % (name, text.strip())
    return ""


def build_system_prefix(cwd, extra="", config=None, home_dir=None, emit=None):
    """Return the frozen system message text for an agent in ``cwd``.

    ``extra`` is appended verbatim (the session passes the mode card and the
    reply-language note there). When ``neo_skills`` is on, a workspace-triggered
    skill catalog and matched bodies are inserted before ``extra``. Owner and
    clones share this exact prefix; a clone learns its role from its brief, not
    from a different prompt.
    """
    parts = [load_prompt(), workspace_facts(cwd)]
    instructions = project_instructions(cwd)
    if instructions:
        parts.append(instructions)
    if config is not None:
        from hotfix_harness.neo.skills import prepare_prefix, skills_enabled

        if skills_enabled(config):
            skill_text, skill_events = prepare_prefix(cwd, config=config, home_dir=home_dir)
            if skill_text:
                parts.append(skill_text)
            if emit is not None:
                for event in skill_events:
                    emit(event)
    if extra:
        parts.append(str(extra).strip())
    return "\n\n".join(parts)


def fit_context(messages, cap_tokens):
    """Elide old tool results in place until the list fits; return the number elided.

    Nothing happens below 80% of ``cap_tokens``. Above it, tool results older
    than the last six assistant steps are replaced by a one-line stub, oldest
    first, until the estimate is under 50%. The system prefix, the person's
    messages, and every assistant message stay intact, and every tool result
    keeps its ``tool_call_id``, so the list stays valid for every provider.
    """
    if not cap_tokens or estimate_tokens(messages) < cap_tokens * ELIDE_AT_FRACTION:
        return 0
    assistant_positions = []
    for index, message in enumerate(messages):
        if message.get("role") == "assistant":
            assistant_positions.append(index)
    if len(assistant_positions) <= KEEP_RECENT_STEPS:
        return 0
    boundary = assistant_positions[-KEEP_RECENT_STEPS]
    target = cap_tokens * ELIDE_TO_FRACTION
    elided = 0
    for index in range(boundary):
        message = messages[index]
        if message.get("role") != "tool" or message.get("_elided"):
            continue
        size = len(str(message.get("content") or ""))
        message["content"] = "[older tool result elided to save context: %d chars]" % size
        message["_elided"] = True
        elided += 1
        if estimate_tokens(messages) < target:
            break
    return elided


def wire_messages(messages):
    """Return a copy of ``messages`` without kernel-private keys (``_elided``) for the provider."""
    out = []
    for message in messages:
        clean = {}
        for key, value in message.items():
            if not key.startswith("_"):
                clean[key] = value
        out.append(clean)
    return out
