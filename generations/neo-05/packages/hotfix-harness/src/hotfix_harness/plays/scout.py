"""Scout: read-only cold clones explore different parts of the task.

The owner receives one merged findings brief. The real workspace is not
written.
"""

from hotfix_harness.plays.common import emit_play, play_on
from hotfix_harness.plays.runner import PlayRunner


def run_scout(task, parts, explore, emit=None, policy=None):
    """Run one scout play.

    ``parts`` is a list of area names. ``explore(part)`` returns a findings
    string. The play is refused when the switch is off.
    """
    if policy is not None and not play_on(policy, "scout"):
        return {"ok": False, "reason": "scout is off"}
    branches = []
    for index, part in enumerate(parts or ["workspace"]):
        branches.append({
            "name": "scout-%d" % (index + 1),
            "run": (lambda chosen: (lambda: {"ok": True, "part": chosen, "findings": explore(chosen)}))(part),
        })
    runner = PlayRunner("scout", branches, quorum=len(branches) or 1, emit=None, selector="merge")
    result = runner.run()
    findings = []
    for name, row in result["results"].items():
        findings.append("%s: %s" % (row.get("part") or name, row.get("findings") or ""))
    brief = "Scout brief for: %s\n%s" % (task, "\n".join(findings))
    event = emit_play(emit, "scout", len(branches), len(branches) or 1, "merge", "brief")
    return {"ok": True, "brief": brief, "event": event}
