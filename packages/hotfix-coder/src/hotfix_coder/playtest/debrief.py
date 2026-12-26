"""Turn a fact sheet and a transcript into a written debrief.

The debrief answers six questions in prose. A paragraph has to point at a
fact id, or quote a string that actually appears in the record. A paragraph
with no pin is dropped. A section that ends up empty says so in one sentence,
so a quiet question is visible.

The last two questions are the ones a morning read needs: what the best
outcome would have looked like, and whether the evidence points at the
harness, the Coder interface, or both. The drafter answers those from the
brief, the stop reason, and the way each fact sentence begins. A writer
model is asked to do the same in its own sentences.

When a writer model is configured it writes the prose. When it returns a
score instead, it is asked once more, and then the fact sheet is kept with a
note that the debrief was rejected. With no writer model, a deterministic
drafter still answers the six questions from the facts, so a scripted proof
run produces sentences without spending a token.
"""

import os
import re


SECTIONS = [
    "How could this have gone better?",
    "What would have felt better to use?",
    "How could we have helped them faster?",
    "What would have made this more intuitive?",
    "What would the best outcome have looked like?",
    "Is this the harness or the Coder interface?",
]

QUIET = "Nothing in this session pointed at this."

_SCORE_HINT = re.compile(r"\b(score|pass/fail|grade|ap score)\b", re.IGNORECASE)


# The first line of a debrief says who wrote it. A rejected model reply
# uses the drafter line, because the file that remains is the fact sheet.
_DRAFTER_LINE = "This debrief was drafted from the fact sheet."
_MODEL_LINE = "This debrief was written by the pinned model from the fact sheet."


def draft_debrief(record, facts, prior_lines=None):
    """Write the debrief from the fact sheet alone.

    Each fact is placed by the way its sentence begins. Notes go under how
    the session felt. Timings and tool lists go under speed. Dead ends and
    recovery cards go under intuition. Everything else, including probe
    output and a reply that names a missing file, goes under how it could
    have gone better. A fact can land in two sections when it is a note
    about waiting. The quiet sentence fills a section that received nothing.

    The best-outcome section is one sentence built from the brief and the
    stop reason, pinned to the stop fact. The attribution section sorts
    facts by their opening words: screen and notes toward Coder, tool and
    timing facts toward the harness. A fact can be named on both sides.
    """
    buckets = {title: [] for title in SECTIONS}
    for item in facts.get("statements") or []:
        for title in _buckets_for(item["text"]):
            buckets[title].append("%s (%s)" % (item["text"], item["id"]))
    buckets[SECTIONS[4]] = [_best_outcome(record, facts)]
    buckets[SECTIONS[5]] = _attribution(facts)
    for title in SECTIONS:
        if not buckets[title]:
            buckets[title] = [QUIET]
    return _assemble(record, buckets, prior_lines or [])


def write_debrief(record, facts, out_path, prior_lines=None, writer_fn=None):
    """Write the debrief markdown to ``out_path`` and return that path.

    ``writer_fn`` receives the prompt and returns markdown. ``None`` uses
    ``draft_debrief``. A writer that omits the six headings is asked once
    to rewrite. If it still does not, the file holds the fact sheet and a
    rejection note instead of a fake debrief.
    """
    prior_lines = list(prior_lines or [])
    if writer_fn is None:
        text = draft_debrief(record, facts, prior_lines)
        text = _filter_sections(text, record, facts, prior_lines)
        authored = _DRAFTER_LINE
    else:
        prompt = writer_prompt(record, facts, prior_lines)
        text = str(writer_fn(prompt) or "")
        if not _has_sections(text) or _looks_like_a_score(text):
            text = str(writer_fn(prompt + "\n\n" + _REWRITE) or "")
        if not _has_sections(text) or _looks_like_a_score(text):
            text = _rejected(facts)
            authored = _DRAFTER_LINE
        else:
            text = _filter_sections(text, record, facts, prior_lines)
            authored = _MODEL_LINE
    text = authored + "\n\n" + text.lstrip()
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write(text)
        if not text.endswith("\n"):
            handle.write("\n")
    return out_path


