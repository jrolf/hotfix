"""Draft: cold clones write strategies and no code; a judge ranks them."""

from hotfix_harness.plays.common import emit_play, play_on
from hotfix_harness.plays.runner import PlayRunner


def run_draft(task, n, write_strategy, judge, emit=None, policy=None):
    """Run one draft play.

    ``write_strategy(index)`` returns a strategy string. ``judge(strategies)``
    returns the winning strategy.
    """
    if policy is not None and not play_on(policy, "draft"):
        return {"ok": False, "reason": "draft is off"}
    count = max(1, int(n or 1))
    branches = []
    for index in range(count):
        branches.append({
            "name": "draft-%d" % (index + 1),
            "run": (lambda i: (lambda: {"ok": True, "strategy": write_strategy(i)}))(index),
        })
    runner = PlayRunner("draft", branches, quorum=count, emit=None, selector="judge")
    result = runner.run()
    strategies = [row.get("strategy") or "" for row in result["results"].values()]
    winner = judge(strategies) if strategies else ""
    event = emit_play(emit, "draft", count, count, "judge", winner)
    return {"ok": True, "strategies": strategies, "winner": winner, "event": event}
