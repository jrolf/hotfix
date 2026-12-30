"""The eval frame: what a scored session is given, pinned so nothing leaks into it unnoticed.

NEO-04B shows eval the NEO-03A request bytes (the classic frame) and keeps the
NEO-04A bytes for interactive sessions (the delegate-first frame).
"""

import os
import tempfile
import unittest

from hotfix_harness.neo.agent import new_agent
from hotfix_harness.neo.context import load_prompt
from hotfix_harness.neo.policy import policy_for
from hotfix_harness.neo.tools import tool_schemas
from hotfix_harness.session_factory import build_session


CLASSIC_TOOLS = ["read", "search", "edit", "write", "shell", "job", "delegate"]
INTERACTIVE_TOOLS = ["delegate", "shell", "job", "file_read", "file_search", "file_edit", "file_write"]


class EvalFrameTests(unittest.TestCase):
    """An eval session gets the kernel tools in a fixed order and nothing a person configured."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        folder = os.path.join(self.root, "client", "demo")
        os.makedirs(folder)
        with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nname: demo\ntrigger: Show a demo\n---\nDemo body.\n")

    def test_manifest_A2_tool_names_and_order_put_delegation_first(self):
        owner = new_agent("owner", "owner", "You are Hotfix.")
        owner["frame"] = "delegate_first"
        names = [schema["function"]["name"] for schema in tool_schemas(owner)]
        self.assertEqual(names, INTERACTIVE_TOOLS)

    def test_eval_frame_shows_the_classic_names_and_order(self):
        owner = new_agent("owner", "owner", "You are Hotfix.")
        owner["frame"] = "classic"
        names = [schema["function"]["name"] for schema in tool_schemas(owner)]
        self.assertEqual(names, CLASSIC_TOOLS)
        write = [schema for schema in tool_schemas(owner) if schema["function"]["name"] == "write"][0]
        self.assertIn("Prefer edit", write["function"]["description"])

    def test_profiles_pick_their_frames_and_clone_rules(self):
        self.assertEqual(policy_for({"profile": "eval", "neo_profile": "neo-06"})["frame"], "classic")
        self.assertEqual(policy_for({"profile": "eval", "neo_profile": "neo-06"})["clones_at_reply"], "stop")
        self.assertEqual(policy_for({"profile": "interactive", "neo_profile": "neo-06"})["frame"], "delegate_first")
        self.assertEqual(policy_for({"profile": "interactive", "neo_profile": "neo-06"})["clones_at_reply"], "outlive")
        self.assertEqual(policy_for({"profile": "interactive", "neo_profile": "neo-06", "one_shot": True})["clones_at_reply"], "collect")

    def test_the_two_prompts_differ_and_eval_uses_the_classic_one(self):
        self.assertNotEqual(load_prompt("classic"), load_prompt("delegate_first"))
        self.assertIn("You are fast because you are direct", load_prompt("classic"))
        self.assertIn("Delegate first", load_prompt("delegate_first"))

    def test_eval_session_takes_no_interactive_extras(self):
        config = {"profile": "eval", "neo_profile": "neo-06", "skill_dirs": [os.path.join(self.root, "client")]}
        session = build_session(self.root, config, home_dir=os.path.join(self.root, "home"))
        self.addCleanup(session.close)
        self.assertNotIn("tools", session.extras)
        self.assertNotIn("demo", session._prefix_extra())


if __name__ == "__main__":
    unittest.main()