def writer_prompt(record, facts, prior_lines):
    """Build the prompt for the writer model.

    The model is told to answer the six questions in sentences and to pin
    each paragraph to a fact id or a quote. It is told not to grade. It is
    told which moments belong to the screen the person touched and which
    belong to the agent behind that screen.
    """
    lines = [
        "Write a debrief of this Hotfix Coder session for the people who build it.",
        "Do not grade the session. Do not say pass or fail. Do not give a score.",
        "Do not propose a patch.",
        "Write markdown with these headings, each as a level-2 heading, in this order:",
    ]
    for title in SECTIONS:
        lines.append("## %s" % title)
    lines.append(
        "Under each heading, write short paragraphs. Each paragraph says what happened and what would have been better. End the paragraph with the fact id it uses, like (F1), or quote at least a few words that appear in the transcript, the notes, or the facts. A paragraph with no pin will be dropped."
    )
    lines.append(
        "A Coder point is something the person saw or touched: the setup window, a question card, the composer, a click that did nothing, a notice, a recovery card, an unsent draft, or wording that was on screen. A harness point is what the agent did behind that screen: a tool error, a claim that does not match the files, time until the first reply, or a turn that never closed. A moment can be both. Say which part is which."
    )
    lines.append(
        "A fact that says a line was on screen is what the person could see. A fact that says a line was in the log only was not on the screen. A sentence about what the person saw has to pin an on-screen fact, an unsent draft, or the viewport. Do not describe a log-only tool error as something the person saw."
    )
    lines.append(
        "An impression fact is what the person reported. This prompt does not contain their reasoning scratchpad. Do not invent a chain of thought."
    )
    lines.append(
        "Under the best-outcome heading, say what the person would have seen and been able to do. Write sentences, not a patch and not a score."
    )
    lines.append(
        "If a heading has nothing to say, write exactly: %s" % QUIET
    )
    lines.append(
        "Label a subjective reading as a reading. Keep a measurement mechanical."
    )
    if prior_lines:
        lines.append("Earlier debriefs with a shared tag:")
        for line in prior_lines:
            lines.append("- %s" % line)
        lines.append("If a moment resembles one of those, say so and name it.")
    lines.append("")
    lines.append("Brief: %s" % (record.get("brief") or ""))
    lines.append("Stop: %s" % (record.get("stop_reason") or ""))
    lines.append("")
    lines.append(facts.get("markdown") or "")
    lines.append("")
    lines.append("Transcript:")
    for turn in record.get("transcript") or []:
        who = "Person" if turn.get("role") == "user" else "Hotfix"
        lines.append("%s: %s" % (who, turn.get("text") or ""))
    return "\n".join(lines)


def write_across(batch_id, scenario_ids, debrief_paths, out_path, failures=None):
    """Write the short cross-session note for a batch.

    One session cannot show a pattern across sessions, and the note says
    that. Two or more sessions are named by id. The note points at the
    debrief files rather than scoring them. ``failures`` is a list of
    ``{"id", "error"}`` dicts for sessions that never wrote a debrief.
    Those ids are named too, and the error text itself stays in failures.md.
    """
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    lines = ["# Across this batch", "", "Batch `%s`." % batch_id, ""]
    if len(scenario_ids) < 2:
        only = scenario_ids[0] if scenario_ids else "(none)"
        lines.append(
            "Only one session ran (%s), so there is no cross-session pattern to name." % only
        )
    else:
        joined = ", ".join(scenario_ids)
        lines.append(
            "These sessions ran: %s. Read them together and look for the same awkwardness showing up more than once. Each debrief is a separate document:"
            % joined
        )
        lines.append("")
        for scenario_id, path in zip(scenario_ids, debrief_paths):
            lines.append("- %s: `%s`" % (scenario_id, path))
    failed = [item.get("id") or "(unknown)" for item in (failures or [])]
    if failed:
        lines.append("")
        lines.append(
            "These sessions failed before a debrief: %s. The error text is in failures.md."
            % ", ".join(failed)
        )
    text = "\n".join(lines).rstrip() + "\n"
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return out_path


def recent_debrief_lines(vault_dir, tags, limit=6):
    """Return short lines from recent debriefs that share a tag.

    The writer may name one of these when a moment repeats. The line is the
    debrief title plus the batch directory, which is enough to find the file.
    """
    root = os.path.join(vault_dir, "debriefs")
    if not os.path.isdir(root):
        return []
    found = []
    wanted = set(tags or [])
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if not name.endswith(".md") or name == "across.md":
                continue
            path = os.path.join(dirpath, name)
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    text = handle.read()
            except OSError:
                continue
            if wanted and not any(tag in text for tag in wanted):
                continue
            title = name[:-3]
            for line in text.splitlines():
                if line.startswith("# "):
                    title = line[2:].strip()
                    break
            batch = os.path.basename(dirpath)
            try:
                stamp = os.path.getmtime(path)
            except OSError:
                stamp = 0
            found.append((stamp, "%s (%s)" % (title, batch)))
    found.sort(reverse=True)
    lines = []
    for _stamp, line in found:
        if line not in lines:
            lines.append(line)
        if len(lines) >= limit:
            break
    return lines


