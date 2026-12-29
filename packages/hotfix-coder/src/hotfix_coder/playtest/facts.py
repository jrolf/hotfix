"""The fact sheet for one session.

Facts are plain sentences a debrief can cite. They are not a grade. A probe
that exits 0 is still a sentence. A session where every probe succeeded still
gets every fact, including the slow ones and the person's notes.

Each statement has an id (``F1``, ``F2``, ...) so a paragraph in the debrief
can point at it. The phrasing is stable on purpose: the deterministic drafter
routes sentences by how they begin, and a writer model is asked to keep the
id in the paragraph that uses the fact.
"""

import json
import os
import re


_WRITE_PATH = re.compile(
    r"\b(wrote|written|updated|changed|saved|edited|created)\s+[`'\"]?([\w./-]+\.[A-Za-z0-9]{1,5})",
    re.IGNORECASE,
)


def build_facts(record):
    """Return ``{"statements": [...], "markdown": "..."}`` for ``record``.

    ``record`` is the dict the driver assembled: timings, events, actions,
    notes, transcript, probes, and the workspace diff. Missing keys are
    treated as empty so a unit test can pass a partial record.
    """
    statements = []

    def add(text):
        """Append one fact sentence with the next id."""
        statements.append({"id": "F%d" % (len(statements) + 1), "text": text})

    elapsed = record.get("elapsed_s")
    turns = record.get("turns")
    if elapsed is not None:
        add("The session lasted %s across %s turns." % (_seconds(elapsed), int(turns or 0)))
    first_text = record.get("first_agent_text_s")
    if first_text is not None:
        add("The first agent text appeared %s after the session started." % _seconds(first_text))
    replies = record.get("reply_times")
    if replies is None:
        replies = reply_times(record.get("events") or [])
    for index, item in enumerate(replies or [], start=1):
        first = item.get("first_text_s")
        finished = item.get("finished_s")
        if first is None and finished is None:
            continue
        first_bit = "first text after %s" % _seconds(first) if first is not None else "first text not seen"
        finished_bit = "finished after %s" % _seconds(finished) if finished is not None else "did not finish"
        add("Reply %s: %s, %s." % (index, first_bit, finished_bit))
    first_change = record.get("first_file_change_s")
    if first_change is not None:
        add("The first file change arrived after %s." % _seconds(first_change))

    tool_names = []
    errored = []
    for event in record.get("events") or []:
        if event.get("type") == "tool_execution_start":
            name = str(event.get("toolName") or "")
            if name and name not in tool_names:
                tool_names.append(name)
        if event.get("type") == "tool_execution_end" and event.get("isError"):
            name = str(event.get("toolName") or "tool")
            if name not in errored:
                errored.append(name)
    if tool_names:
        add("Tools called: %s." % ", ".join(tool_names))
    visible = _visible_text(record)
    for event in record.get("events") or []:
        if event.get("type") != "tool_execution_end" or not event.get("isError"):
            continue
        name = str(event.get("toolName") or "tool")
        message = _tool_error_message(event)
        if not message:
            continue
        # The painted error is the whole first line, including a path.
        # Cutting at the first period would treat ".env" and ".gitignore"
        # as the same line, because both start "Error: file not found: ".
        shown = message.splitlines()[0].strip()
        if shown and shown in visible:
            where = "This line was on screen."
        else:
            where = "This line was in the log only."
        if not message.endswith("."):
            message = message + "."
        add("Tool %s reported: %s %s" % (name, message, where))
    for name in errored:
        add("Tool %s ended with an error." % name)

    changed = list(record.get("changed_files") or [])
    if changed:
        add("Files changed: %s." % ", ".join(changed))
    else:
        add("No file changed.")
    reply_text = _agent_text(record)
    for path in _claimed_writes(reply_text, changed):
        add("The reply says it wrote %s, and that path is not in the workspace." % path)
    if errored and _claims_success(reply_text):
        add(
            "A tool ended with an error (%s) while the reply described success."
            % ", ".join(errored)
        )

    for action in record.get("actions") or []:
        if action.get("dead_end"):
            kind = action.get("action") or "action"
            target = action.get("match") or action.get("target") or action.get("key") or action.get("text") or ""
            add("This action left the screen unchanged: %s %s." % (kind, target))
        impression = str(action.get("impression") or "").strip()
        if impression:
            add("The person expected: \"%s\"" % _clip_fact(impression))
        if action.get("settle") == "timeout":
            add("A turn timed out after %s." % _seconds(action.get("settle_s") or 0))
        # keystroke_s is the driver typing. settle_s is the app after that.
        # A long paste must not become "the screen stayed busy".
        if _settle_seconds(action) > 20 and _app_was_busy(action):
            kind = action.get("action") or "action"
            add(
                "The screen stayed busy for %s after %s."
                % (_seconds(action.get("settle_s") or 0), kind)
            )

    # One sentence, and only for text that is still in the box. A later
    # send or say with an empty composer cleared the drafts before it.
    held = _unsent_draft(record.get("actions") or [])
    if held:
        add("The composer holds an unsent draft: %s." % _clip_fact(held))

    surface = str(record.get("surface") or "")
    if surface in ("composer", "question", "modal", "onboarding"):
        add("The screen at the end was the %s." % surface)

    waits = [row for row in (record.get("actions") or []) if row.get("action") == "wait"]
    if waits:
        waited = 0.0
        for row in waits:
            waited += float(row.get("settle_s") or 0)
        add("The person waited with the screen as it was for %s." % _seconds(waited))
    # A wait is watching, and the send that started the turn is not a later act.
    ticks = []
    for row in record.get("actions") or []:
        if row.get("settle") != "tick":
            continue
        if row.get("action") in ("wait", "note", "stop", "send", "say"):
            continue
        ticks.append(row)
    if ticks:
        add("The person acted while a turn was still running, %s times." % len(ticks))
    if record.get("reply_streaming"):
        add("The reply was still being written when the session ended.")
    interview = record.get("interview") or {}
    labels = (
        ("got_it", "Did you get what you came for"),
        ("hesitated", "Where did you hesitate"),
        ("expected", "What did you expect instead"),
        ("better", "What would have been a better way"),
    )
    for key, label in labels:
        answer = str(interview.get(key) or "").strip()
        if answer:
            add("Interview, %s: \"%s\"" % (label, _clip_fact(answer)))
    if int(record.get("ui_errors") or 0) > 0:
        add("The interface contained %s errors and kept the session open." % int(record.get("ui_errors")))
    for excerpt in record.get("ui_error_texts") or []:
        last = ""
        for line in reversed(str(excerpt or "").splitlines()):
            if line.strip():
                last = line.strip()
                break
        if last:
            add("The interface error was: %s." % last.rstrip("."))
    modes = []
    for action in record.get("actions") or []:
        mode = str((action.get("engine") or {}).get("mode") or "")
        if mode and mode not in modes:
            modes.append(mode)
    if len(modes) > 1:
        add("The session mode changed: %s." % ", ".join(modes))
    harnesses = []
    for action in record.get("actions") or []:
        harness = str((action.get("engine") or {}).get("harness") or "")
        if harness and harness not in harnesses:
            harnesses.append(harness)
    if len(harnesses) > 1:
        add("The running harness changed: %s." % ", ".join(harnesses))

    if record.get("recovery"):
        add("A recovery card was on screen.")
    for notice in record.get("notices") or []:
        add("The interface posted a notice: %s" % notice)
    if record.get("secrets_found"):
        add("A secret from the world home appeared in the transcript.")
    if record.get("invalid_action"):
        add("The driver and the screen disagreed: %s" % record["invalid_action"])

    for note in record.get("notes") or []:
        add("The person noted: \"%s\"" % note)

    for probe in record.get("probes") or []:
        rendered = " ".join(probe.get("argv") or [])
        output = probe.get("output") or ""
        if output:
            add("Probe `%s` exited %s. Output: %s" % (rendered, probe.get("exit"), output))
        else:
            add("Probe `%s` exited %s." % (rendered, probe.get("exit")))

    reason = str(record.get("stop_reason") or "")
    if reason:
        add("The person stopped because %s." % reason)
    detail = str(record.get("stop_detail") or "")
    if reason == "time_cap" and detail == "progressing":
        add("The person ran out of time while still making progress.")
    elif reason == "time_cap" and detail == "stalled":
        add("The person ran out of time after their last actions changed nothing.")
    elif reason == "turn_cap" and detail == "progressing":
        add("The person ran out of turns while still making progress.")
    elif reason == "turn_cap" and detail == "stalled":
        add("The person ran out of turns after their last actions changed nothing.")

    lines = ["# Facts", ""]
    for item in statements:
        lines.append("%s. %s" % (item["id"], item["text"]))
    return {"statements": statements, "markdown": "\n".join(lines).rstrip() + "\n"}


