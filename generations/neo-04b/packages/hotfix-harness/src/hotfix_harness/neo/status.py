"""The deterministic status render: what the session is doing right now, with no model call."""

import time

from hotfix_harness.neo.tools import describe_job


def render_status(state):
    """Return a multi-line status report from a plain state dict.

    ``state`` keys: ``running`` (bool), ``turn_started_s`` (wall clock or None),
    ``steps`` (owner steps this turn), ``totals`` (usage dict), ``jobs`` (job
    dicts), ``changed`` (changed path labels), ``mode``.

    Example::

        >>> text = render_status({"running": False, "turn_started_s": None, "steps": 0,
        ...     "totals": {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0},
        ...     "jobs": [], "changed": [], "mode": "coder"})
        >>> text.splitlines()[0]
        'Idle (mode coder).'
    """
    lines = []
    if state["running"] and state.get("turn_started_s"):
        elapsed = time.time() - state["turn_started_s"]
        lines.append("Working for %ds, %d steps so far (mode %s)." % (elapsed, state["steps"], state["mode"]))
    else:
        lines.append("Idle (mode %s)." % state["mode"])
    totals = state["totals"]
    tokens = int(totals.get("prompt_tokens") or 0) + int(totals.get("completion_tokens") or 0)
    lines.append("Session usage: %d model calls, %d tokens, $%.4f." % (int(totals.get("calls") or 0), tokens, float(totals.get("cost_usd") or 0.0)))
    live = [job for job in state["jobs"] if job["status"] == "running"]
    if live:
        lines.append("Running jobs:")
        for job in live:
            lines.append("  " + describe_job(job))
    else:
        lines.append("No running jobs.")
    recent = [job for job in state["jobs"] if job["status"] != "running"][-5:]
    if recent:
        lines.append("Recent jobs:")
        for job in recent:
            lines.append("  " + describe_job(job))
    if state["changed"]:
        lines.append("Changed this turn: %s" % ", ".join(sorted(state["changed"])))
    return "\n".join(lines)


def running_summary(state):
    """Return a one-line summary for a footer, or ``""`` when idle with no jobs."""
    live = [job for job in state["jobs"] if job["status"] == "running"]
    if not state["running"] and not live:
        return ""
    parts = []
    if state["running"]:
        parts.append("step %d" % state["steps"])
    if live:
        parts.append("%d job%s running" % (len(live), "" if len(live) == 1 else "s"))
    return ", ".join(parts)
