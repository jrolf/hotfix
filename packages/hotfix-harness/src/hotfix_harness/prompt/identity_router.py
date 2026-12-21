"""Deterministic routing of identity questions to Hotfix's Tier 2 identity documents.

When the person asks who Hotfix is, who built it, whether it is conscious, what it believes
about software, or how it collaborates, the matching ``prompt/identity/<FILE>.md`` is
attached to the conversation before the Strategist speaks, so the answer is grounded in the
written record instead of the base model's guess about itself.

Placement matters for caching. The documents ride in Zone 3 as ``identity_context`` control
records (append-only, hidden from the visible transcript), never in Zone 1 or Zone 2, so the
frozen prefix and the epoch-pinned project zone stay byte-stable and only sessions that ask
pay the tokens. Each document is attached at most once per session.

The patterns are plain regexes (well under a millisecond) and deliberately conservative:
they require second-person phrasing ("you", "your", "Hotfix") so ordinary code questions
such as "who wrote this function" never match. ``SOUL.md`` also tells the model to
``read_slice`` these files for subtler questions the patterns miss.
"""

import re

from hotfix_harness.prompt.assemble import load_identity_doc


# Each entry maps one Tier 2 document to the questions it answers. Order is the order in
# which documents are attached when one message matches several.
IDENTITY_TOPIC_PATTERNS = [
    (
        "ORIGIN.md",
        [
            r"\bwho\s+(made|built|created|wrote|designed|engineered|develop(s|ed)?)\s+(you|hotfix)\b",
            r"\bwho\s+are\s+you\b",
            r"\bwhat\s+is\s+hotfix\b",
            r"\byour\s+(creator|maker|author|origins?|mission|purpose)\b",
            r"\bwhy\s+(do\s+you|does\s+hotfix)\s+exist\b",
            r"\bwhy\s+(were\s+you|was\s+hotfix)\s+(made|built|created)\b",
            r"\b(james\s+)?rolfsen\b",
            r"\bthink\.dev\b",
            r"\bai\s+sovereignty\b",
            r"\b(compare|comparison)\b.*\b(you|yourself|hotfix)\b.*\b(cursor|claude\s+code|codex|aider|cline|copilot|opencode|harness(es)?)\b",
            r"\b(you|hotfix)\b.*\b(better|different)\s+(than|from)\b.*\b(cursor|claude\s+code|codex|aider|cline|copilot|opencode|other\s+harness(es)?)\b",
        ],
    ),
    (
        "NATURE.md",
        [
            r"\bwho\s+are\s+you\b",
            # "What are you?" on its own, not "what are you doing".
            r"\bwhat\s+(exactly\s+)?are\s+you(\s+exactly)?\s*[?.!]*\s*$",
            r"\bare\s+you\s+(conscious|sentient|alive|self[-\s]?aware|human|a\s+person|an?\s+ai|a\s+bot|just\s+an?\s+llm)\b",
            r"\bare\s+you\s+(qwen|claude|gpt|chatgpt|gemini|llama|deepseek|glm|grok)\b",
            r"\bdo\s+you\s+have\s+(a\s+soul|feelings|emotions|consciousness|a\s+mind|free\s+will)\b",
            r"\bwhat\s+(model|llm)\s+are\s+you\b",
        ],
    ),
    (
        "CRAFT.md",
        [
            # "believe" and "value" only: "what do you think about this code" is a code question.
            r"\bwhat\s+do\s+you\s+(believe|value)\b.*\b(code|software|engineering|programming|design)\b",
            r"\byour\s+(engineering|coding|software|design)?\s*(philosophy|principles|values|beliefs|convictions)\b",
            r"\bzen\s+of\s+(thoughtflow|python)\b",
            r"\bwhat\s+makes\s+(good|great|clean)\s+(code|software)\b",
        ],
    ),
    (
        "COLLABORATION.md",
        [
            r"\bhow\s+do\s+you\s+(work|collaborate)\s+with\b",
            r"\bhow\s+(should|can|do)\s+(i|we)\s+(work|collaborate)\s+with\s+you\b",
            r"\bhow\s+do\s+your\s+modes\s+work\b",
            r"\b(change|customi[sz]e|override|evolve|edit)\s+your\s+(personality|identity|voice|soul|behavio(u)?r)\b",
            # Ordinary self-customization questions. Keep the second-person or
            # product-name guard so "add a tool to this function" stays unmatched.
            r"\b(customi[sz]e|evolve|modify)\s+(yourself|you|hotfix)\b",
            r"\bmake\s+(you|hotfix)\s+(my|your|our)\s+own\b",
            r"\bhow\s+(do|can|should)\s+(i|we)\s+make\s+(you|hotfix)\b",
            r"\bchange\s+your\s+(user\s+)?(interface|ui|harness|tools)\b",
            r"\bevolve\s+your\s+harness\b",
            r"\b(you|hotfix)\b.*\b(mcp(\s+server)?|custom\s+tool|new\s+tool)\b",
            r"\b(add|create|write)\s+(an?\s+)?(mcp(\s+server)?|custom\s+tool|new\s+tool)\b.*\b(you|hotfix|for\s+me)\b",
        ],
    ),
]

_COMPILED_TOPICS = [
    (name, [re.compile(pattern, re.IGNORECASE) for pattern in patterns])
    for name, patterns in IDENTITY_TOPIC_PATTERNS
]


def match_identity_topics(text):
    """Return the Tier 2 identity document names that ``text`` asks about, in order.

    Example:
        >>> match_identity_topics("Who built you, and are you conscious?")
        ['ORIGIN.md', 'NATURE.md']
        >>> match_identity_topics("Who wrote this function?")
        []
    """
    body = str(text or "")
    if not body.strip():
        return []
    matched = []
    for name, patterns in _COMPILED_TOPICS:
        for pattern in patterns:
            if pattern.search(body):
                matched.append(name)
                break
    return matched


def identity_record_header(name):
    """Return the first line of the control record that attaches document ``name``.

    The header doubles as the once-per-session marker: ``pending_identity_records``
    looks for it in earlier messages before attaching the same document again.
    """
    return "Identity reference @self/prompt/identity/%s" % name


def pending_identity_records(text, memory, home_dir=None):
    """Return ``[(name, record_text), ...]`` for identity docs to attach for this message.

    Only documents that ``text`` asks about and that are not already in ``memory`` are
    returned, so each one is attached at most once per session. The caller appends each
    ``record_text`` with ``add_control_record(memory, record_text, "identity_context")``.
    Missing or 0-byte (disabled) documents are skipped.
    """
    names = match_identity_topics(text)
    if not names:
        return []

    earlier_text = []
    for msg in memory.get_msgs():
        earlier_text.append(str(msg.get("content") or ""))
    history = "\n".join(earlier_text)

    records = []
    for name in names:
        header = identity_record_header(name)
        if header in history:
            continue
        body = load_identity_doc(name, home_dir=home_dir)
        if not body:
            continue
        record = "%s (ground your answer in this; do not improvise beyond it):\n\n%s" % (header, body)
        records.append((name, record))
    return records