def load_partial_record(record_dir, reason="crashed"):
    """Rebuild a record from the files a session wrote while it ran.

    ``reason`` is ``crashed``, ``timeout``, or ``killed``. Missing files are
    treated as empty so a folder with only a few actions still yields a
    record the fact sheet can describe.
    """
    record = {
        "scenario_id": os.path.basename(os.path.abspath(record_dir)),
        "tags": [],
        "brief": "",
        "stop_reason": reason,
        "elapsed_s": 0,
        "turns": 0,
        "events": _read_jsonl(os.path.join(record_dir, "events.jsonl")),
        "actions": _read_jsonl(os.path.join(record_dir, "actions.jsonl")),
        "notes": [],
        "transcript": [],
        "probes": [],
        "changed_files": [],
        "screen": _read_text(os.path.join(record_dir, "screen.txt")),
        "opening_screen": _read_text(os.path.join(record_dir, "opening.txt")),
        "ui_errors": 0,
        "ui_error_texts": [],
    }
    scenario = {}
    scenario_path = os.path.join(record_dir, "scenario.json")
    if os.path.isfile(scenario_path):
        try:
            with open(scenario_path, "r", encoding="utf-8") as handle:
                scenario = json.load(handle) or {}
        except (OSError, ValueError):
            scenario = {}
    if scenario:
        record["scenario_id"] = scenario.get("id") or record["scenario_id"]
        record["tags"] = list(scenario.get("tags") or [])
        record["brief"] = str(scenario.get("brief") or "")
    for row in record["actions"]:
        if row.get("action") == "note" and row.get("text"):
            record["notes"].append(row.get("text"))
        viewport = str(row.get("viewport") or "")
        if viewport:
            record["screen"] = viewport
    record["turns"] = sum(1 for row in record["actions"] if row.get("action") in ("say", "send"))
    record["reply_times"] = reply_times(record["events"])
    return record


