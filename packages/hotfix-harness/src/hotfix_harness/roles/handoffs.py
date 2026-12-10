"""V5d stage handoffs, verification ladder, and session ledger.

A handoff is the only upward message a stage is required to leave behind.
The model may omit fields. The harness fills them from the verdict it already
has, so a 35B specialist cannot drop the seam by forgetting a key.

The verification ladder names how strong the evidence is. ``verifier_blocked``
means the check did not run. It is not a failed patch and it is not a pass.

The session ledger is an append-only JSONL file. Later stages and later turns
read it instead of inheriting another agent's working context.
"""

import json
import os
import time


LADDER = (
    "behavior_verified",
    "targeted_test_verified",
    "deterministic_only",
    "verifier_blocked",
    "verifier_failed",
    "inconclusive",
)

HANDOFF_STATUSES = ("success", "partial", "blocked", "error", "completed", "passed", "failed")


def _as_list(value):
    """Return a short list of non-empty strings."""
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            text = str(item).strip()
            if text:
                out.append(text)
        return out
    text = str(value).strip()
    return [text] if text else []


def normalize_status(raw_status):
    """Map legacy verdict statuses onto the handoff status set."""
    status = str(raw_status or "").strip().lower()
    if status in ("completed", "passed", "success"):
        return "success"
    if status in ("failed", "error"):
        return "error"
    if status in ("blocked", "partial"):
        return status
    if status == "inconclusive":
        return "blocked"
    return "partial"


def infer_verification_level(outcome=None, t1_result=None, acceptance_probe=None, env_blocked=False):
    """Choose one ladder value from critic, tier-1, and probe facts.

    The harness owns this choice. A model-supplied level is not trusted when
    the surrounding facts contradict it.
    """
    outcome = outcome or {}
    if env_blocked or outcome.get("env_blocked"):
        return "verifier_blocked"
    if outcome.get("inconclusive"):
        return "inconclusive"
    probe = acceptance_probe if isinstance(acceptance_probe, dict) else None
    if probe and probe.get("blocked") and not probe.get("ran"):
        return "verifier_blocked"
    if not outcome.get("passed"):
        return "verifier_failed"
    if probe and probe.get("ran") and probe.get("passed"):
        return "behavior_verified"
    t1 = t1_result if isinstance(t1_result, dict) else {}
    if int(t1.get("passing_checks") or 0) > 0:
        return "targeted_test_verified"
    return "deterministic_only"


def enrich_handoff(verdict, stage="", verification_level=""):
    """Copy a specialist verdict into the rich handoff shape without dropping old keys.

    Existing callers still read ``summary``, ``artifacts_written``, and
    ``recommended_next``. New callers read the handoff fields.
    """
    data = dict(verdict or {})
    status = normalize_status(data.get("handoff_status") or data.get("status"))
    summary = str(data.get("summary") or "").strip()
    changed = _as_list(data.get("what_changed_or_found"))
    if not changed and summary:
        changed = [summary[:400]]
    notes = str(data.get("notes_concerns_deviations") or "").strip()
    if not notes:
        uncertainties = _as_list(data.get("uncertainties"))
        notes = "; ".join(uncertainties)[:800] if uncertainties else "(none)"
    follow_ups = _as_list(data.get("suggested_follow_ups"))
    recommended = str(data.get("recommended_next") or "").strip()
    if recommended and recommended not in follow_ups:
        follow_ups.insert(0, recommended)
    level = str(verification_level or data.get("verification_level") or "").strip()
    if level not in LADDER:
        level = ""
    data["handoff_status"] = status
    data["what_changed_or_found"] = changed[:8]
    data["notes_concerns_deviations"] = notes[:800]
    data["brief_feedback"] = str(data.get("brief_feedback") or "").strip()[:400]
    data["suggested_follow_ups"] = follow_ups[:6]
    if level:
        data["verification_level"] = level
    if stage:
        data["stage"] = str(stage)
    return data


