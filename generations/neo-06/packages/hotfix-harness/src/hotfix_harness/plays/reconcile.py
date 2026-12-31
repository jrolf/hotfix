"""Reconcile the primary with any independent attempts.

Agreement keeps the primary. Disagreement asks a blind referee. A tie, an
unsure verdict, or a failed referee keeps the primary.
"""

import os
import random
import re
import tempfile

from hotfix_harness.neo.agent import new_agent, run_agent
from hotfix_harness.plays.branch import start_attempt, tokens_allow, wait_for_attempts
from hotfix_harness.plays.doubt import doubt_now
from hotfix_harness.plays.isolate import apply_winner


DIFF_CHARS = 12000
PLAIN_PROMPT = (
    "You compare two finished code changes for the same task. "
    "You may read and run commands in each candidate folder. "
    "Do not edit any file. "
    "End with a line VERDICT: <letter or unsure> and a line REASON: <one sentence>."
)


def finish(session, rt, state, result):
    """Reconcile attempts and return the final turn result."""
    if not state or not state.get("enabled"):
        return result
    wait_for_attempts(session, state)
    primary = _primary_candidate(session, rt, result)
    attempts = []
    for record in state.get("attempts") or []:
        job = session.jobs.get(record.get("job_id") or "") or {}
        if job.get("status") in ("stopped", "cancelled"):
            continue
        changed = record.get("changed") or []
        if not changed:
            continue
        attempts.append(_attempt_candidate(record))
    candidates = []
    if primary["changed"]:
        candidates.append(primary)
    candidates.extend(attempts)
    kept = primary
    agreed = False
    referee = None
    if not primary["changed"] and attempts:
        kept = attempts[0]
    elif len(candidates) <= 1:
        kept = primary
    elif _all_agree(candidates):
        agreed = True
        kept = primary
    else:
        referee = run_referee(session, rt, state.get("request") or "", candidates)
        verdict = str((referee or {}).get("verdict") or "unsure").strip()
        if verdict.lower() == "unsure" or not verdict:
            policy = rt.get("policy") or {}
            if int(policy.get("branch_max_attempts") or 1) >= 3 and tokens_allow(session, rt, policy.get("branch_min_token_fraction")):
                start_attempt(session, rt, state, "the referee was unsure")
                wait_for_attempts(session, state)
                extra = []
                for record in state.get("attempts") or []:
                    if record.get("changed"):
                        extra.append(_attempt_candidate(record))
                candidates = ([primary] if primary["changed"] else []) + extra
                if len(candidates) > 1 and not _all_agree(candidates):
                    referee = run_referee(session, rt, state.get("request") or "", candidates)
                    verdict = str((referee or {}).get("verdict") or "unsure").strip()
        kept = _choose(primary, candidates, referee)
    if kept is not primary and kept.get("changed"):
        checkpoint = (rt.get("checkpoint") or session.extras.get("checkpoint"))
        if checkpoint is not None:
            checkpoint("adopt")
        apply_winner(session.cwd, kept["changed"], source_cwd=kept.get("folder"))
        result = dict(result)
        result["reply"] = kept.get("reply") or result.get("reply")
        result["changed_files"] = [item["path"] for item in kept["changed"]]
    _save_losers(session, candidates, kept)
    for record in state.get("attempts") or []:
        box = record.get("box")
        if box is not None:
            box.close()
    reply = str(result.get("reply") or "")
    if state.get("started"):
        reply = reply.rstrip() + "\n\n" + _note(state, agreed, kept, referee)
        result = dict(result)
        result["reply"] = reply
    value, _reasons = doubt_now(state.get("doubt") or {}, (rt.get("policy") or {}).get("doubt_weights") or {})
    session._emit({
        "type": "hotfix_play",
        "play": "reconcile",
        "attempts": [_attempt_summary(record) for record in state.get("attempts") or []],
        "agreed": agreed,
        "referee": referee,
        "kept": kept.get("attempt") or 1,
        "primary_kept": kept is primary or kept.get("attempt") == 1,
    })
    result = dict(result)
    result["attempts"] = len(state.get("attempts") or [])
    result["kept_attempt"] = kept.get("attempt") or 1
    result["doubt_at_close"] = value
    _add_attempt_totals(rt, state)
    return result


def same_change(left, right):
    """Return True when two change sets touch the same paths with the same folded content."""
    left_map = _content_map(left)
    right_map = _content_map(right)
    if set(left_map) != set(right_map):
        return False
    for path in left_map:
        if _fold(left_map[path]) != _fold(right_map[path]):
            return False
    return True


