"""Mode-switch offers, typed plan approval, and the Executor-to-Coder handoff."""

import os
import sys
import tempfile
import threading
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
from hotfix_harness.conversation.turns import plan_message_approves
from hotfix_harness.prompt.assemble import load_mode_card
from hotfix_harness.roles.strategist import StrategistSession

sys.path.insert(0, os.path.dirname(__file__))
from conversation_fixtures import ScriptedConversationLLM, _call, _final, _make_repo


def _engine(tmp, llm, mode="coder"):
    """Return an interactive engine on ``tmp`` driven by ``llm``."""
    sess = StrategistSession(
        cwd=tmp,
        llm_builder=lambda role=None: (
            llm,
            {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}},
        ),
        config=dict(INTERACTIVE_CONFIG),
        cancel_event=threading.Event(),
        stream_events=False,
    )
    engine = SessionEngine(sess)
    engine.set_mode(mode)
    return engine, sess


class PlanApprovalTests(unittest.TestCase):
    """Typed yeses approve a plan; a click id approves in any language."""

    def test_short_yes_list_and_revision(self):
        """Each listed phrase approves; a longer sentence does not."""
        for phrase in ("yes", "go", "build", "do it", "approved", "proceed", "looks good", "Build this plan", "/build"):
            self.assertTrue(plan_message_approves(phrase), phrase)
        self.assertFalse(plan_message_approves("yes, but change the retry"))
        self.assertFalse(plan_message_approves("Keep planning"))

    def test_typed_yes_switches_to_executor_then_coder(self):
        """Typing yes approves the plan, builds in Executor, and finishes in Coder."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            events = []
            llm = ScriptedConversationLLM([
                ("Plan change", [
                    _call("p1", "propose_plan", {
                        "title": "Set RATE",
                        "overview": "Bump RATE.",
                        "steps": ["Edit calc.py"],
                    }),
                    _final("Proposed."),
                ]),
                ("Build this plan", [_final("Built it.")]),
            ])
            engine, sess = _engine(tmp, llm, mode="planner")
            engine.add_listener(events.append)
            engine.submit("Plan change")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            self.assertTrue(engine.plan_pending())
            question = [e for e in events if e.get("type") == "extension_ui_request"][0]
            self.assertEqual(question["kind"], "plan_approval")
            self.assertEqual(question["choices"][0]["id"], "build")
            engine.submit("yes")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            modes = [e.get("mode") for e in events if e.get("type") == "mode_changed"]
            self.assertIn("executor", modes)
            self.assertEqual(sess.mode, "coder")
            notices = [e.get("text") for e in events if e.get("type") == "hotfix_notice"]
            self.assertIn("Plan finished. Switched to Coder.", notices)

    def test_answer_by_build_id(self):
        """Answering with the choice id approves even when the label is not English."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Plan change", [
                    _call("p1", "propose_plan", {
                        "title": "Set RATE",
                        "overview": "Bump RATE.",
                        "steps": ["Edit calc.py"],
                    }),
                    _final("Proposed."),
                ]),
                ("Build this plan", [_final("Built it.")]),
            ])
            engine, sess = _engine(tmp, llm, mode="planner")
            engine.submit("Plan change")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            engine.answer("build")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            self.assertEqual(sess.mode, "coder")
            self.assertEqual(engine.plan_pending(), "")


