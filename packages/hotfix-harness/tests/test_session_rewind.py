"""Undo for conversations: ``SessionEngine.rewind`` and ``turns.rewind_memory``.

A person who presses Undo on a message expects three things:

- that message and everything after it disappear from the transcript the model sees,
- the next message continues from the previous reply as if nothing was removed,
- a resumed session never brings the removed turns back.

The fake model is the scripted conversation from the V4b suite; nothing here touches a
network or a real model.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from conversation_fixtures import CONVERSATION_SCRIPT, ScriptedConversationLLM, _make_repo, _make_session

from hotfix_harness.conversation import SessionEngine, store
from hotfix_harness.conversation.turns import add_control_record, rewind_memory, visible_messages


class SessionRewindTests(unittest.TestCase):
    """Rewind keeps the memory before the chosen person message and nothing after it."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.repo = tempfile.TemporaryDirectory()
        self._saved_hotfix_home = os.environ.get("HOTFIX_HOME")
        self._saved_home = os.environ.get("TFC_HOME")
        os.environ["HOTFIX_HOME"] = self.home.name
        os.environ["TFC_HOME"] = self.home.name
        _make_repo(self.repo.name)
        self.sessions_dir = os.path.join(self.home.name, "sessions")

    def tearDown(self):
        if self._saved_hotfix_home is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self._saved_hotfix_home
        if self._saved_home is None:
            os.environ.pop("TFC_HOME", None)
        else:
            os.environ["TFC_HOME"] = self._saved_home
        self.home.cleanup()
        self.repo.cleanup()

    def _engine(self):
        llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
        return SessionEngine(_make_session(self.repo.name, llm), sessions_dir=self.sessions_dir)

    def test_rewind_removes_the_message_and_everything_after_it(self):
        engine = self._engine()
        events = []
        engine.add_listener(events.append)
        engine.run_turn_sync("What does calc.py do?")
        engine.run_turn_sync("Does it handle floats?")
        self.assertEqual(engine.turns, 2)

        summary = engine.rewind(2)

        self.assertEqual(summary["removed_text"], "Does it handle floats?")
        self.assertEqual(summary["turns"], 1)
        self.assertEqual(engine.turns, 1)
        visible = engine.visible_messages()
        self.assertEqual([m["role"] for m in visible], ["user", "assistant"])
        self.assertEqual(visible[0]["content"], "What does calc.py do?")
        self.assertTrue(any(e.get("type") == "session_rewound" for e in events))

        # The conversation continues from the first reply.
        engine.run_turn_sync("Does it handle floats?")
        self.assertEqual(engine.turns, 2)
        self.assertEqual(len(engine.visible_messages()), 4)

    def test_rewind_is_persisted_so_resume_never_resurrects_removed_turns(self):
        engine = self._engine()
        engine.run_turn_sync("What does calc.py do?")
        engine.run_turn_sync("Does it handle floats?")
        session_id = engine.session.session_id

        engine.rewind(1)

        _meta, memory = store.load_session(self.sessions_dir, self.repo.name, session_id)
        self.assertEqual(visible_messages(memory), [])

    def test_rewind_rejects_out_of_range_turns(self):
        engine = self._engine()
        engine.run_turn_sync("What does calc.py do?")
        with self.assertRaises(ValueError):
            engine.rewind(5)
        with self.assertRaises(ValueError):
            engine.rewind(0)
        self.assertEqual(engine.turns, 1)

    def test_control_records_do_not_count_as_person_messages(self):
        engine = self._engine()
        engine.run_turn_sync("What does calc.py do?")
        add_control_record(engine.session.memory, "Harness notice.", "test_notice")
        engine.run_turn_sync("Does it handle floats?")

        rebuilt, text = rewind_memory(engine.session.memory, 2)

        self.assertEqual(text, "Does it handle floats?")
        # The control record came before the second person message, so it survives.
        contents = [str(m.get("content") or "") for m in rebuilt.get_msgs()]
        self.assertTrue(any("Harness notice." in c for c in contents))
        # The source memory is untouched.
        self.assertEqual(len([m for m in engine.visible_messages() if m["role"] == "user"]), 2)


class SessionForkTests(unittest.TestCase):
    """Fork saves a resumable copy through one exchange and leaves the original alone."""

    # Same temporary home, repo, and scripted engine as the rewind tests.
    setUp = SessionRewindTests.setUp
    tearDown = SessionRewindTests.tearDown
    _engine = SessionRewindTests._engine

    def test_fork_from_an_earlier_exchange_copies_only_through_its_reply(self):
        engine = self._engine()
        events = []
        engine.add_listener(events.append)
        engine.run_turn_sync("What does calc.py do?")
        engine.run_turn_sync("Does it handle floats?")

        result = engine.fork(1)

        self.assertNotEqual(result["session_id"], engine.session.session_id)
        self.assertEqual(result["turns"], 1)
        self.assertTrue(result["title"].startswith("Fork: What does calc.py do?"))
        meta, memory = store.load_session(self.sessions_dir, self.repo.name, result["session_id"])
        self.assertEqual(meta["title"], result["title"])
        self.assertEqual([m["role"] for m in visible_messages(memory)], ["user", "assistant"])
        self.assertNotEqual(memory.id, engine.session.memory.id)
        # The original conversation is untouched.
        self.assertEqual(engine.turns, 2)
        self.assertEqual(len(engine.visible_messages()), 4)
        self.assertTrue(any(e.get("type") == "session_forked" for e in events))

    def test_fork_from_the_last_exchange_copies_everything(self):
        engine = self._engine()
        engine.run_turn_sync("What does calc.py do?")
        engine.run_turn_sync("Does it handle floats?")

        result = engine.fork(2)

        _meta, memory = store.load_session(self.sessions_dir, self.repo.name, result["session_id"])
        self.assertEqual(len(visible_messages(memory)), 4)

    def test_fork_rejects_out_of_range_turns(self):
        engine = self._engine()
        engine.run_turn_sync("What does calc.py do?")
        with self.assertRaises(ValueError):
            engine.fork(0)
        with self.assertRaises(ValueError):
            engine.fork(2)


if __name__ == "__main__":
    unittest.main()
