"""The adopted ``SessionEngine`` drives a ``NeoSession`` the way the Coder TUI does.

These tests prove the seam, not the kernel: every engine call the TUI makes
(submit, wait for idle, transcript, save and resume, rewind, abort, mode switch,
workspace switch, state) works over a NEO session on a scripted model.
"""

import sys
import os
import shutil
import tempfile
import unittest

from hotfix_harness import session_factory
from hotfix_harness.conversation import SessionEngine

# The forge runs discovery from the build root (``-t .``), so the fixture module is found by path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import ScriptedChat, builder_for, events_of, make_session, make_workspace, remove_workspace, reply


class EngineSeamTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"calc.py": "def add(a, b):\n    return a - b\n"})
        self.other = make_workspace({"notes.md": "other workspace\n"})
        self.store_dir = tempfile.mkdtemp(prefix="neo-test-sessions-")
        self.home = tempfile.mkdtemp(prefix="neo-test-home-")
        self.engine = None

    def tearDown(self):
        if self.engine is not None:
            self.engine.abort()
            self.engine.wait_idle(2)
            self.engine.session.close()
        remove_workspace(self.root)
        remove_workspace(self.other)
        shutil.rmtree(self.store_dir, ignore_errors=True)
        shutil.rmtree(self.home, ignore_errors=True)

    def _engine(self, script=None, chat=None):
        session, chat, events = make_session(self.root, script, chat=chat)
        session.home_dir = self.home
        self.engine = SessionEngine(session, sessions_dir=self.store_dir)
        seen = []
        self.engine.add_listener(seen.append)
        return chat, seen

    def test_submit_runs_a_turn_and_the_transcript_shows_it(self):
        _, seen = self._engine([
            reply(calls=[("file_read", {"path": "calc.py"})]),
            reply("add subtracts; it should add."),
        ])
        self.engine.submit("What is wrong with calc.py?")
        self.assertTrue(self.engine.wait_idle(5))
        roles = [message["role"] for message in self.engine.visible_messages()]
        self.assertEqual(roles, ["user", "assistant"])
        self.assertIn("should add", self.engine.visible_messages()[-1]["content"])
        self.assertTrue(events_of(seen, "hotfix_neo_close"))
        state = self.engine.state()
        self.assertEqual(state["turns"], 1)
        self.assertFalse(state["running"])

    def test_save_new_and_load_round_trip(self):
        self._engine([reply("first answer.")])
        self.engine.submit("first question")
        self.engine.wait_idle(5)
        saved_id = self.engine.session.session_id
        self.engine.save()
        self.engine.new_session()
        self.assertEqual(self.engine.visible_messages(), [])
        meta = self.engine.load_session(saved_id)
        self.assertEqual(meta["session_id"], saved_id)
        self.assertEqual(len(self.engine.visible_messages()), 2)

    def test_rewind_removes_the_last_exchange_and_the_next_turn_does_not_see_it(self):
        chat, _ = self._engine([reply("one."), reply("two."), reply("three.")])
        self.engine.submit("alpha question")
        self.engine.wait_idle(5)
        self.engine.submit("beta question")
        self.engine.wait_idle(5)
        result = self.engine.rewind(2)
        self.assertEqual(result["turns"], 1)
        self.engine.submit("gamma question")
        self.engine.wait_idle(5)
        last_request = " ".join(str(m.get("content")) for m in chat.requests[-1]["messages"])
        self.assertIn("alpha question", last_request)
        self.assertNotIn("beta question", last_request)

    def test_ask_mode_denies_edits(self):
        chat, seen = self._engine([
            reply(calls=[("file_edit", {"path": "calc.py", "old": "a - b", "new": "a + b"})]),
            reply("I can only explain in ask mode."),
        ])
        self.engine.set_mode("ask")
        # The engine's mode catalog stores the legacy "ask" alias under its read-only name.
        self.assertEqual(self.engine.session.mode, "thinker")
        self.engine.submit("fix calc.py")
        self.engine.wait_idle(5)
        self.assertNotIn("file_edit", chat.requests[0]["tools"])
        with open(os.path.join(self.root, "calc.py")) as handle:
            self.assertIn("a - b", handle.read())

    def test_abort_stops_a_running_turn(self):
        chat = ScriptedChat([reply("never seen.")], delay_s=5.0)
        self._engine(chat=chat)
        self.engine.submit("slow question")
        self.engine.abort()
        self.assertTrue(self.engine.wait_idle(3))
        self.assertTrue(self.engine.last_result["aborted"])

    def test_status_slash_and_mid_turn_question_answer_without_a_model_call(self):
        chat = ScriptedChat([reply("slow answer.")], delay_s=0.5)
        _, seen = self._engine(chat=chat)
        output = self.engine.handle_slash("/status")["output"]
        self.assertIn("Idle", output)
        self.engine.submit("long question")
        while not chat.requests:
            self.engine.wait_idle(0.02)
        self.assertEqual(self.engine.submit("what are you doing?")["steered"], True)
        self.assertTrue(events_of(seen, "hotfix_steer_reply"))
        self.engine.wait_idle(3)
        self.assertEqual(len(chat.requests), 1)

    def test_manifest_G1_set_workspace_carries_the_conversation_and_the_model(self):
        chat, _ = self._engine([reply("here."), reply("there.")])
        self.engine.submit("first")
        self.engine.wait_idle(5)
        session_id = self.engine.session.session_id
        previous = self.engine.session
        moved = self.engine.set_workspace(self.other)
        previous.close()
        self.assertTrue(moved["changed"])
        self.assertEqual(self.engine.session.cwd, os.path.realpath(self.other))
        self.assertEqual(self.engine.session.session_id, session_id)
        self.engine.submit("second")
        self.engine.wait_idle(5)
        self.assertEqual(len(self.engine.visible_messages()), 4)
        self.assertEqual(len(chat.requests), 2)

    def test_manifest_G1_a_switch_applies_to_the_rest_of_the_same_turn(self):
        calls = [("set_workspace", {"path": self.other}), ("file_write", {"path": "hello.py", "content": "hi\n"})]
        chat = ScriptedChat([reply(calls=calls), reply("done")])
        builder = session_factory.make_runtime_llm_builder
        session_factory.make_runtime_llm_builder = lambda config: builder_for(chat)
        self.addCleanup(setattr, session_factory, "make_runtime_llm_builder", builder)
        config = {"profile": "interactive", "neo_profile": "neo-06", "per_agent_context_cap_tokens": 128000}
        session = session_factory.build_session(self.root, config, home_dir=self.home)
        self.engine = SessionEngine(session, sessions_dir=self.store_dir)
        self.engine.submit("switch and write")
        self.engine.wait_idle(10)
        session.close()

        self.assertTrue(os.path.isfile(os.path.join(self.other, "hello.py")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "hello.py")))
        # The new folder got its own restore point, so the write can be undone there.
        self.assertTrue(self.engine.session.checkpoints.listing())

    def test_manifest_G1_new_folder_rules_replace_the_old_and_a_missing_folder_is_refused(self):
        for root, rule in ((self.root, "RULE-OLD"), (self.other, "RULE-NEW")):
            with open(os.path.join(root, "AGENTS.md"), "w", encoding="utf-8") as handle:
                handle.write(rule + "\n")
        chat = ScriptedChat([reply("here."), reply("there.")])
        builder = session_factory.make_runtime_llm_builder
        session_factory.make_runtime_llm_builder = lambda config: builder_for(chat)
        self.addCleanup(setattr, session_factory, "make_runtime_llm_builder", builder)
        config = {"profile": "interactive", "neo_profile": "neo-06", "per_agent_context_cap_tokens": 128000}
        session = session_factory.build_session(self.root, config, home_dir=self.home)
        self.engine = SessionEngine(session, sessions_dir=self.store_dir)

        with self.assertRaises((ValueError, RuntimeError)):
            self.engine.set_workspace(os.path.join(self.root, "nowhere"))
        self.engine.submit("first")
        self.engine.wait_idle(5)
        self.engine.set_workspace(self.other)
        session.close()
        self.engine.submit("second")
        self.engine.wait_idle(5)

        before = str(chat.requests[0]["messages"])
        after = str(chat.requests[1]["messages"][0])
        self.assertIn("RULE-OLD", before)
        self.assertIn("RULE-NEW", after)
        self.assertNotIn("RULE-OLD", after)


if __name__ == "__main__":
    unittest.main()
