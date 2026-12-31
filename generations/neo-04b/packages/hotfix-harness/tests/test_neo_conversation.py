"""Questions, plans, buttons, mode offers, identity, and replies while working."""

import os
import shutil
import tempfile
import unittest

from hotfix_harness.conversation.engine import SessionEngine
from hotfix_harness.extras import steer
from hotfix_harness.session_factory import build_session

from tests.neo_fixtures import ScriptedChat, builder_for, make_workspace, remove_workspace, reply


class _Base(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"app.py": "x = 1\n"})
        self.home = tempfile.mkdtemp(prefix="neo-test-home-")

    def tearDown(self):
        remove_workspace(self.root)
        shutil.rmtree(self.home, ignore_errors=True)

    def _session(self, script=None, **config):
        settings = {"profile": "interactive"}
        settings.update(config)
        events = []
        session = build_session(self.root, settings, home_dir=self.home, emit_event=events.append)
        chat = ScriptedChat(script or [])
        session.llm_builder = builder_for(chat)
        self.addCleanup(session.close)
        return session, chat, events


class CardTests(_Base):
    def test_manifest_D1_a_question_becomes_a_card_and_the_answer_continues(self):
        call = ("ask_user", {"question": "Which database?", "choices": ["SQLite", "Postgres"]})
        session, chat, events = self._session([reply(calls=[call]), reply("Using SQLite.")])
        self.assertTrue(session.run_turn("add storage")["suspended"])
        card = [e for e in events if e["type"] == "extension_ui_request"][0]
        self.assertEqual(card["options"], ["SQLite", "Postgres"])
        self.assertEqual(session.run_turn("SQLite")["reply"], "Using SQLite.")
        self.assertIn("I asked: Which database?", str(chat.requests[-1]["messages"]))

    def test_manifest_D2_planner_saves_a_plan_and_asks_for_approval(self):
        call = ("propose_plan", {"title": "Rename", "steps": ["Rename x"]})
        session, chat, events = self._session([reply(calls=[call])], session_mode="planner")
        session.set_mode("planner")
        self.assertTrue(session.run_turn("plan it")["suspended"])
        plan = [e for e in events if e["type"] == "hotfix_plan"][0]
        self.assertTrue(os.path.isfile(os.path.join(self.root, plan["path"])))
        self.assertIn("propose_plan", chat.requests[0]["tools"])
        card = [e for e in events if e["type"] == "extension_ui_request"][0]
        self.assertEqual(card["options"], ["Approve and build", "Change the plan", "Cancel"])

    def test_plan_approval_still_switches_to_executor(self):
        """Approve and build keeps the choice id and still hands the plan to Executor."""
        from hotfix_harness.conversation.turns import plan_message_approves

        self.assertTrue(plan_message_approves("Approve and build"))
        self.assertTrue(plan_message_approves("build"))
        self.assertFalse(plan_message_approves("Change the plan"))
        self.assertFalse(plan_message_approves("Cancel"))
        call = ("propose_plan", {"title": "Rename", "steps": ["Rename x"]})
        session, chat, events = self._session(
            [reply(calls=[call]), reply("Building.")],
            session_mode="planner",
        )
        session.set_mode("planner")
        engine = SessionEngine(session, sessions_dir=os.path.join(self.home, "sessions"))
        engine.add_listener(events.append)
        engine.submit("plan it")
        self.assertTrue(engine.wait_idle(10))
        engine.submit("Approve and build")
        self.assertTrue(engine.wait_idle(10))
        # Approval switches to Executor for the build. A finished plan then
        # hands the session back to Coder, so the event is the proof.
        modes = [e.get("mode") for e in events if e.get("type") == "mode_changed"]
        self.assertIn("executor", modes)
        self.assertEqual(session.mode, "coder")

    def test_manifest_D3_buttons_exist_only_where_a_client_draws_them(self):
        call = ("suggest_next_steps", {"steps": ["Run the tests", "Show the diff"]})
        session, chat, events = self._session([reply("Done.", calls=[call]), reply("")])
        session.run_turn("go")
        self.assertNotIn("suggest_next_steps", chat.requests[0]["tools"])
        session, chat, events = self._session([reply("Done.", calls=[call]), reply("")])
        session.client_capabilities = {"next_steps"}
        session.run_turn("go")
        self.assertEqual([e["steps"] for e in events if e["type"] == "hotfix_next_steps"], [["Run the tests", "Show the diff"]])

    def test_suggest_next_steps_passes_action_and_arg(self):
        """A step that names an app action keeps that action on the chip event."""
        call = ("suggest_next_steps", {"steps": [
            {"label": "Open Settings", "action": "settings"},
            {"label": "Arcade theme", "action": "theme", "arg": "arcade"},
        ]})
        session, chat, events = self._session([reply("Done.", calls=[call]), reply("")])
        session.client_capabilities = {"next_steps"}
        session.run_turn("go")
        steps = [e["steps"] for e in events if e["type"] == "hotfix_next_steps"][0]
        self.assertEqual(steps[0], {"label": "Open Settings", "action": "settings"})
        self.assertEqual(steps[1], {"label": "Arcade theme", "action": "theme", "arg": "arcade"})
        # Buttons that came with the reply end the turn: no second model call, and the reply stands.
        self.assertEqual(len(chat.requests), 1)
        self.assertIn("[Harness notice]", str(chat.requests[0]["messages"]))
        self.assertNotIn("[Harness notice]", str(session.memory.get_msgs()))


    def test_manifest_D3_a_declined_mode_is_not_offered_again(self):
        call = ("offer_mode_switch", {"mode": "executor"})
        session, chat, _events = self._session([reply(calls=[call]), reply("ok"), reply(calls=[call]), reply("ok")])
        engine = SessionEngine(session, sessions_dir=os.path.join(self.home, "sessions"))
        engine.submit("do it")
        engine.wait_idle(10)
        engine.submit("Stay in Coder")
        engine.wait_idle(10)
        engine.submit("and again")
        engine.wait_idle(10)
        self.assertIn("already declined", str(chat.requests[-1]["messages"]))


