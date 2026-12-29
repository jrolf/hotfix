"""Search a saved playtest record for words that were on screen or only in the transcript.

A finding that quotes text is only as good as the saved screens. This module
looks in two separate places: the painted screens, and the transcript. A
regular expression is used when the needle is wrapped in slashes.
"""

import json
import os
import re


def search_record(record_dir, needle):
    """Return where ``needle`` appears in one session record.

    The result is ``{"on_screen": [step numbers], "in_transcript": bool}``.
    Step 0 is the opening screen. Later steps follow ``actions.jsonl``.
    A needle wrapped in slashes is a regular expression. Otherwise the
    match ignores case.
    """
    matcher = _matcher(needle)
    steps = []
    opening = _read(os.path.join(record_dir, "opening.txt"))
    if matcher(opening):
        steps.append(0)
    step_dir = os.path.join(record_dir, "steps")
    if os.path.isdir(step_dir):
        names = sorted(name for name in os.listdir(step_dir) if name.endswith(".txt"))
        for name in names:
            stem = name[:-4]
            try:
                number = int(stem)
            except ValueError:
                continue
            if matcher(_read(os.path.join(step_dir, name))) and number not in steps:
                steps.append(number)
    if matcher(_read(os.path.join(record_dir, "screen.txt"))) and "final" not in steps:
        # The final screen is also saved as screen.txt. Count it as the last
        # step when the numbered files did not already catch it.
        if steps:
            last = max(item for item in steps if isinstance(item, int))
        else:
            last = 0
        if last not in steps:
            steps.append(last)
    for index, row in enumerate(_actions(record_dir), start=1):
        if matcher(str(row.get("viewport") or "")) and index not in steps:
            steps.append(index)
    steps.sort()
    transcript = _read(os.path.join(record_dir, "transcript.md"))
    return {
        "on_screen": steps,
        "in_transcript": bool(matcher(transcript)),
    }


def walk_cache(cache_dir, needle, batch_id=""):
    """Search every session record under ``cache_dir``.

    Returns three lists: sessions where the text was on screen, with step
    numbers; sessions where it was only in the transcript; and sessions
    with neither.
    """
    on_screen = []
    transcript_only = []
    neither = []
    for record_dir, label in _records(cache_dir, batch_id):
        found = search_record(record_dir, needle)
        if found["on_screen"]:
            on_screen.append({"session": label, "steps": found["on_screen"]})
        elif found["in_transcript"]:
            transcript_only.append({"session": label})
        else:
            neither.append({"session": label})
    return {
        "on_screen": on_screen,
        "transcript_only": transcript_only,
        "neither": neither,
    }


def quoted_needles(text):
    """Return quoted strings of 12 or more characters from ``text``."""
    found = []
    for match in re.finditer(r'"([^"]{12,})"', str(text or "")):
        found.append(match.group(1))
    return found


def _matcher(needle):
    """Return a function that tests one blob of text."""
    raw = str(needle or "")
    if len(raw) >= 2 and raw.startswith("/") and raw.endswith("/"):
        pattern = re.compile(raw[1:-1], re.IGNORECASE)

        def regex_match(blob):
            return bool(pattern.search(str(blob or "")))

        return regex_match
    folded = raw.lower()

    def plain_match(blob):
        return folded in str(blob or "").lower()

    return plain_match


def _records(cache_dir, batch_id):
    """Yield ``(record_dir, label)`` for session folders under the cache."""
    root = os.path.abspath(cache_dir or "")
    if not os.path.isdir(root):
        return
    batches = [batch_id] if batch_id else sorted(os.listdir(root))
    for batch in batches:
        batch_dir = os.path.join(root, batch)
        if not os.path.isdir(batch_dir):
            continue
        for name in sorted(os.listdir(batch_dir)):
            record_dir = os.path.join(batch_dir, name)
            if not os.path.isdir(record_dir):
                continue
            if os.path.isfile(os.path.join(record_dir, "actions.jsonl")) or os.path.isfile(
                os.path.join(record_dir, "screen.txt")
            ):
                yield record_dir, "%s/%s" % (batch, name)


def _actions(record_dir):
    """Read actions.jsonl as a list of dicts."""
    path = os.path.join(record_dir, "actions.jsonl")
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _read(path):
    """Read a text file, or return an empty string."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""