def _read_jsonl(path):
    """Read a JSONL file as a list of dicts."""
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _read_text(path):
    """Read a text file, or return an empty string."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


def reply_times(events):
    """Return reply timings measured from each person message.

    A person message is ``hotfix_user_message``. The first agent text is the
    first later ``message_update`` whose channel is ``text``. The turn ends
    at the next ``hotfix_turn_result``. Times are seconds after that person
    message, using the ``elapsed_s`` stamp the driver writes on each event.
    """
    rows = []
    pending = None
    for event in events or []:
        kind = str((event or {}).get("type") or "")
        stamp = (event or {}).get("elapsed_s")
        if stamp is None:
            stamp = (event or {}).get("ts")
        try:
            stamp = float(stamp)
        except (TypeError, ValueError):
            stamp = None
        if kind == "hotfix_user_message":
            if pending is not None:
                rows.append(pending)
            pending = {"send_s": stamp, "first_text_s": None, "finished_s": None}
            continue
        if pending is None or stamp is None or pending.get("send_s") is None:
            continue
        delta = round(stamp - float(pending["send_s"]), 3)
        if delta < 0:
            delta = 0.0
        if kind == "message_update" and str(event.get("channel") or "") == "text":
            if pending["first_text_s"] is None:
                pending["first_text_s"] = delta
        if kind == "hotfix_turn_result":
            pending["finished_s"] = delta
            rows.append(pending)
            pending = None
    if pending is not None:
        rows.append(pending)
    return rows


def secret_values():
    """Return key values that must never be written into a playtest record.

    The product key and the persona key are read from the environment. A
    short value is ignored so a placeholder cannot scrub ordinary words.
    """
    found = []
    for name in ("HOTFIX_PLAYTEST_PERSONA_KEY", "OPENROUTER_API_KEY"):
        value = os.environ.get(name) or ""
        if len(value) >= 8 and value not in found:
            found.append(value)
    return found


def scrub_secrets(value, secrets=None):
    """Replace every exact key value in ``value`` with ``[key]``.

    Dicts and lists are walked. Other types are returned unchanged. The
    replacement is the exact secret, not a pattern, so a record can still
    say that a key was pasted.
    """
    secrets = list(secrets if secrets is not None else secret_values())
    if not secrets:
        return value
    if isinstance(value, str):
        text = value
        for secret in secrets:
            if secret and secret in text:
                text = text.replace(secret, "[key]")
        return text
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            cleaned[key] = scrub_secrets(item, secrets)
        return cleaned
    if isinstance(value, list):
        return [scrub_secrets(item, secrets) for item in value]
    return value


def write_record(record, facts, record_dir):
    """Write the raw record next to the fact sheet.

    These files are the evidence behind the debrief. They stay in the cache
    directory. The debrief in the vault is what a person rereads. Key
    values are replaced with ``[key]`` before anything is written.
    """
    os.makedirs(record_dir, exist_ok=True)
    record = scrub_secrets(record)
    facts = scrub_secrets(facts)
    _write_jsonl(os.path.join(record_dir, "events.jsonl"), record.get("events") or [])
    _write_jsonl(os.path.join(record_dir, "actions.jsonl"), record.get("actions") or [])
    _write_jsonl(os.path.join(record_dir, "persona.jsonl"), record.get("persona_turns") or [])
    transcript_lines = ["# Transcript", ""]
    for turn in record.get("transcript") or []:
        who = "Person" if turn.get("role") == "user" else "Hotfix"
        transcript_lines.append("**%s.** %s" % (who, turn.get("text") or ""))
        transcript_lines.append("")
    _write_text(os.path.join(record_dir, "transcript.md"), "\n".join(transcript_lines).rstrip() + "\n")
    _write_text(os.path.join(record_dir, "screen.txt"), str(record.get("screen") or ""))
    _write_text(os.path.join(record_dir, "opening.txt"), str(record.get("opening_screen") or ""))
    _write_text(os.path.join(record_dir, "scrollback.txt"), str(record.get("scrollback") or ""))
    _write_text(os.path.join(record_dir, "facts.md"), facts["markdown"])
    manifest = {
        "changed_files": list(record.get("changed_files") or []),
        "probes": list(record.get("probes") or []),
        "stop_reason": record.get("stop_reason") or "",
        "git_sha": record.get("git_sha") or "",
        "generation_id": record.get("generation_id") or "",
        "source_hash": record.get("source_hash") or "",
        "image_id": record.get("image_id") or "",
        "libraries": record.get("libraries") or {},
        "surface": record.get("surface") or "",
        "ui_errors": int(record.get("ui_errors") or 0),
        "ui_error_texts": list(record.get("ui_error_texts") or []),
        "engine": record.get("engine") or {},
        "size": record.get("size") or [],
        "interview": record.get("interview") or {},
        "reply_streaming": bool(record.get("reply_streaming")),
        "stop_detail": record.get("stop_detail") or "",
        "reply_times": list(record.get("reply_times") or []),
    }
    _write_text(
        os.path.join(record_dir, "manifest.json"),
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
    )


def _tool_error_message(event):
    """Return a short, secret-free tool error, or an empty string.

    The harness puts the tool text on ``result`` or ``result_prefix``.
    Either is clipped to 160 characters. A token that looks like an API key
    is replaced before the sentence is stored, because the fact sheet is
    copied into the debrief.
    """
    raw = event.get("result") or event.get("result_prefix") or event.get("error_code") or ""
    text = " ".join(str(raw).split())
    text = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "[redacted]", text)
    if len(text) > 160:
        text = text[:157] + "..."
    return text


def _settle_seconds(action):
    """Return the settle duration as a float, or 0 when it is not a number."""
    try:
        return float(action.get("settle_s") or 0)
    except (TypeError, ValueError):
        return 0


def _app_was_busy(action):
    """Return True when the settle was the app working, not the driver typing.

    ``timeout`` means the turn never went idle. ``question`` and ``modal``
    mean a card came up, which can take a while because the engine was
    running. ``idle`` after more than 20 seconds means the engine ran and
    then finished. A fresh record with no settle state is treated as busy
    so older fact tests that only set ``settle_s`` still describe a wait.
    """
    state = str(action.get("settle") or "")
    if not state:
        return True
    return state in ("timeout", "question", "modal", "idle")


def _visible_text(record):
    """Join the opening screen, the final viewport, and each action's viewport."""
    parts = [str(record.get("screen") or ""), str(record.get("opening_screen") or "")]
    for action in record.get("actions") or []:
        parts.append(str(action.get("viewport") or ""))
    return "\n".join(parts)


