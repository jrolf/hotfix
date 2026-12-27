"""The eval frame: what a scored session is given, pinned so nothing leaks into it unnoticed."""

import os
import tempfile
import unittest

from hotfix_harness.neo.agent import new_agent
from hotfix_harness.neo.policy import policy_for
from hotfix_harness.neo.tools import tool_schemas
from hotfix_harness.session_factory import build_session


EVAL_TOOLS = ["delegate", "shell", "job", "file_read", "file_search", "file_edit", "file_write"]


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
        names = [schema["function"]["name"] for schema in tool_schemas(owner)]
        self.assertEqual(names, EVAL_TOOLS)

    def test_eval_session_takes_no_interactive_extras(self):
        config = {"profile": "eval", "skill_dirs": [os.path.join(self.root, "client")]}
        session = build_session(self.root, config, home_dir=os.path.join(self.root, "home"))
        self.addCleanup(session.close)
        self.assertNotIn("tools", session.extras)
        self.assertNotIn("demo", session._prefix_extra())

    def test_only_an_interactive_person_lets_clones_outlive_the_reply(self):
        self.assertFalse(policy_for({"profile": "eval"})["clones_outlive_reply"])
        self.assertTrue(policy_for({"profile": "interactive"})["clones_outlive_reply"])
        self.assertFalse(policy_for({"profile": "interactive", "one_shot": True})["clones_outlive_reply"])


if __name__ == "__main__":
    unittest.main()
