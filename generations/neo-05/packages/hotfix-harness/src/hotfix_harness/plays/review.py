"""Review: a cold reviewer sees the task and the diff only.

Authority starts in shadow: the play records what it would have said and
changes nothing.
"""

from hotfix_harness.plays.common import emit_play, play_on


def run_review(task, diff, review, emit=None, policy=None):
    """Run one review play. ``review(task, diff)`` returns a note string."""
    if policy is not None and not play_on(policy, "review"):
        return {"ok": False, "reason": "review is off"}
    note = review(task, diff)
    authority = (policy or {}).get("assurance_authority") or "shadow"
    event = emit_play(emit, "review", 1, 1, "cold_review", "shadow" if authority == "shadow" else "notice")
    return {
        "ok": True,
        "authority": authority,
        "note": note,
        "changed": False,
        "event": event,
    }