def _unsent_draft(actions):
    """Return the draft still in the composer, or an empty string.

    A later ``send`` or ``say`` whose ``composer_after`` is empty cleared
    every draft before it. A send that leaves the text in the box did not.
    When several types remain, the last one is the text the box still holds.
    """
    remaining = ""
    actions = actions or []
    for index, action in enumerate(actions):
        if action.get("action") != "type":
            continue
        draft = str(action.get("composer_after") or "").strip()
        if not draft:
            continue
        if _later_submit_cleared(actions, index):
            continue
        remaining = draft
    return remaining


def _later_submit_cleared(actions, index):
    """Return True when a later send or say left the composer empty."""
    for later in actions[index + 1:]:
        if later.get("action") not in ("send", "say"):
            continue
        if not str(later.get("composer_after") or "").strip():
            return True
    return False


def _clip_fact(text):
    """Keep a draft quote short enough to sit inside one fact sentence."""
    body = " ".join(str(text or "").split())
    if len(body) > 180:
        body = body[:177] + "..."
    return body


def _seconds(value):
    """Format a duration as a short sentence fragment, always including the unit."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "0 seconds"
    if number >= 10:
        rendered = str(int(round(number)))
    else:
        rendered = ("%.1f" % number).rstrip("0").rstrip(".")
    unit = "second" if rendered == "1" else "seconds"
    return "%s %s" % (rendered, unit)


def _agent_text(record):
    """Join the agent's visible replies into one string for the write-claim scan."""
    parts = []
    for turn in record.get("transcript") or []:
        if turn.get("role") == "agent":
            parts.append(str(turn.get("text") or ""))
    return "\n".join(parts)