def format_handoff_for_prompt(handoff):
    """Render a prior handoff as a short contract section for the next stage."""
    data = enrich_handoff(handoff)
    lines = [
        "## Prior stage handoff",
        "Status: %s" % data.get("handoff_status", "partial"),
    ]
    if data.get("verification_level"):
        lines.append("Verification: %s" % data["verification_level"])
    for bullet in data.get("what_changed_or_found") or []:
        lines.append("- %s" % bullet)
    notes = data.get("notes_concerns_deviations") or "(none)"
    lines.append("Notes: %s" % notes)
    feedback = data.get("brief_feedback") or ""
    if feedback:
        lines.append("Brief feedback: %s" % feedback)
    for item in data.get("suggested_follow_ups") or []:
        lines.append("Follow-up: %s" % item)
    return "\n".join(lines)


def synthesize_failure_handoff(stage, mode, summary, last_tool="", duration_s=0):
    """Build a handoff when a stage dies or finishes without a parseable verdict.

    ``mode`` is one of ``cap-hit``, ``oom``, ``tool-error``, ``no-handoff``,
    or ``unknown``. The planner (here, the harness loop) reads this instead of
    silence.
    """
    mode_name = str(mode or "unknown").strip() or "unknown"
    if mode_name not in ("cap-hit", "oom", "tool-error", "no-handoff", "unknown"):
        mode_name = "unknown"
    suggestion = "Retry the stage with a narrower scope."
    if mode_name == "tool-error":
        suggestion = "Retry the stage; do not treat the missing verdict as a pass."
    elif mode_name == "oom":
        suggestion = "Retry with a smaller command or a tighter file set."
    elif mode_name == "no-handoff":
        suggestion = "Read the raw final message and decide whether to retry."
    return enrich_handoff(
        {
            "status": "error",
            "summary": str(summary or "Stage ended without a handoff.")[:800],
            "evidence": ["failure_mode=%s" % mode_name, "last_tool=%s" % (last_tool or "(unknown)")],
            "notes_concerns_deviations": "Synthetic failure handoff. Duration %.1fs." % float(duration_s or 0),
            "suggested_follow_ups": [suggestion],
            "verification_level": "inconclusive",
        },
        stage=stage,
        verification_level="inconclusive",
    )


SCOUT_CLOSE_SCHEMA = {
    "type": "object",
    "required": ["status", "summary"],
    "properties": {
        "status": {"type": "string"},
        "summary": {"type": "string"},
        "spans": {"type": "array", "items": {"type": "object"}},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "test_command": {"type": "string"},
        "artifacts_written": {"type": "array", "items": {"type": "string"}},
        "uncertainties": {"type": "array", "items": {"type": "string"}},
    },
}

VERIFIER_CLOSE_SCHEMA = {
    "type": "object",
    "properties": {
        "passed": {"type": "boolean"},
        "reason": {"type": "string"},
        "next_action": {"type": "string"},
        "status": {"type": "string"},
        "summary": {"type": "string"},
    },
}

HANDOFF_CLOSE_SCHEMA = {
    "type": "object",
    "required": ["status", "summary"],
    "properties": {
        "status": {"type": "string"},
        "summary": {"type": "string"},
        "what_changed_or_found": {"type": "array", "items": {"type": "string"}},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "verification_level": {"type": "string"},
        "notes_concerns_deviations": {"type": "string"},
        "brief_feedback": {"type": "string"},
        "suggested_follow_ups": {"type": "array", "items": {"type": "string"}},
        "artifacts_written": {"type": "array", "items": {"type": "string"}},
        "uncertainties": {"type": "array", "items": {"type": "string"}},
    },
}


def closing_schema(role):
    """Return the ``THOUGHT`` output schema for this specialist's closing judgment."""
    name = str(role or "")
    if name == "scout":
        return SCOUT_CLOSE_SCHEMA
    if name == "verifier":
        return VERIFIER_CLOSE_SCHEMA
    return HANDOFF_CLOSE_SCHEMA


def handoff_dir(cwd, scratch_root=""):
    """Return the directory that holds handoff files for this trial or session."""
    if scratch_root:
        folder = os.path.join(os.path.abspath(scratch_root), "handoffs")
    else:
        folder = os.path.join(os.path.abspath(cwd or "."), ".hotfix", "handoffs")
    os.makedirs(folder, exist_ok=True)
    return folder


