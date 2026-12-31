"""The eval frame of this generation matches NEO-03A except for listed vocabulary.

``eval_frame_neo_03a.json`` was rendered from the frozen ``neo-03a`` folder by
``scripts/render_eval_frame.py``. This working folder keeps that frame, except
that the owner prompt and the ``delegate`` description now say "in parallel"
instead of the retired technical word "wave". Those two parts are listed in
``GENERATION.json`` ``eval_frame_changes``. Any other drift fails here.
``scripts/check_manifest.py`` repeats the comparison against the parent folder
itself at release and freeze time.
"""

import json
import os
import tempfile
import unittest

from hotfix_harness.neo.agent import new_agent
from hotfix_harness.neo.context import build_system_prefix
from hotfix_harness.neo.policy import policy_for
from hotfix_harness.neo.tools import tool_schemas


GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval_frame_neo_03a.json")


def render_here():
    """Return this package's eval frame in the same shape as the golden file."""
    root = tempfile.mkdtemp()
    with open(os.path.join(root, "AGENTS.md"), "w", encoding="utf-8") as handle:
        handle.write("agents rule\n" + "x" * 7000)
    with open(os.path.join(root, "CLAUDE.md"), "w", encoding="utf-8") as handle:
        handle.write("claude rule\n")
    policy = policy_for({"profile": "eval", "neo_profile": "neo-06"})
    prefix = build_system_prefix(root, frame=policy["frame"]).replace(root, "<workspace>")
    lines = [line for line in prefix.splitlines() if not line.startswith("- Date: ")]
    owner = new_agent("owner", "owner", prefix)
    owner["frame"] = policy["frame"]
    return {
        "system_prefix": "\n".join(lines),
        "tools": tool_schemas(owner),
        "clone_rule": policy["clones_at_reply"],
    }


def _vocab(text):
    """Return ``text`` with the retired technical wave phrases rewritten."""
    return (
        str(text)
        .replace("together in one " + "wave", "together in parallel")
        .replace("all together in one " + "wave", "all together in parallel")
    )


class EvalParityTests(unittest.TestCase):
    """A scored session of this generation sends the model the NEO-03A request, after the vocabulary rewrite."""

    def test_eval_frame_matches_neo_03a(self):
        policy = policy_for({"profile": "eval", "neo_profile": "neo-06"})
        if policy.get("frame") != "classic":
            self.skipTest("only the base classic eval frame is compared with NEO-03A")
        with open(GOLDEN, "r", encoding="utf-8") as handle:
            golden = json.load(handle)
        frame = render_here()
        self.assertEqual(frame["system_prefix"], _vocab(golden["system_prefix"]))
        golden_tools = json.loads(_vocab(json.dumps(golden["tools"])))
        self.assertEqual(frame["tools"], golden_tools)
        self.assertEqual(frame["clone_rule"], golden["clone_rule"])


if __name__ == "__main__":
    unittest.main()