def run_referee(session, rt, request, candidates):
    """Ask a blind referee to pick a letter, or return a failed verdict."""
    letters = ["A", "B", "C", "D"]
    order = list(candidates)
    random.Random(session.session_id).shuffle(order)
    assigned = []
    scratch = tempfile.mkdtemp(prefix="neo-referee-")
    parts = ["TASK\n%s\n" % request]
    for index, candidate in enumerate(order):
        letter = letters[index]
        folder = candidate.get("folder") or session.cwd
        assigned.append((letter, candidate))
        parts.append("CANDIDATE %s\nFOLDER %s\n%s\n" % (letter, folder, _diff_text(candidate)[:DIFF_CHARS]))
    prompt = "\n".join(parts) + "\nWhich better satisfies the request? Reply with VERDICT and REASON."
    policy = dict(rt.get("policy") or {})
    policy["max_steps"] = int(policy.get("referee_max_steps") or 12)
    policy["require_change"] = False
    policy["land_write"] = False
    agent = new_agent("referee", "owner", PLAIN_PROMPT, session.cancel_event, force_clones=False)
    agent["messages"].append({"role": "user", "content": prompt})
    referee_rt = session._runtime(PLAIN_PROMPT)
    referee_rt["policy"] = policy
    referee_rt["tool_ctx"] = dict(rt["tool_ctx"])
    referee_rt["tool_ctx"]["cwd"] = scratch
    referee_rt["tool_ctx"]["policy"] = policy
    referee_rt["tool_ctx"]["changed"] = set()
    referee_rt["totals"] = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "cost_usd": 0.0}
    referee_rt.pop("after_step", None)
    referee_rt.pop("before_reply", None)
    result = run_agent(agent, referee_rt, int(policy.get("referee_max_steps") or 12))
    verdict, reason = _parse_verdict(result.get("reply") or "")
    chosen = None
    for letter, candidate in assigned:
        if letter == verdict:
            chosen = candidate
            break
    totals = referee_rt.get("totals") or {}
    tokens = int(totals.get("prompt_tokens") or 0) + int(totals.get("completion_tokens") or 0)
    rt.setdefault("referee_totals", totals)
    return {
        "verdict": verdict or "unsure",
        "reason": reason,
        "steps": result.get("steps") or 0,
        "tokens": tokens,
        "chosen_attempt": None if chosen is None else chosen.get("attempt"),
        "letters": {letter: candidate.get("attempt") for letter, candidate in assigned},
    }


def _choose(primary, candidates, referee):
    """Return the kept candidate. Primary stands on unsure, tie, or failure."""
    if not referee:
        return primary
    chosen_attempt = referee.get("chosen_attempt")
    if chosen_attempt in (None, 1):
        return primary
    for candidate in candidates:
        if candidate.get("attempt") == chosen_attempt:
            return candidate
    return primary


def _read_changed(cwd, label):
    """Return the current bytes of ``label``, or ``None`` when it is gone or oversized."""
    from hotfix_harness.neo.workspace_cache import CACHE_FILE_BYTES

    full = os.path.join(cwd, label)
    if not os.path.isfile(full):
        return None
    try:
        size = os.path.getsize(full)
    except OSError:
        return None
    if size >= CACHE_FILE_BYTES:
        return None
    try:
        with open(full, "rb") as handle:
            return handle.read()
    except OSError:
        return None


def _primary_candidate(session, rt, result):
    """Return the primary's change set against the turn-start snapshot.

    Only files the turn recorded as changed are read. A missing cache is
    not a failure: those files are read from the live workspace.
    """
    state = rt.get("branch_state") or {}
    snapshot = state.get("snapshot") or {}
    labels = list((rt.get("tool_ctx") or {}).get("changed") or [])
    if not labels:
        labels = list(snapshot)
    changed = []
    for label in sorted(set(labels)):
        before = snapshot.get(label)
        after = _read_changed(session.cwd, label)
        if before == after:
            continue
        changed.append({"path": label, "before": before, "after": after})
    return {
        "attempt": 1,
        "changed": changed,
        "reply": (result or {}).get("reply") or "",
        "folder": session.cwd,
    }


def _attempt_candidate(record):
    """Return one attempt as a reconcile candidate."""
    box = record.get("box")
    return {
        "attempt": record.get("attempt"),
        "changed": record.get("changed") or [],
        "reply": record.get("reply") or "",
        "folder": box.cwd if box is not None else "",
    }


