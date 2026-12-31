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
INSTRUCTION_CHARS = 24000
# NEO-03A read the first instruction file only, capped at 6,000 characters.
CLASSIC_INSTRUCTION_CHARS = 6000
LISTING_ENTRIES = 60

_NEO_DIR = os.path.dirname(os.path.abspath(__file__))
# One prompt per frame. "classic" is the NEO-03A text byte for byte.
PROMPT_FILES = {
    "classic": os.path.join(_NEO_DIR, "prompt_classic.md"),
    "delegate_first": os.path.join(_NEO_DIR, "prompt_delegate_first.md"),
    "lean": os.path.join(_NEO_DIR, "prompt_lean.md"),
    "conductor": os.path.join(_NEO_DIR, "prompt_conductor.md"),
}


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


def load_prompt(frame="delegate_first"):
    """Return the kernel system prompt text for ``frame``.

    Example::

        >>> load_prompt("classic") == load_prompt("delegate_first")
        False
    """
    path = PROMPT_FILES.get(frame) or PROMPT_FILES["delegate_first"]
    with open(path, "r", encoding="utf-8") as handle:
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


def project_instructions(cwd, frame="delegate_first"):
    """Return the project instructions section for ``cwd``, or ``""``.

    The classic frame (eval) reads the first of ``AGENTS.md``, ``CLAUDE.md``,
    and ``.hotfix/AGENTS.md`` that exists, capped at 6,000 characters, exactly
    as NEO-03A did. The delegate-first frame (interactive) reads all of them,
    once each, each capped at 24,000 characters, and a cut file says how much
    is missing.
    """
    if frame == "classic":
        return _classic_instructions(cwd)
    sections = []
    seen = set()
    for name in INSTRUCTION_FILES:
        path = os.path.join(cwd, name)
        if not os.path.isfile(path) or os.path.realpath(path) in seen:
            continue
        seen.add(os.path.realpath(path))
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue
        if len(text) > INSTRUCTION_CHARS:
            marker = "\n[truncated at %d of %d characters; read the rest with file_read]"
            text = text[:INSTRUCTION_CHARS] + marker % (INSTRUCTION_CHARS, len(text))
        sections.append("## Project instructions (%s)\n%s" % (name, text.strip()))
    return "\n\n".join(sections)


def _classic_instructions(cwd):
    """Return the NEO-03A instruction section: the first file found, capped, or ``""``."""
    for name in INSTRUCTION_FILES:
        path = os.path.join(cwd, name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(CLASSIC_INSTRUCTION_CHARS + 1)
        except OSError:
            continue
        if len(text) > CLASSIC_INSTRUCTION_CHARS:
            text = text[:CLASSIC_INSTRUCTION_CHARS] + "\n[truncated]"
        return "## Project instructions (%s)\n%s" % (name, text.strip())
    return ""


def build_system_prefix(cwd, extra="", frame="delegate_first"):
    """Return the frozen system message text for an agent in ``cwd``.

    ``extra`` is appended verbatim (the session passes the mode card and the
    reply-language note there). ``frame`` picks the prompt and the
    instruction-file rule. Owner and clones share this exact prefix; a clone
    learns its role from its brief, not from a different prompt.
    """
    parts = [load_prompt(frame), workspace_facts(cwd)]
    instructions = project_instructions(cwd, frame)
    if instructions:
        parts.append(instructions)
    if extra:
        parts.append(str(extra).strip())
    return "\n\n".join(parts)


def fit_context(messages, cap_tokens, policy=None):
    """Elide old tool results in place until the list fits; return the number elided.

    Nothing happens below 80% of ``cap_tokens``. Above it, tool results older
    than the last six assistant steps are replaced by a one-line stub, oldest
    first, until the estimate is under 50%. The system prefix, the person's
    messages, and every assistant message stay intact, and every tool result
    keeps its ``tool_call_id``, so the list stays valid for every provider.
    ``policy`` may override the three fractions; missing keys keep the
    neo-04b defaults.
    """
    policy = policy or {}
    elide_at = policy.get("elide_at_fraction", ELIDE_AT_FRACTION)
    elide_to = policy.get("elide_to_fraction", ELIDE_TO_FRACTION)
    keep_recent = int(policy.get("keep_recent_steps", KEEP_RECENT_STEPS))
    if not cap_tokens or estimate_tokens(messages) < cap_tokens * elide_at:
        return 0
    assistant_positions = []
    for index, message in enumerate(messages):
        if message.get("role") == "assistant":
            assistant_positions.append(index)
    if len(assistant_positions) <= keep_recent:
        return 0
    boundary = assistant_positions[-keep_recent]
    target = cap_tokens * elide_to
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
