"""Cold second reader: review the task and the diff, then reopen once if work is unmet.

The owner wrote the change, so the owner's context is where a misreading lives.
At the first finish that has a diff, the harness asks a fresh model context that
sees only the task statement and the diff. A ``not_done`` verdict with unmet
items becomes one notice. The owner may act. A second finish is never reviewed.

The output cap is 24,000 tokens because Qwen 4 reasons before it answers, and
that reasoning counts against the cap. An 8,000-token replay left 12.6 percent
of replies unreadable; the same cases at 24,000 tokens left 0.9 percent.
"""

import json
import os
import subprocess

# Diffs longer than this are cut from the start, matching the replay lab.
DIFF_CHARS = 24000
# Qwen 4 spends thousands of tokens reasoning before the JSON verdict.
READER_MAX_TOKENS = 24000
# Past this share of the wall or token budget the turn is already closing.
READER_BUDGET_SKIP = 0.85
GIT_DIFF_TIMEOUT_S = 10

READER_INSTRUCTIONS = """You are reviewing a finished code change. You are given the task statement and the final diff. You did not write this change and you have not seen how it was made.

List every requirement the task statement makes. For each one, decide whether the diff satisfies it. A requirement the diff does not touch is unmet. Do not assume anything the diff does not show.

Reply with one JSON object and nothing else:
{"verdict": "done" or "not_done", "score": integer 0 to 100 for how likely the change fully satisfies the task, "unmet": [short strings, one per unmet requirement]}"""


def new_reader_state(policy):
    """Return the per-turn reader record. ``enabled`` follows the ``cold_reader`` switch.

    Example::

        >>> new_reader_state({"cold_reader": True})["ran"]
        False
    """
    return {
        "enabled": bool((policy or {}).get("cold_reader")),
        "ran": False,
        "verdict": "",
        "score": 0,
        "unmet": [],
        "reopened": False,
        "tokens": 0,
        "parsed": False,
    }


def parse_verdict(text):
    """Return ``(verdict, score, unmet, parsed)`` from a reader reply.

    The first ``{`` through the last ``}`` is parsed as JSON. An unreadable
    reply counts as ``done`` with score 50, so a broken reader cannot reopen
    the turn. ``parsed`` is False in that case.

    Example::

        >>> parse_verdict('{"verdict": "not_done", "score": 20, "unmet": ["missing test"]}')[0]
        'not_done'
        >>> parse_verdict("not json")[3]
        False
    """
    raw = str(text or "")
    start = raw.find("{")
    stop = raw.rfind("}")
    try:
        doc = json.loads(raw[start:stop + 1])
        verdict = "not_done" if str(doc.get("verdict")).strip().lower() == "not_done" else "done"
        score = min(100, max(0, int(doc.get("score"))))
        unmet = [str(item) for item in (doc.get("unmet") or []) if str(item).strip()]
    except (ValueError, TypeError, AttributeError):
        return "done", 50, [], False
    return verdict, score, unmet, True


def workspace_diff(cwd, changed):
    """Return the turn's diff, truncated to ``DIFF_CHARS``.

    A git workspace uses ``git diff``. Any other workspace uses the current
    text of each changed file. An empty result means there is nothing to review.
    """
    cwd = str(cwd or "")
    if not cwd or not os.path.isdir(cwd):
        return ""
    if os.path.isdir(os.path.join(cwd, ".git")):
        try:
            proc = subprocess.run(
                ["git", "diff", "--no-ext-diff"],
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=GIT_DIFF_TIMEOUT_S,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        text = proc.stdout or ""
        return text[:DIFF_CHARS]
    parts = []
    for label in sorted(changed or []):
        path = os.path.join(cwd, label)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                body = handle.read()
        except OSError:
            continue
        parts.append("FILE %s\n%s" % (label, body))
    return "\n\n".join(parts)[:DIFF_CHARS]


def reader_messages(task_text, diff):
    """Return the fresh system and user messages for one reader call."""
    return [
        {"role": "system", "content": READER_INSTRUCTIONS},
        {"role": "user", "content": "TASK STATEMENT\n%s\n\nFINAL DIFF\n%s" % (task_text or "", diff or "")},
    ]


def reopen_notice(unmet):
    """Return the one notice the owner sees after a ``not_done`` verdict."""
    items = "; ".join(str(item) for item in unmet)
    return (
        "A reviewer who saw only the task and your diff reports these as unmet: %s. "
        "If any is right, fix it. If none is, reply with your summary again."
    ) % items


def should_review(agent, rt, fraction, changed):
    """Return True when this finish should call the reader.

    Clones are never reviewed. The reader runs once. A turn with no change,
    or a turn already at 85 percent of its budget, finishes without a review.
    """
    state = rt.get("reader") or {}
    if not state.get("enabled"):
        return False
    if agent.get("depth", 0) > 0:
        return False
    if state.get("ran"):
        return False
    if not changed:
        return False
    if float(fraction or 0.0) >= READER_BUDGET_SKIP:
        return False
    return True


def reader_event(state):
    """Return the one ``hotfix_neo_reader`` payload for this turn."""
    return {
        "verdict": state.get("verdict") or "",
        "score": int(state.get("score") or 0),
        "unmet_count": len(state.get("unmet") or []),
        "reopened": bool(state.get("reopened")),
        "tokens": int(state.get("tokens") or 0),
        "parsed": bool(state.get("parsed")),
    }