def _buckets_for(text):
    """Return the section titles a fact sentence belongs under."""
    felt = SECTIONS[1]
    faster = SECTIONS[2]
    intuitive = SECTIONS[3]
    better = SECTIONS[0]
    if text.startswith("The person noted:") or text.startswith("The person expected:"):
        titles = [felt]
        lowered = text.lower()
        if any(word in lowered for word in ("wait", "slow", "long", "before")):
            titles.append(faster)
        return titles
    if text.startswith("The first agent") or text.startswith("The session lasted"):
        return [faster]
    if text.startswith("The first file"):
        return [faster]
    if text.startswith("Tools called") or text.startswith("A turn timed out"):
        return [faster]
    if text.startswith("Tool ") or text.startswith("The screen stayed busy"):
        return [faster]
    if text.startswith("The screen at the end"):
        return [intuitive]
    if text.startswith("This action left") or text.startswith("A recovery card"):
        return [intuitive]
    if text.startswith("The composer holds"):
        return [intuitive]
    if text.startswith("The driver and the screen") or text.startswith("The interface posted"):
        return [intuitive]
    return [better]


def _best_outcome(record, facts):
    """One pinned sentence: what finishing the brief would have looked like.

    The pin is the stop-reason fact when one exists, otherwise the first
    fact. The sentence names the brief and the stop reason so a reader can
    see the gap without a patch.
    """
    brief = str(record.get("brief") or "use the app. ").strip()
    reason = str(record.get("stop_reason") or "the session ended").strip()
    pin = ""
    for item in facts.get("statements") or []:
        if str(item.get("text") or "").startswith("The person stopped"):
            pin = item.get("id") or ""
            break
    if not pin:
        statements = facts.get("statements") or []
        if statements:
            pin = statements[0].get("id") or ""
    sentence = (
        "The person was trying to %s They stopped because %s. "
        "The best outcome would have been that request finished on screen, "
        "with the result visible and a clear next step, instead of ending on %s."
        % (brief, reason, reason)
    )
    if pin:
        return "%s (%s)" % (sentence, pin)
    return sentence


def _attribution(facts):
    """Sort fact sentences into Coder, harness, or both.

    Screen, notes, notices, dead clicks, and recovery cards are what the
    person saw or touched, so they are Coder. Tool results, timings, file
    claims, and probes are what the agent did behind the screen, so they
    are the harness. A note that mentions waiting is both: the person felt
    the wait, and the wait is a timing fact.
    """
    coder = []
    harness = []
    for item in facts.get("statements") or []:
        text = str(item.get("text") or "")
        pin = "%s (%s)" % (text, item.get("id") or "")
        on_coder, on_harness = _sides(text)
        if on_coder:
            coder.append(pin)
        if on_harness:
            harness.append(pin)
    if not coder and not harness:
        return []
    lines = []
    if coder:
        lines.append("Coder, what the person saw or touched: %s" % " ".join(coder))
    else:
        lines.append("Nothing in the facts points at the Coder interface.")
    if harness:
        lines.append("Harness, what the agent did behind that screen: %s" % " ".join(harness))
    else:
        lines.append("Nothing in the facts points at the harness.")
    return lines


def _sides(text):
    """Return ``(coder, harness)`` for one fact sentence."""
    coder = text.startswith("The person noted") or text.startswith("The person expected")
    coder = coder or text.startswith("The interface posted")
    coder = coder or text.startswith("This action left") or text.startswith("A recovery card")
    coder = coder or text.startswith("The driver and the screen")
    coder = coder or text.startswith("The screen at the end")
    coder = coder or text.startswith("The composer holds")
    harness = text.startswith("Tool ") or text.startswith("Tools called")
    harness = harness or text.startswith("The first agent") or text.startswith("The session lasted")
    harness = harness or text.startswith("A turn timed out") or text.startswith("The screen stayed busy")
    harness = harness or text.startswith("The reply says") or text.startswith("A tool ended")
    harness = harness or text.startswith("Files changed") or text.startswith("No file changed")
    harness = harness or text.startswith("The first file") or text.startswith("Probe ")
    if text.startswith("The person noted") or text.startswith("The person expected"):
        lowered = text.lower()
        if any(word in lowered for word in ("wait", "slow", "long", "before")):
            harness = True
    if text.startswith("Tool ") and "was on screen" in text:
        coder = True
    return coder, harness