class OfferRuleTests(unittest.TestCase):
    """Offer limits, decline memory, and each offered target from the spec table."""

    def _offer_and_accept(self, start_mode, target, reason, request):
        """Offer ``target`` from ``start_mode``, accept by id, and return the session."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: None)
        _make_repo(tmp)
        llm = ScriptedConversationLLM([
            (request, [
                _call("o1", "offer_mode_switch", {"mode": target, "reason": reason}),
                _final("Not reached."),
            ]),
            ("Switch to", [_final("Carrying out the request.")]),
        ])
        engine, sess = _engine(tmp, llm, mode=start_mode)
        engine.submit(request)
        self.assertTrue(engine.wait_idle(120), "turn did not finish")
        self.assertTrue(sess.memory.is_suspended())
        pending = (sess.memory.get_suspension() or {}).get("pending") or {}
        self.assertEqual(pending.get("kind"), "mode_switch")
        self.assertEqual(pending.get("target_mode"), target)
        engine.answer("switch")
        self.assertTrue(engine.wait_idle(120), "turn did not finish")
        self.assertEqual(sess.mode, target)
        accepted = [
            m for m in sess.memory.get_msgs()
            if (m.get("metadata") or {}).get("control") == "mode_switch_accepted"
        ]
        self.assertEqual(len(accepted), 1)
        self.assertIn(request, accepted[0]["content"])
        return sess

    def test_thinker_change_now_offers_coder(self):
        self._offer_and_accept("thinker", "coder", "You asked for the change now.", "Please edit calc.py now")

    def test_planner_change_now_offers_coder(self):
        self._offer_and_accept("planner", "coder", "You asked for the change now.", "Please edit calc.py now")

    def test_coder_large_request_offers_planner(self):
        self._offer_and_accept("coder", "planner", "This has open decisions.", "Redesign the retry path")

    def test_coder_brainstorm_offers_inventor(self):
        self._offer_and_accept("coder", "inventor", "You asked for alternatives.", "Brainstorm other designs")

    def test_coder_research_offers_explorer(self):
        self._offer_and_accept("coder", "explorer", "You asked me to trace this.", "Trace the retry path")

    def test_coder_review_offers_breaker(self):
        self._offer_and_accept("coder", "breaker", "You asked for a review.", "Stress-test the retry path")

    def test_coder_do_all_offers_executor(self):
        self._offer_and_accept("coder", "executor", "You asked me to do all of it.", "Just do all of it, don't stop")

    def test_decline_is_not_offered_again(self):
        """Staying records the decline, and a later offer of the same target is refused."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Do it now", [
                    _call("o1", "offer_mode_switch", {"mode": "coder", "reason": "Need edits."}),
                    _final("Not reached."),
                ]),
                ("Stay in Thinker", [_final("Staying.")]),
                ("Offer again", [
                    _call("o2", "offer_mode_switch", {"mode": "coder", "reason": "Need edits."}),
                    _final("Working in Thinker."),
                ]),
            ])
            engine, sess = _engine(tmp, llm, mode="thinker")
            engine.submit("Do it now")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            engine.answer("stay")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            self.assertEqual(sess.mode, "thinker")
            self.assertIn("coder", sess.config.get("_declined_mode_targets") or [])
            engine.submit("Offer again")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            self.assertFalse(sess.memory.is_suspended())
            self.assertEqual(sess.mode, "thinker")

    def test_one_offer_per_turn(self):
        """A second offer in the same turn is refused and does not replace the first card."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Two offers", [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "o1", "name": "offer_mode_switch", "arguments": {"mode": "planner", "reason": "Open decisions."}},
                            {"id": "o2", "name": "offer_mode_switch", "arguments": {"mode": "explorer", "reason": "Trace it."}},
                        ],
                        "finish_reason": "tool_calls",
                        "usage": {"prompt_tokens": 120, "completion_tokens": 20},
                    },
                    _final("Not reached."),
                ]),
            ])
            engine, sess = _engine(tmp, llm, mode="coder")
            engine.submit("Two offers")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            pending = (sess.memory.get_suspension() or {}).get("pending") or {}
            self.assertEqual(pending.get("target_mode"), "planner")

    def test_no_offer_while_plan_pending(self):
        """offer_mode_switch refuses while a plan approval is waiting."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Plan change", [
                    _call("p1", "propose_plan", {
                        "title": "Set RATE",
                        "overview": "Bump RATE.",
                        "steps": ["Edit calc.py"],
                    }),
                    _final("Proposed."),
                ]),
            ])
            engine, sess = _engine(tmp, llm, mode="planner")
            engine.submit("Plan change")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            self.assertTrue(engine.plan_pending())
            tools = {tool.name: tool for tool in sess.build_strategist_tools()}
            result = tools["offer_mode_switch"].fn(mode="coder", reason="Need edits.")
            self.assertIn("plan is waiting", result)
            self.assertEqual(engine.plan_pending() != "", True)

    def test_read_only_guard_tells_the_model_to_offer_coder(self):
        """A blocked mutating delegate in Thinker names offer_mode_switch."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([])
            engine, sess = _engine(tmp, llm, mode="thinker")
            tools = {tool.name: tool for tool in sess.build_strategist_tools()}
            result = tools["delegate_task"].fn(assignments=[{"role": "builder", "objective": "edit"}])
            self.assertIn("MODE_READ_ONLY", result)
            self.assertIn("offer_mode_switch", result)

    def test_eval_profile_has_no_offer_tool(self):
        """Eval sessions still do not mount offer_mode_switch."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            sess = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (
                    ScriptedConversationLLM([]),
                    {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}},
                ),
                config=dict(DEFAULT_CONFIG),
                cancel_event=threading.Event(),
                stream_events=False,
            )
            names = [tool.name for tool in sess.build_strategist_tools()]
            self.assertNotIn("offer_mode_switch", names)

    def test_mode_cards_name_the_offer_situations(self):
        """Interactive mode cards name the offer situations from the spec table."""
        coder = load_mode_card("coder")
        self.assertIn("Planner", coder)
        self.assertIn("Inventor", coder)
        self.assertIn("Explorer", coder)
        self.assertIn("Breaker", coder)
        self.assertIn("Executor", coder)
        self.assertIn("offer_mode_switch", load_mode_card("thinker"))
        self.assertIn("offer_mode_switch", load_mode_card("planner"))
        self.assertIn("Coder", load_mode_card("executor"))


class NextStepModeTests(unittest.TestCase):
    """A next-step object may name the mode the click should switch to."""

    def test_step_object_keeps_mode_on_the_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            events = []
            llm = ScriptedConversationLLM([
                ("Next", [
                    _call("n1", "suggest_next_steps", {
                        "steps": [
                            {"label": "Plan the rewrite", "mode": "planner"},
                            "Run the tests",
                        ],
                    }),
                    _final("Done."),
                ]),
            ])
            engine, sess = _engine(tmp, llm, mode="coder")
            engine.declare_client_capabilities(["next_steps"])
            engine.add_listener(events.append)
            engine.submit("Next")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            offered = [e for e in events if e.get("type") == "hotfix_next_steps"]
            self.assertTrue(offered)
            steps = offered[0]["steps"]
            self.assertEqual(steps[0]["mode"], "planner")
            self.assertEqual(steps[1], "Run the tests")
