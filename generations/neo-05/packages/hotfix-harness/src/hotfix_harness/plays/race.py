"""Race: several complete attempts in isolated copies; a selector keeps one.

The real workspace is unchanged until a winner is applied.
"""

from hotfix_harness.plays.common import emit_play, play_on
from hotfix_harness.plays.isolate import IsolatedCopy, apply_winner
from hotfix_harness.plays.runner import PlayRunner


def _visible_winner(attempts):
    """Pick the first attempt whose visible check passed, else None."""
    for attempt in attempts:
        if attempt.get("visible") is True:
            return attempt
    return None


def run_race(workspace, attempts, emit=None, policy=None, selector="visible_check"):
    """Run one race.

    ``attempts`` is a list of ``{"name", "work"}`` where ``work(cwd)`` edits
    the isolated copy and returns ``{"visible": bool}``.
    """
    if policy is not None and not play_on(policy, "race"):
        return {"ok": False, "reason": "race is off"}
    copies = []
    branches = []
    for attempt in attempts:
        copy = IsolatedCopy(workspace, attempt["name"])
        copies.append(copy)

        def _run(chosen=attempt, box=copy):
            outcome = chosen["work"](box.cwd) or {}
            return {
                "ok": True,
                "name": chosen["name"],
                "visible": bool(outcome.get("visible")),
                "changed": box.finish(),
            }

        branches.append({"name": attempt["name"], "run": _run})
    quorum = max(1, len(branches) - 1) if len(branches) > 1 else 1
    runner = PlayRunner("race", branches, quorum=quorum, emit=None, selector=selector)
    result = runner.run()
    finished = list(result["results"].values())
    winner = _visible_winner(finished)
    if winner is None and finished:
        winner = finished[0]
    if winner and winner.get("changed"):
        apply_winner(workspace, winner["changed"])
    for copy in copies:
        copy.close()
    event = emit_play(
        emit,
        "race",
        len(branches),
        quorum,
        selector,
        (winner or {}).get("name") or "",
    )
    return {"ok": True, "winner": winner, "event": event, "stopped": result["stopped"]}
