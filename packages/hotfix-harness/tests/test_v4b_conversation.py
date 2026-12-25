"""Cheap V4b conversation guarantees that do not play a scripted RPC turn.

The full JSONL conversation suite was removed from the unit battery. The
scripted model, repo, and session helpers now live in ``conversation_fixtures``.
What remains here is the ask-mode policy overlay and the library default profile.
"""

import os
import sys
import tempfile
import unittest

from hotfix_harness.roles.strategist import StrategistSession

sys.path.insert(0, os.path.dirname(__file__))
from conversation_fixtures import ScriptedConversationLLM, _make_repo, _make_session


class V4bEngineGuaranteeTests(unittest.TestCase):
    """Smaller guarantees behind the conversation: policy and profiles."""

    def test_ask_mode_denies_mutation_even_when_bare(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            sess = _make_session(tmp, ScriptedConversationLLM([]), extra_config={"bare": True})
            sess.set_mode("ask")
            for tool_name in ("edit", "write", "bash_scoped", "run_checks"):
                self.assertEqual(sess.policy_engine.evaluate(tool_name, {})["decision"], "deny")
            self.assertEqual(sess.policy_engine.evaluate("read_slice", {})["decision"], "allow")
            sess.set_mode("agent")
            self.assertEqual(sess.policy_engine.evaluate("edit", {})["decision"], "allow")
            self.assertEqual(sess.set_mode("yolo"), "coder")

    def test_profiles_default_to_eval_for_library_callers(self):
        with tempfile.TemporaryDirectory() as tmp:
            sess = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (ScriptedConversationLLM([]), {"model": "scripted", "cost": {}}),
                config={"enable_fast_path": False},
            )
            self.assertEqual(sess.profile, "eval")
            names = [t.name for t in sess.build_strategist_tools()]
            self.assertEqual(
                names,
                ["delegate_task", "update_work_graph", "inspect_artifact_meta", "ask_user", "propose_capability"],
            )


if __name__ == "__main__":
    unittest.main()
