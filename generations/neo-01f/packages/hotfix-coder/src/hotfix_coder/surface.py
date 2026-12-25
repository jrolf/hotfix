"""Plain facts the full-screen session draws, with no Textual widgets.

The interface asks three questions that do not need a model and do not need
the terminal:

- What did the person just commit to, in a handful of chips?
- Should a written file be shown as prose (a letter, a script, a caption)
  or as a code write?
- How does a run of tool calls, thoughts, and delegations compress into
  one line the person can open?

The widgets in ``interface.py`` call these functions and stay in charge of
mounting, focus, and collapse. Keeping the rules here means a unit test can
pin them without starting the app.
"""

import re


_FILENAME_RE = re.compile(r"(?<![\w./])([A-Za-z0-9_-]+\.[A-Za-z]{1,5})(?![\w])")
_PORT_RE = re.compile(r"\bport\s+(\d{2,5})\b", re.IGNORECASE)
_INTEGER_RE = re.compile(r"\b(\d+)\b")
_CONTRAST_RE = re.compile(r"\b(disagree|said|versus|vs|and)\b", re.IGNORECASE)
_PROSE_WORDS = ("email", "paragraph", "script", "caption")


def parse_you_said(text):
    """Return up to four chips from a message the person just sent.

    A chip is a filename (``name.ext`` with a 1 to 5 letter extension), a
    port written as ``port`` plus a number, or one chip for two different
    integers when the message also contains a contrast word (``disagree``,
    ``said``, ``versus``, ``vs``, or ``and``). The pair chip is the smaller
    reading of the two numbers joined as ``4 and 1``. Filenames come first,
    then the port, then the pair, and the list stops at four.

    An empty message, or a message with none of those shapes, returns an
    empty list. The caller replaces the previous strip. This function does
    not remember earlier messages.

    Example::

        parse_you_said("the slide said 4, Finance has 1, write CALL.txt")
        ["CALL.txt", "4 and 1"]
    """
    raw = str(text or "")
    chips = []
    seen = set()

    def add(label):
        if not label or label in seen or len(chips) >= 4:
            return
        seen.add(label)
        chips.append(label)

    for match in _FILENAME_RE.finditer(raw):
        add(match.group(1))
    port = _PORT_RE.search(raw)
    if port:
        add("port " + port.group(1))
    if _CONTRAST_RE.search(raw):
        numbers = []
        for match in _INTEGER_RE.finditer(raw):
            value = match.group(1)
            if value not in numbers:
                numbers.append(value)
            if len(numbers) == 2:
                break
        if len(numbers) == 2:
            add("%s and %s" % (numbers[0], numbers[1]))
    return chips


def present_as_prose(path, said_text=""):
    """Return True when a written file should read as words, not as code.

    ``.txt`` is always prose. Otherwise the message that was just sent has
    to contain one of ``email``, ``paragraph``, ``script``, or ``caption``.
    The path is only the filename the card titles. The said text is the
    strip's source message, not the file body.

    Example::

        present_as_prose("EMAIL.txt", "write the paragraph")
        True
        present_as_prose("calc.py", "fix the rate")
        False
    """
    name = str(path or "").rsplit("/", 1)[-1].lower()
    if name.endswith(".txt"):
        return True
    haystack = str(said_text or "").lower()
    for word in _PROSE_WORDS:
        if word in haystack:
            return True
    return False


def trace_group_summary(rows, seconds=None):
    """Return the one-line header for a run of background rows.

    ``rows`` is a list of dicts. Each dict has ``kind`` (``tool``,
    ``thought``, or ``delegation``) and optionally ``error`` (the first
    error line, or empty). ``seconds`` is how long the run has been open.
    The line names the counts (``8 tool calls``, ``3 thoughts``), then the
    error count, then the seconds, then the first error line so a collapsed
    group does not hide a failure.

    An empty run returns ``Background``.
    """
    tools = 0
    thoughts = 0
    delegations = 0
    errors = []
    for row in rows or []:
        kind = str(row.get("kind") or "tool")
        if kind == "thought":
            thoughts += 1
        elif kind == "delegation":
            delegations += 1
        else:
            tools += 1
        error = str(row.get("error") or "").strip()
        if error:
            errors.append(error)
    parts = []
    if tools:
        noun = "tool call" if tools == 1 else "tool calls"
        parts.append("%d %s" % (tools, noun))
    if thoughts:
        noun = "thought" if thoughts == 1 else "thoughts"
        parts.append("%d %s" % (thoughts, noun))
    if delegations:
        noun = "delegation" if delegations == 1 else "delegations"
        parts.append("%d %s" % (delegations, noun))
    if errors:
        noun = "error" if len(errors) == 1 else "errors"
        parts.append("%d %s" % (len(errors), noun))
    if seconds is not None:
        parts.append("%ds" % int(seconds))
    line = ", ".join(parts) if parts else "Background"
    if errors:
        line = "%s %s" % (line, errors[0])
    return line


def first_prose_lines(body, limit=12):
    """Return the first ``limit`` lines of ``body``, joined for a card.

    The copy control keeps the full body. The card shows this prefix so a
    long file does not become the whole turn. A body with fewer lines is
    returned unchanged.
    """
    lines = str(body or "").splitlines()
    return "\n".join(lines[:limit])


_FENCE_OPEN_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*([\w+#.-]*)\s*$")


def split_markdown_fences(markdown):
    """Return the reply as alternating prose and code parts, so code can own a copy button.

    A part is ``{"kind": "prose", "text": str}`` or
    ``{"kind": "code", "lang": str, "code": str}``. Prose parts keep their
    Markdown unchanged, so a reply with no fences round-trips to one prose
    part and renders exactly as before. An unterminated fence (a reply that
    is still streaming) runs to the end of the text, which is what a reader
    expects: the code block has started and everything after it is code.

    Example::

        split_markdown_fences("Set RATE.\\n\\n```python\\nRATE = 2\\n```\\n")
        [{"kind": "prose", "text": "Set RATE."},
         {"kind": "code", "lang": "python", "code": "RATE = 2\\n"}]
    """
    text = str(markdown or "")
    parts = []
    prose = []
    code = None
    lang = ""
    fence = ""

    def flush_prose():
        """Append the accumulated prose as one part, then start a fresh buffer."""
        body = "".join(prose).strip()
        prose.clear()
        if body:
            parts.append({"kind": "prose", "text": body})

    for line in text.splitlines(keepends=True):
        if code is None:
            opening = _FENCE_OPEN_RE.match(line.rstrip("\n"))
            if opening is not None:
                flush_prose()
                fence = opening.group(1)
                lang = (opening.group(2) or "").strip()
                code = []
                continue
            prose.append(line)
            continue
        # Inside a fence: an unindented marker of the same character and at least the
        # opener's length closes it, exactly as CommonMark specifies.
        closing = _FENCE_OPEN_RE.match(line.rstrip("\n"))
        if closing is not None and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence):
            parts.append({"kind": "code", "lang": lang, "code": "".join(code)})
            code = None
            lang = ""
            fence = ""
            continue
        code.append(line)
    if code is not None:
        parts.append({"kind": "code", "lang": lang, "code": "".join(code)})
    flush_prose()
    return parts


def markdown_has_code(markdown):
    """Return True when ``markdown`` contains at least one fenced code block."""
    for part in split_markdown_fences(markdown):
        if part["kind"] == "code":
            return True
    return False