def _assemble(record, buckets, prior_lines):
    """Join the header, the narrative, and the six sections."""
    lines = ["# %s" % (record.get("scenario_id") or "session"), ""]
    build = record.get("git_sha") or "unknown"
    variant = record.get("generation_id") or record.get("harness_variant") or ""
    if variant:
        build = "%s (%s)" % (build, variant)
    source_hash = record.get("source_hash") or ""
    lines.append(
        "Build `%s`. Image `%s`. Agent `%s`. Person `%s`. Tags: %s."
        % (
            build,
            record.get("image_id") or "host",
            record.get("agent_model") or "unset",
            record.get("persona_model") or "unset",
            ", ".join(record.get("tags") or []) or "(none)",
        )
    )
    if source_hash:
        lines.append("Generation source `%s`." % source_hash)
    lines.append(
        "The person and the agent used the same model family, so a blind spot they share can hide from both."
    )
    lines.append("")
    brief = record.get("brief") or "do something in the app"
    reason = record.get("stop_reason") or "the session ended"
    lines.append("The person was trying to %s They stopped because %s." % (brief, reason))
    if prior_lines:
        lines.append("")
        lines.append("This resembles an earlier debrief: %s." % prior_lines[0])
    lines.append("")
    for title in SECTIONS:
        lines.append("## %s" % title)
        lines.append("")
        for paragraph in buckets[title]:
            lines.append(paragraph)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _has_sections(text):
    """Return True when every heading is present as a level-2 heading."""
    for title in SECTIONS:
        if "## %s" % title not in text:
            return False
    return True


def _looks_like_a_score(text):
    """Return True when the body is a grade rather than the six questions.

    A debrief that has the headings and also happens to contain the word
    "score" inside a quoted note is kept. A body with no headings that
    talks like a grade is rejected.
    """
    if _has_sections(text):
        return False
    return bool(_SCORE_HINT.search(text or ""))


def _rejected(facts):
    """The file we keep when the writer will not produce prose."""
    lines = [
        "# Debrief rejected",
        "",
        "The debrief was rejected because it was not prose under the six questions.",
        "",
        facts.get("markdown") or "",
    ]
    return "\n".join(lines).rstrip() + "\n"


def _filter_sections(text, record, facts, prior_lines):
    """Drop section paragraphs that cite nothing in the record.

    The quiet sentence is kept. A paragraph is pinned when it contains a
    fact id or a stretch of at least 12 characters copied from the notes,
    the transcript, the fact text, or an earlier-debrief line.
    """
    corpus = _corpus(record, facts, prior_lines)
    fact_ids = [item["id"] for item in facts.get("statements") or []]
    chunks = _split_sections(text)
    lines = []
    # Keep any preamble before the first section (the title and the narrative).
    lines.append(chunks["preamble"].strip())
    lines.append("")
    for title in SECTIONS:
        lines.append("## %s" % title)
        lines.append("")
        kept = []
        for paragraph in chunks["sections"].get(title) or []:
            if paragraph.strip() == QUIET or _pinned(paragraph, corpus, fact_ids):
                kept.append(paragraph.strip())
        if not kept:
            kept.append(QUIET)
        for paragraph in kept:
            lines.append(paragraph)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _split_sections(text):
    """Split markdown into the preamble and a dict of section paragraphs."""
    preamble = []
    sections = {title: [] for title in SECTIONS}
    current = None
    bucket = []
    for line in text.splitlines():
        heading = None
        if line.startswith("## "):
            name = line[3:].strip()
            if name in sections:
                heading = name
        if heading is not None:
            if current is None:
                preamble = bucket
            else:
                sections[current] = _paragraphs(bucket)
            current = heading
            bucket = []
            continue
        bucket.append(line)
    if current is None:
        preamble = bucket
    else:
        sections[current] = _paragraphs(bucket)
    return {"preamble": "\n".join(preamble), "sections": sections}


def _paragraphs(lines):
    """Split a list of lines into blank-line-separated paragraphs."""
    text = "\n".join(lines).strip()
    if not text:
        return []
    parts = []
    for block in re.split(r"\n\s*\n", text):
        cleaned = block.strip()
        if cleaned:
            parts.append(cleaned)
    return parts


def _corpus(record, facts, prior_lines):
    """Collect the strings a paragraph is allowed to quote."""
    chunks = []
    for item in facts.get("statements") or []:
        chunks.append(item["text"])
    for note in record.get("notes") or []:
        chunks.append(str(note))
    for turn in record.get("transcript") or []:
        chunks.append(str(turn.get("text") or ""))
    for line in prior_lines or []:
        chunks.append(str(line))
    return chunks


def _pinned(paragraph, corpus, fact_ids):
    """Return True when ``paragraph`` cites a fact id or a recorded quote."""
    for fact_id in fact_ids:
        if fact_id in paragraph:
            return True
    for chunk in corpus:
        if len(chunk) >= 12 and chunk in paragraph:
            return True
        if len(chunk) >= 12 and chunk[:40] in paragraph:
            return True
    return False


_REWRITE = (
    "Rewrite the debrief as prose. Use every level-2 heading from the prompt, in that order. "
    "Do not include a score, a grade, or a pass/fail line."
)
