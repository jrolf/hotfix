"""Findings and the morning note for one playtest batch.

A finding is one sentence pinned to a scenario, a step, and a screenshot.
It carries a label (perception, action, clock, or product) and a side
(Coder, harness, or both). It carries no grade and no severity number.

Notes and interview answers are findings too. A claim that a reply was cut
off is dropped when that step's screen still showed the reply being written.

The batch note is written from the ledger. When a writer model is pinned,
the writer groups the findings. When it is not, the ledger itself is the
note, grouped by surface.
"""

import json
import os


def findings_from_facts(scenario_id, facts, record, record_dir=""):
    """Return finding dicts drawn from the fact sheet, the notes, and the interview.

    A fact becomes a finding when it names a wait, a dead end, a tool error,
    an unsent draft, a contained interface error, or a stop that was not
    the goal. A note or an interview answer becomes a finding unless it
    claims a cut-off reply while that step was still streaming.
    """
    rows = []
    surface = str((record or {}).get("surface") or "composer")
    actions = (record or {}).get("actions") or []
    for item in (facts or {}).get("statements") or []:
        text = str(item.get("text") or "")
        label, side = _classify(text)
        if not label:
            continue
        if _false_cutoff(text, record):
            continue
        step, shot = _pin(text, actions)
        row = {
            "scenario": scenario_id,
            "fact": item.get("id") or "",
            "surface": surface,
            "label": label,
            "side": side,
            "text": text,
            "step": step,
            "screenshot": shot,
        }
        seen = _seen_on_screen(text, record_dir)
        if seen is not None:
            row["seen_on_screen"] = seen
        rows.append(row)
    return rows


def _seen_on_screen(text, record_dir):
    """Return True or False when a quoted string can be checked, else None."""
    if not record_dir:
        return None
    from hotfix_coder.playtest.evidence import quoted_needles, search_record

    needles = quoted_needles(text)
    if not needles:
        return None
    for needle in needles:
        found = search_record(record_dir, needle)
        if not found["on_screen"]:
            return False
    return True


def _classify(text):
    """Return ``(label, side)`` for a fact that is worth a finding, or ``("", "")``."""
    if text.startswith("The screen stayed busy") or text.startswith("A turn timed out"):
        return "clock", "both"
    if text.startswith("The person waited"):
        return "clock", "coder"
    if text.startswith("This action left the screen unchanged"):
        return "action", "coder"
    if text.startswith("The composer holds an unsent draft"):
        return "product", "coder"
    if text.startswith("Tool ") and "on screen" in text:
        return "product", "both"
    if text.startswith("Tool ") and "log only" in text:
        return "perception", "harness"
    if text.startswith("The interface contained"):
        return "product", "coder"
    if text.startswith("The driver and the screen disagreed"):
        return "action", "coder"
    if text.startswith("The person stopped because") and "goal_met" not in text:
        return "product", "both"
    if text.startswith("The reply says it wrote"):
        return "product", "harness"
    if text.startswith("The person noted:") or text.startswith("Interview,"):
        return "perception", "coder"
    if text.startswith("The reply was still being written"):
        return "clock", "coder"
    return "", ""


def _false_cutoff(text, record):
    """Return True when a cut-off claim was made while the reply was still streaming."""
    lowered = text.lower()
    claimed = "cut off" in lowered or "cort" in lowered or "truncated" in lowered or "mid-sentence" in lowered
    if not claimed:
        return False
    if (record or {}).get("reply_streaming"):
        return True
    for action in (record or {}).get("actions") or []:
        if action.get("reply_streaming") and action.get("action") == "note":
            return True
    marker = "[clipped by the playtest:"
    for trace in (record or {}).get("persona_turns") or []:
        observation = (trace or {}).get("observation") or {}
        blob = json.dumps(observation)
        if marker in blob:
            return True
    return False


def _pin(text, actions):
    """Return the step index and screenshot name this sentence rests on."""
    for index, action in enumerate(actions, start=1):
        note = str(action.get("text") or "")
        impression = str(action.get("impression") or "")
        if note and note[:40] in text:
            return index, "steps/%03d.svg" % index
        if impression and impression[:40] in text:
            return index, "steps/%03d.svg" % index
        if action.get("dead_end") and "left the screen unchanged" in text:
            match = str(action.get("match") or action.get("key") or "")
            if match and match in text:
                return index, "steps/%03d.svg" % index
    if actions:
        return len(actions), "steps/%03d.svg" % len(actions)
    return 0, "steps/000.svg"


def append_findings(path, rows):
    """Append findings to a JSONL ledger."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def write_insights(batch_dir, writer_fn=None):
    """Write ``insights.md`` from ``findings.jsonl`` and return the path.

    The deterministic note groups findings by surface and pins each one to
    its scenario, step, and screenshot. A writer, when given, is asked to
    do the same in prose. A writer that returns nothing leaves the
    deterministic note.
    """
    ledger = os.path.join(batch_dir, "findings.jsonl")
    rows = []
    if os.path.isfile(ledger):
        with open(ledger, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    rows.append(json.loads(line))
    text = _deterministic(rows)
    if writer_fn is not None and rows:
        prompt = (
            "Write a morning note from these playtest findings. Group them by surface. "
            "Pin every claim to a scenario id, a step, and a screenshot. Do not grade. "
            "Do not invent a finding. Put bugs and regressions first, then better ways.\n\n"
            + text
        )
        written = str(writer_fn(prompt) or "").strip()
        if written and "score" not in written.lower():
            text = written
    path = os.path.join(batch_dir, "insights.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text.rstrip() + "\n")
    return path


def _deterministic(rows):
    """Group findings by surface, each pinned to its scenario, step, and screenshot."""
    lines = ["# Insights", ""]
    if not rows:
        lines.append("No finding was recorded for this batch.")
        return "\n".join(lines)
    by_surface = {}
    for row in rows:
        by_surface.setdefault(row.get("surface") or "composer", []).append(row)
    for surface in sorted(by_surface):
        lines.append("## %s" % surface)
        lines.append("")
        for row in by_surface[surface]:
            lines.append(
                "- %s step %s (%s, %s, %s): %s"
                % (
                    row.get("scenario"),
                    row.get("step"),
                    row.get("fact") or "note",
                    row.get("side"),
                    row.get("screenshot") or "",
                    row.get("text"),
                )
            )
            if row.get("seen_on_screen") is False:
                lines[-1] = lines[-1] + " (these words were not on any saved screen)"
        lines.append("")
    return "\n".join(lines)