def persist_handoff(handoff, cwd, scratch_root="", stage="stage"):
    """Write one handoff JSON file and append it to the session ledger.

    Returns the absolute path of the JSON file.
    """
    folder = handoff_dir(cwd, scratch_root=scratch_root)
    safe_stage = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(stage or "stage"))
    stamp = int(time.time() * 1000)
    path = os.path.join(folder, "%s-%d.json" % (safe_stage or "stage", stamp))
    body = enrich_handoff(handoff, stage=stage)
    body["recorded_at"] = stamp
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(body, handle, indent=2, sort_keys=True)
        handle.write("\n")
    ledger_path = os.path.join(folder, "ledger.jsonl")
    with open(ledger_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(body, sort_keys=True) + "\n")
    return path


def load_ledger(cwd, scratch_root="", limit=12):
    """Return the newest handoff dicts from the session ledger."""
    folder = handoff_dir(cwd, scratch_root=scratch_root)
    ledger_path = os.path.join(folder, "ledger.jsonl")
    if not os.path.isfile(ledger_path):
        return []
    rows = []
    with open(ledger_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    if limit and len(rows) > int(limit):
        return rows[-int(limit):]
    return rows


def rewrite_scratchpad(cwd, scratch_root="", keep=8):
    """Rewrite ``.hotfix/scratchpad.md`` from the latest handoffs.

    Interactive sessions use this so a long run does not grow an append-only
    note that the next turn must re-read in full. Eval profiles should not
    call this; the ledger file is enough and the prefix cache stays stable.
    """
    rows = load_ledger(cwd, scratch_root=scratch_root, limit=keep)
    lines = ["# Session scratchpad", ""]
    if not rows:
        lines.append("No stage handoffs yet.")
    for row in rows:
        stage = row.get("stage") or "stage"
        status = row.get("handoff_status") or row.get("status") or "partial"
        summary = ""
        changed = row.get("what_changed_or_found") or []
        if changed:
            summary = changed[0]
        else:
            summary = str(row.get("summary") or "")
        lines.append("- %s (%s): %s" % (stage, status, summary[:240]))
    folder = os.path.join(os.path.abspath(cwd or "."), ".hotfix")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "scratchpad.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return path


def spill_long_text(text, dest_dir, stem="observation", limit_chars=8000):
    """Write an oversized tool result to ``dest_dir`` and return a short pointer.

    The MMU shaper already spills observations that enter Zone 3. This helper
    is for callers that hold a raw string and need the same file-as-context
    behavior without going through the shaper.
    """
    raw = str(text or "")
    if len(raw) <= int(limit_chars):
        return raw
    os.makedirs(dest_dir, exist_ok=True)
    path = os.path.join(dest_dir, "%s.txt" % stem)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(raw)
    tail = raw[-400:]
    return (
        "Long result spilled to %s (%d chars). "
        "Read it with read_slice on that path. Tail:\n%s"
        % (path, len(raw), tail)
    )


def acceptance_author_enabled(cfg, eval_enforced_fn):
    """Return whether the blind acceptance author should run.

    Outside eval the author is on unless ``disable_acceptance_author`` is set.
    Under eval enforcement it stays off unless the caller set
    ``enable_acceptance_author`` or ``enable_acceptance_author_eval``.
    """
    cfg = cfg or {}
    if bool(cfg.get("disable_acceptance_author")):
        return False
    if bool(cfg.get("enable_acceptance_author")) or bool(cfg.get("enable_acceptance_author_eval")):
        return True
    if eval_enforced_fn(cfg):
        return False
    return True


def verify_recipe_from_test_command(test_command):
    """Build a short verify recipe from a scout-discovered test command."""
    cmd = str(test_command or "").strip()
    if not cmd:
        return ""
    return (
        "Setup: use the workspace root as the working directory.\n"
        "Automated: %s\n"
        "Manual: if the command cannot run, report verifier_blocked and the error.\n"
        "Gotchas: do not change baseline tests; keep scratch probes out of the workspace."
        % cmd
    )