class IdentityTests(_Base):
    def test_manifest_F1_identity_is_in_interactive_prompts_only(self):
        layer = os.path.join(self.root, "layer")
        os.makedirs(layer)
        with open(os.path.join(layer, "CODER.md"), "w", encoding="utf-8") as handle:
            handle.write("You are running in Hotfix Coder.")
        session, chat, _events = self._session([reply("I am Hotfix.")], identity_dirs=[layer])
        session.run_turn("Who are you?")
        sent = str(chat.requests[0]["messages"])
        for expected in ("**Hotfix**", "<harness_identity>", "id neo-04b", "running in Hotfix Coder", "ORIGIN.md"):
            self.assertIn(expected, sent)
        session, chat, _events = self._session([reply("ok")], profile="eval")
        session.run_turn("Who are you?")
        self.assertNotIn("<harness_identity>", str(chat.requests[0]["messages"]))

    def test_manifest_F2_each_mode_states_its_voice(self):
        session, chat, _events = self._session([reply("ok"), reply("ok")])
        session.run_turn("hello")
        session.set_mode("breaker")
        session.run_turn("hello")
        self.assertIn("voice full", str(chat.requests[0]["messages"]))
        self.assertIn("voice focused", str(chat.requests[1]["messages"]))


class SteerTests(_Base):
    def test_manifest_D4_a_stop_is_answered_and_stops_the_work(self):
        session, _chat, events = self._session([reply("Stopping now.\nDECISION: stop")])
        steer.answer(session, "stop please")
        answer = [e for e in events if e["type"] == "hotfix_steer_reply"][0]
        self.assertEqual((answer["text"], answer["decision"]), ("Stopping now.", "stop"))
        self.assertTrue(session.cancel_event.is_set())
        self.assertNotIn("DECISION", "".join(e["delta"] for e in events if e.get("channel") == "steer"))

    def test_manifest_D4_a_reply_that_arrives_only_in_the_final_event_is_still_shown(self):
        class _Whole:
            def chat(self, messages, tools=None, params=None, stream=False, cancel=None):
                yield {"type": "done", "message": {"content": "Still on it.\nDECISION: continue"}}

        session, _chat, events = self._session([])
        session.llm_builder = lambda role=None: (_Whole(), {})
        steer.answer(session, "how is it going?")
        answer = [e for e in events if e["type"] == "hotfix_steer_reply"][0]
        self.assertEqual((answer["text"], answer["decision"]), ("Still on it.", "continue"))


if __name__ == "__main__":
    unittest.main()