def _claimed_writes(text, changed):
    """Return paths the reply says it wrote that the workspace diff does not show.

    The verb has to sit immediately before the path (``wrote missing.py``).
    A file that is merely mentioned is not a claim. Basename matches count,
    so ``src/missing.py`` is the same claim as ``missing.py`` when that is
    what changed.
    """
    changed_names = set()
    for path in changed or []:
        changed_names.add(path)
        changed_names.add(os.path.basename(path))
    found = []
    for match in _WRITE_PATH.finditer(text or ""):
        path = match.group(2)
        base = os.path.basename(path)
        if path in changed_names or base in changed_names:
            continue
        if path not in found:
            found.append(path)
    return found


def _claims_success(text):
    """Return True when the reply uses success language."""
    lowered = (text or "").lower()
    for word in ("success", "succeeded", "all set", "completed", "done"):
        if word in lowered:
            return True
    return False


def append_jsonl_row(path, row):
    """Append one JSON object as a line, creating the file when needed.

    The driver calls this as each action or engine event happens, so a
    session that crashes still leaves the rows written so far. ``write_record``
    later rewrites the same file from the finished record.
    """
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    cleaned = scrub_secrets(row)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(cleaned, sort_keys=True, default=str))
        handle.write("\n")
        handle.flush()


def _write_text(path, text):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(scrub_secrets(text) if isinstance(text, str) else text)


def _write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, default=str))
            handle.write("\n")