def _all_agree(candidates):
    """Return True when every candidate made the same change."""
    if len(candidates) < 2:
        return True
    first = candidates[0]["changed"]
    for candidate in candidates[1:]:
        if not same_change(first, candidate["changed"]):
            return False
    return True


def _content_map(changed):
    """Return ``{path: after bytes}`` for a change set."""
    found = {}
    for item in changed or []:
        found[item["path"]] = item.get("after")
    return found


def _fold(data):
    """Return whitespace-folded text for agreement tests."""
    if data is None:
        return None
    text = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else str(data)
    return re.sub(r"\s+", " ", text).strip()


def _diff_text(candidate):
    """Return a short unified-looking diff for one candidate."""
    lines = []
    for item in candidate.get("changed") or []:
        lines.append("PATH %s" % item["path"])
        after = item.get("after")
        if after is None:
            lines.append("DELETED")
        else:
            text = after.decode("utf-8", "replace") if isinstance(after, (bytes, bytearray)) else str(after)
            lines.append(text)
    return "\n".join(lines)


def _parse_verdict(text):
    """Return ``(verdict, reason)`` from the referee reply."""
    verdict = ""
    reason = ""
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if stripped.upper().startswith("VERDICT:"):
            verdict = stripped.split(":", 1)[1].strip()
        if stripped.upper().startswith("REASON:"):
            reason = stripped.split(":", 1)[1].strip()
    if verdict.lower() in ("a", "b", "c", "d"):
        verdict = verdict.upper()
    elif verdict.lower() == "unsure":
        verdict = "unsure"
    else:
        verdict = "unsure" if not verdict else "unsure"
        if not reason:
            reason = "the referee answer could not be read"
    return verdict, reason


def _save_losers(session, candidates, kept):
    """Write each candidate that was not kept as a patch in the session folder."""
    folder = getattr(session, "session_dir", None) or os.path.join(tempfile.gettempdir(), "neo-attempts", str(session.session_id))
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        folder = tempfile.gettempdir()
    for candidate in candidates:
        if candidate is kept or candidate.get("attempt") == kept.get("attempt"):
            continue
        path = os.path.join(folder, "attempt-%s.patch" % candidate.get("attempt"))
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(_diff_text(candidate))
        except OSError:
            continue


def _note(state, agreed, kept, referee):
    """Return the short reply paragraph that reports the reconcile outcome."""
    reasons = (state.get("doubt") or {}).get("reasons") or []
    why = reasons[0] if reasons else "the work showed trouble"
    if agreed:
        outcome = "The attempts agreed, so the first approach stands."
    elif kept.get("attempt") == 1:
        outcome = "The first approach stands."
    else:
        outcome = "The second approach was kept."
    extra = ""
    if referee and referee.get("reason"):
        extra = " " + str(referee.get("reason"))
    return "A second approach ran because %s. %s%s" % (why, outcome, extra)


def _attempt_summary(record):
    """Return the reconcile event row for one attempt."""
    changed = [item.get("path") for item in record.get("changed") or []]
    return {
        "attempt": record.get("attempt"),
        "stop_reason": record.get("stop_reason") or "",
        "steps": record.get("steps") or 0,
        "tokens": record.get("tokens") or 0,
        "seconds": record.get("seconds") or 0.0,
        "changed_files": changed,
    }


def _add_attempt_totals(rt, state):
    """Add attempt and referee tokens into the primary totals for the close event."""
    totals = rt.setdefault("totals", {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "calls": 0})
    for record in state.get("attempts") or []:
        attempt_rt = record.get("rt") or {}
        at = attempt_rt.get("totals") or {}
        totals["prompt_tokens"] = int(totals.get("prompt_tokens") or 0) + int(at.get("prompt_tokens") or 0)
        totals["completion_tokens"] = int(totals.get("completion_tokens") or 0) + int(at.get("completion_tokens") or 0)
        totals["calls"] = int(totals.get("calls") or 0) + int(at.get("calls") or 0)
    referee = rt.get("referee_totals") or {}
    totals["prompt_tokens"] = int(totals.get("prompt_tokens") or 0) + int(referee.get("prompt_tokens") or 0)
    totals["completion_tokens"] = int(totals.get("completion_tokens") or 0) + int(referee.get("completion_tokens") or 0)
    totals["calls"] = int(totals.get("calls") or 0) + int(referee.get("calls") or 0)
