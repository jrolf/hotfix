"""Prove the playtest instrument on the Neo V7 screen.

``check`` runs a few scripted sessions on the host, with no model and no
Docker. It asserts that the viewport the person receives is the painted
screen, that typing, sending, and clicking do what those words say, and
that the time spent typing is kept apart from the time the app stayed busy.

The unit battery does not mount a Textual app. This command is where that
proof lives. A live batch runs it first and stops if it fails.
"""

import json
import os
import tempfile

from hotfix_coder.playtest.session import run_scenario
from hotfix_coder.playtest.world import PlaytestError, playtests_dir


def run_check(cache_dir="", vault_dir=""):
    """Run the instrument scenarios and return a list of failure sentences.

    An empty list means the instrument held. The scenarios are the checked-in
    proofs: a draft that stays visible until it is sent, and a question card
    whose choice is clicked by the words on screen.
    """
    cache = cache_dir or tempfile.mkdtemp(prefix="playtest-check-cache-")
    vault = vault_dir or tempfile.mkdtemp(prefix="playtest-check-vault-")
    failures = []
    failures.extend(_check_draft(cache, vault))
    failures.extend(_check_question(cache, vault))
    failures.extend(_check_wait(cache, vault))
    failures.extend(_check_steps(cache))
    return failures


def _check_draft(cache, vault):
    """Type, see the draft, send it, and confirm the clocks stayed apart."""
    failures = []
    path = os.path.join(playtests_dir(), "scenarios", "draft_visible.json")
    try:
        run_scenario(path, cache_dir=cache, vault_dir=vault, batch_id="check-draft")
    except PlaytestError as exc:
        return ["draft_visible did not finish: %s" % exc]
    record = os.path.join(cache, "check-draft", "draft_visible")
    opening = _read(os.path.join(record, "opening.txt"))
    if "Ask anything" not in opening and "Hotfix Coder" not in opening:
        failures.append("The opening viewport is not the Neo V7 screen.")
    actions = _actions(record)
    typed = [row for row in actions if row.get("action") == "type"]
    if not typed or typed[0].get("composer_after") != "hello":
        failures.append("Typing hello did not leave hello in the composer.")
    if typed and "hello" not in str(typed[0].get("viewport") or ""):
        failures.append("The painted viewport did not show the draft hello.")
    sent = [row for row in actions if row.get("action") == "send"]
    if not sent or sent[0].get("composer_after"):
        failures.append("Send did not clear the composer.")
    transcript = _read(os.path.join(record, "transcript.md"))
    if _person_said(transcript, "hello") != 1:
        failures.append("The sent draft did not become exactly one message.")
    if "world" not in transcript:
        failures.append("Say did not replace the second draft with world.")
    for row in typed:
        if float(row.get("keystroke_s") or 0) < 0:
            failures.append("A type action recorded a negative keystroke time.")
        if row.get("settle") == "timeout":
            failures.append("A type action waited out the turn timeout.")
    failures.extend(_ui_error_failures(record, "draft_visible"))
    return failures


def _check_question(cache, vault):
    """Ask a question, click the choice by its painted words, and read the reply."""
    path = os.path.join(playtests_dir(), "scenarios", "question_card.json")
    try:
        run_scenario(path, cache_dir=cache, vault_dir=vault, batch_id="check-question")
    except PlaytestError as exc:
        return ["question_card did not finish: %s" % exc]
    record = os.path.join(cache, "check-question", "question_card")
    actions = _actions(record)
    asked = [row for row in actions if row.get("action") == "say"]
    if not asked or asked[0].get("settle") != "question":
        return ["The question card did not become the surface after the ask."]
    if "Briefly" not in str(asked[0].get("viewport") or ""):
        return ["The painted viewport did not show the choice Briefly."]
    clicked = [row for row in actions if row.get("action") == "click"]
    if not clicked or clicked[0].get("invalid"):
        return ["The click on Briefly did not land."]
    transcript = _read(os.path.join(record, "transcript.md"))
    if "Briefly" not in transcript or "missing.py" not in transcript:
        return ["The reply after the choice is missing from the transcript."]
    return _ui_error_failures(record, "question_card")


def _check_wait(cache, vault):
    """A wait lasts until the delayed reply changes the screen, and spends no action."""
    path = os.path.join(playtests_dir(), "scenarios", "wait_for_reply.json")
    try:
        run_scenario(path, cache_dir=cache, vault_dir=vault, batch_id="check-wait")
    except PlaytestError as exc:
        return ["wait_for_reply did not finish: %s" % exc]
    record = os.path.join(cache, "check-wait", "wait_for_reply")
    actions = _actions(record)
    waits = [row for row in actions if row.get("action") == "wait"]
    if not waits:
        return ["The wait scenario recorded no wait."]
    if float(waits[0].get("settle_s") or 0) < 0.4:
        return ["The wait returned before the delayed reply could arrive."]
    transcript = _read(os.path.join(record, "transcript.md"))
    if "Ready when you are." not in transcript:
        return ["The wait ended without the delayed reply."]
    return _ui_error_failures(record, "wait_for_reply")


def _check_steps(cache):
    """Each check session saved a text and an SVG for the opening screen."""
    step = os.path.join(cache, "check-draft", "draft_visible", "steps", "000.svg")
    text = os.path.join(cache, "check-draft", "draft_visible", "steps", "000.txt")
    if not os.path.isfile(step) or not os.path.isfile(text):
        return ["The opening step did not save a text screen and an SVG."]
    return []


def _person_said(transcript, words):
    """Count person turns whose own words, after the hidden notice, equal ``words``.

    The first person message now carries a hidden environment notice in the
    stored transcript. The person's sentence is the text after that notice.
    """
    from hotfix_coder.environment_notice import strip_environment_notice

    count = 0
    chunks = str(transcript or "").split("**Person.** ")
    for chunk in chunks[1:]:
        body = chunk.split("**Hotfix.**", 1)[0]
        spoken = strip_environment_notice(body.strip())
        if spoken.strip() == words:
            count += 1
    return count


def _ui_error_failures(record_dir, name):
    """Return a failure sentence when the session manifest records an interface error."""
    path = os.path.join(record_dir, "manifest.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    try:
        count = int(data.get("ui_errors") or 0)
    except (TypeError, ValueError):
        count = 0
    if count > 0:
        return ["%s contained %s interface errors." % (name, count)]
    return []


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
