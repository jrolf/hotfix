"""Cheap V4b conversation guarantees that do not play a scripted RPC turn.

The full JSONL conversation suite was removed from the unit battery. The
scripted model, repo, and session helpers now live in ``conversation_fixtures``.
What remains here is the ask-mode policy overlay, the completion-gate control
record, and the library default profile.
"""

import json
import os
import sys
import tempfile
import unittest

from hotfix_harness.conversation import SessionEngine
from hotfix_harness.roles.strategist import StrategistSession

sys.path.insert(0, os.path.dirname(__file__))
from conversation_fixtures import (
    CONTROL_PREFIX,
    ScriptedConversationLLM,
    _call,
    _final,
    _make_repo,
    _make_session,
    _read,
)


class V4bEngineGuaranteeTests(unittest.TestCase):
    """Smaller guarantees behind the conversation: policy, control records, profiles."""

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

    def test_gate_notice_is_a_control_record(self):
        # The Strategist tries to finish right after an unverified build; the completion
        # gate must step in through a control record, then the Strategist verifies.
        script = [
            ("Bump RATE", [
                _call("g1", "delegate_task", {
                    "assignments": [{
                        "task_id": "T_bump",
                        "role": "builder",
                        "objective": "Change RATE to 2.",
                        "allowed_paths": ["calc.py"],
                    }],
                }),
                _final("RATE is 2."),
                _call("g2", "delegate_task", {
                    "assignments": [{
                        "task_id": "T_check",
                        "role": "verifier",
                        "objective": "Verify RATE is 2 in calc.py.",
                    }],
                }),
                _final("RATE is 2 and the verifier passed."),
            ]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM(script)
            sess = _make_session(tmp, llm)
            engine = SessionEngine(sess)
            result = engine.run_turn_sync("Bump RATE")
            self.assertEqual(result["reply"], "RATE is 2 and the verifier passed.")
            self.assertIn("RATE = 2", _read(tmp, "calc.py"))

            self.assertIn("verifier", llm.specialist_tasks)

            control = sess.memory.get_msgs(metadata_filter={"internal": True})
            self.assertEqual(len(control), 1)
            self.assertTrue(str(control[0]["content"]).startswith(CONTROL_PREFIX))
            self.assertIn("completion_gate", control[0]["content"])

            # The transcript keeps one reply per turn (the final one); the gate notice is
            # visible only to the model.
            visible = engine.visible_messages()
            self.assertEqual([m["role"] for m in visible], ["user", "assistant"])
            self.assertEqual(visible[1]["content"], "RATE is 2 and the verifier passed.")
            self.assertNotIn(CONTROL_PREFIX, json.dumps(visible))

    def test_profiles_default_to_eval_for_library_callers(self):
        with tempfile.TemporaryDirectory() as tmp:
            sess = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (ScriptedConversationLLM([]), {"model": "scripted", "cost": {}}),
                config={"enable_fast_path": False},
                home_dir=tmp,
            )
            self.assertEqual(sess.profile, "eval")
            names = [t.name for t in sess.build_strategist_tools()]
            self.assertEqual(
                names,
                ["delegate_task", "update_work_graph", "inspect_artifact_meta", "ask_user", "propose_capability"],
            )


if __name__ == "__main__":
    unittest.main()
