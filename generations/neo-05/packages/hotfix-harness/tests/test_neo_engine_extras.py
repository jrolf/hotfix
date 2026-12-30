"""Engine behavior the manifest adds: command errors, names, key masking, cards, and follow-ups."""

import os
import shutil
import sys
import tempfile
import time
import unittest

from hotfix_harness.conversation import SessionEngine
from hotfix_harness.extras.interact import suspend
from hotfix_harness.extras.toolkit import entry

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply


class EngineExtrasTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"a.py": "A = 1\n"})
        self.store_dir = tempfile.mkdtemp(prefix="neo-test-sessions-")
        self.engine = None

    def tearDown(self):
        if self.engine is not None:
            self.engine.wait_idle(2)
            self.engine.close()
        remove_workspace(self.root)
        shutil.rmtree(self.store_dir, ignore_errors=True)

    def _engine(self, script=None, clone_script=None, delay_s=0.0):
        session, chat, _events = make_session(self.root, script, clone_script=clone_script)
        chat.delay_s = delay_s
        self.engine = SessionEngine(session, sessions_dir=self.store_dir)
        seen = []
        self.engine.add_listener(seen.append)
        return session, chat, seen

    def test_manifest_D2_unknown_slash_command_never_reaches_the_model(self):
        _session, chat, _seen = self._engine()
        for word in ("/fats", "/fast", "/auto"):
            self.assertEqual(self.engine.handle_slash(word)["output"], "Unknown command. Type /help.")
        self.assertIsNone(self.engine.handle_slash("/usr/local/bin/tool is broken"))
        self.assertEqual(chat.requests, [])

    def test_rename_survives_a_save(self):
        _session, _chat, _seen = self._engine([reply("hi")])
        self.engine.handle_slash("/rename Parser work")
        self.engine.submit("hello")
        self.engine.wait_idle(5)
        self.assertEqual(self.engine.list_sessions()[0]["name"], "Parser work")

    def test_manifest_C1_pasted_key_never_saved(self):
        _session, chat, seen = self._engine([reply("ok")])
        key = "sk-or-v1-" + "a1b2c3d4" * 8
        self.engine.submit("use this key %s" % key)
        self.engine.wait_idle(5)
        self.assertNotIn(key, str(chat.requests))
        self.assertNotIn(key, str(seen))
        for folder, _dirs, names in os.walk(self.store_dir):
            for name in names:
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    self.assertNotIn(key, handle.read())

    def test_open_question_is_visible_in_state_and_a_click_answers_it(self):
        session, chat, seen = self._engine([reply(calls=[("ask_user", {})]), reply("Blue it is.")])

        def _ask(ctx, args):
            return suspend(session, "Which color?", ["Blue", "Red"])

        parameters = {"type": "object", "properties": {}}
        session.extras["tools"] = lambda agent, mode: [entry("ask_user", "Ask.", parameters, _ask)]
        self.engine.submit("paint")
        self.engine.wait_idle(5)
        self.assertEqual(self.engine.state()["suspension"]["reason"], "Which color?")
        self.assertEqual(events_of(seen, "extension_ui_request")[0]["options"], ["Blue", "Red"])
        self.engine.answer("Blue")
        self.engine.wait_idle(5)
        self.assertIsNone(self.engine.state()["suspension"])
        self.assertEqual(chat.requests[-1]["messages"][-1]["content"], "Blue")

    def test_manifest_A1_finished_background_work_starts_a_follow_up_turn(self):
        def _slow_clone(messages):
            time.sleep(0.6)
            return reply("found")

        _session, _chat, seen = self._engine(
            [reply(calls=[("delegate", {"goal": "look"})]), reply("Started."), reply("The clone found it.")],
            clone_script=[_slow_clone],
        )
        self.engine.submit("look into it")
        deadline = time.time() + 8
        while len(events_of(seen, "hotfix_turn_result")) < 2 and time.time() < deadline:
            time.sleep(0.05)
        results = events_of(seen, "hotfix_turn_result")
        self.assertEqual([result["wake"] for result in results], [False, True])
        self.assertEqual(results[1]["reply"], "The clone found it.")
        self.assertTrue(events_of(seen, "hotfix_wake"))
        self.assertEqual(self.engine.state()["turns"], 1)
        people = [message for message in self.engine.visible_messages() if message["role"] == "user"]
        self.assertEqual(len(people), 1)


if __name__ == "__main__":
    unittest.main()
