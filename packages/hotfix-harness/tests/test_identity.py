"""Identity layer tests: SOUL.md in Zone 1, identity routing in Zone 3, mode personality, next steps.

See ``prompt/identity/README.md`` for the design these tests pin down:

- Interactive Hop 0 carries ``SOUL.md`` in its frozen Zone 1 system prompt; eval never does.
- Zone 1 is byte-identical across all seven modes (the mode stance arrives in Zone 4).
- Identity questions attach the matching Tier 2 document once per session as a hidden
  ``identity_context`` control record.
- ``render_mode_notice`` carries a compact personality line per mode.
- ``suggest_next_steps`` exists only for interactive sessions in modes that allow it,
  and emits ``hotfix_next_steps`` without suspending the session.
"""

import os
import sys
import tempfile
import threading
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.conversation import INTERACTIVE_CONFIG, MODES, get_mode_spec, render_mode_notice
from hotfix_harness.conversation.modes import REPLY_REMINDER
from hotfix_harness.conversation.turns import visible_messages
from hotfix_harness.prompt.assemble import (
    IDENTITY_REFERENCE_DOCS,
    load_identity_doc,
    load_interactive_strategist_disposition,
)
from hotfix_harness.prompt.identity_router import match_identity_topics
from hotfix_harness.roles.strategist import StrategistSession

sys.path.insert(0, os.path.dirname(__file__))
from conversation_fixtures import ScriptedConversationLLM, _call, _final, _make_repo


def _session(tmp, llm, home, config=None, events=None):
    """Build a StrategistSession on ``llm`` with an isolated ``HOTFIX_HOME`` at ``home``."""
    return StrategistSession(
        cwd=tmp,
        llm_builder=lambda role=None: (
            llm,
            {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}},
        ),
        config=dict(config or INTERACTIVE_CONFIG),
        home_dir=home,
        emit_event=events.append if events is not None else None,
        cancel_event=threading.Event(),
        stream_events=False,
    )


def _identity_records(session):
    """Return the ``identity_context`` control records in the session memory."""
    out = []
    for msg in session.memory.get_msgs():
        if (msg.get("metadata") or {}).get("control") == "identity_context":
            out.append(msg)
    return out


class IdentityDocsTests(unittest.TestCase):
    """The shipped identity suite loads, stays mode-agnostic, and honors overrides."""

    def test_shipped_docs_load_and_soul_is_mode_agnostic(self):
        soul = load_identity_doc("SOUL.md")
        self.assertIn("Hotfix", soul)
        self.assertIn("James A. Rolfsen", soul)
        # SOUL.md rides in frozen Zone 1, so it must not name modes; modes live in Zone 4.
        # "Hotfix Coder" is the product name, not the Coder mode.
        lowered = soul.lower().replace("hotfix coder", "")
        for mode_id in MODES:
            self.assertNotIn(mode_id, lowered, "SOUL.md names mode %r" % mode_id)
        for name in IDENTITY_REFERENCE_DOCS:
            self.assertTrue(load_identity_doc(name), "Missing identity doc %s" % name)

    def test_home_override_wins_and_zero_byte_disables(self):
        with tempfile.TemporaryDirectory() as home:
            ident_dir = os.path.join(home, "prompt", "identity")
            os.makedirs(ident_dir)
            with open(os.path.join(ident_dir, "SOUL.md"), "w", encoding="utf-8") as handle:
                handle.write("Custom soul.")
            self.assertEqual(load_identity_doc("SOUL.md", home_dir=home), "Custom soul.")
            disposition = load_interactive_strategist_disposition(home_dir=home)
            self.assertTrue(disposition.endswith("Custom soul."))

            open(os.path.join(ident_dir, "SOUL.md"), "w").close()
            disposition = load_interactive_strategist_disposition(home_dir=home)
            self.assertNotIn("Custom soul.", disposition)
            self.assertIn("voice of **Hotfix**", disposition)


class Zone1IdentityTests(unittest.TestCase):
    """SOUL.md is in interactive Zone 1 for every mode, byte-identically, and never in eval."""

    def test_interactive_zone1_has_soul_identically_across_all_modes(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _make_repo(tmp)
            script = [("Turn %s" % mid, [_final("Done.")]) for mid in MODES]
            llm = ScriptedConversationLLM(script)
            sess = _session(tmp, llm, home)
            for mid in MODES:
                sess.set_mode(mid)
                sess.run_turn("Turn %s" % mid)
            system_prompts = [call["messages"][0]["content"] for call in llm.strategist_calls]
            self.assertEqual(len(system_prompts), len(MODES))
            self.assertIn("## Who you are", system_prompts[0])
            # The interactive Zone 1 cap must fit tools, role prompt, and SOUL.md untrimmed.
            self.assertNotIn("trimmed to zone cap", system_prompts[0])
            self.assertIn("overrides the defaults in this prompt", system_prompts[0])
            self.assertIn("## How you communicate", system_prompts[0])
            self.assertIn("self-customize", system_prompts[0])
            self.assertIn("three speeds", system_prompts[0])
            for text in system_prompts[1:]:
                self.assertEqual(text, system_prompts[0])

    def test_eval_strategist_never_sees_soul(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([("Fix", [_final("Done.")])])
            sess = _session(tmp, llm, home, config=DEFAULT_CONFIG)
            sess.run_turn("Fix")
            for call in llm.strategist_calls:
                joined = "\n".join(str(m.get("content") or "") for m in call["messages"])
                self.assertNotIn("## Who you are", joined)
            self.assertEqual(_identity_records(sess), [])
            joined = "\n".join(
                str(m.get("content") or "")
                for call in llm.strategist_calls
                for m in call["messages"]
            )
            self.assertNotIn("self-customize", joined)
            self.assertNotIn("three speeds", joined)


class IdentityRouterTests(unittest.TestCase):
    """Identity questions attach Tier 2 docs once per session; code questions never do."""

    def test_patterns_match_identity_questions_and_skip_code_questions(self):
        self.assertEqual(match_identity_topics("Who built you, and are you conscious?"), ["ORIGIN.md", "NATURE.md"])
        self.assertEqual(match_identity_topics("What do you believe makes good software?"), ["CRAFT.md"])
        self.assertEqual(match_identity_topics("How do your modes work?"), ["COLLABORATION.md"])
        for text in (
            "Who wrote this function?",
            "What are you doing in calc.py?",
            "What do you think about this code?",
            "How do modes work in this app?",
            "Fix the hotfix branch",
            "Add a tool to this function",
        ):
            self.assertEqual(match_identity_topics(text), [], text)
        for text in (
            "How do I make you my own?",
            "Can you customize yourself?",
            "Can you change your user interface?",
            "Can you evolve your harness?",
            "Can you add an MCP server for Linear?",
            "Can you create a new tool for me?",
            "Change your personality to be more terse",
        ):
            self.assertEqual(match_identity_topics(text), ["COLLABORATION.md"], text)

    def test_identity_doc_attached_once_and_hidden_from_transcript(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Who built you", [_final("James A. Rolfsen at Think.dev.")]),
                ("who made you again", [_final("Same answer.")]),
                ("Explain calc.py", [_final("It adds.")]),
            ])
            sess = _session(tmp, llm, home)
            sess.run_turn("Who built you?")
            sess.run_turn("Sorry, who made you again?")
            sess.run_turn("Explain calc.py")

            records = _identity_records(sess)
            self.assertEqual(len(records), 1)
            self.assertIn("@self/prompt/identity/ORIGIN.md", records[0]["content"])
            self.assertIn("Think.dev", records[0]["content"])

            first_call = "\n".join(str(m.get("content") or "") for m in llm.strategist_calls[0]["messages"])
            self.assertIn("@self/prompt/identity/ORIGIN.md", first_call)
            vis = visible_messages(sess.memory)
            self.assertEqual([m["role"] for m in vis], ["user", "assistant"] * 3)


class ModePersonalityTests(unittest.TestCase):
    """Every mode notice carries a compact personality line and ends with the reply reminder."""

    def test_personality_line_matches_spec_and_stays_compact(self):
        for mid in MODES:
            spec = get_mode_spec(mid)
            notice = render_mode_notice(mid)
            expected = "Personality: radar %s; next steps %s." % (
                "on" if spec["radar"] else "off",
                "on" if spec["next_steps"] else "off",
            )
            self.assertIn(expected, notice)
            # The reply discipline is restated last, where small models weigh it most.
            self.assertTrue(notice.endswith(REPLY_REMINDER), mid)
            # Zone 4 is capped at a few hundred tokens; the notice must stay well inside it.
            self.assertLess(len(notice.split()), 200, mid)
        self.assertFalse(get_mode_spec("planner")["next_steps"])
        self.assertTrue(get_mode_spec("coder")["radar"])
        self.assertFalse(get_mode_spec("breaker")["radar"])


def _chips_session(tmp, llm, home, events=None):
    """An interactive session whose client declared it can draw next-step chips."""
    sess = _session(tmp, llm, home, events=events)
    sess.client_capabilities = {"next_steps"}
    return sess


def _reply_with_steps(text, steps):
    """An assistant message that carries the reply text and the chips call together."""
    message = _call("n1", "suggest_next_steps", {"steps": steps})
    message["content"] = text
    return message


class SuggestNextStepsTests(unittest.TestCase):
    """suggest_next_steps is gated by profile, mode, and client, and never leaves a filler reply."""

    def test_tool_gating_by_profile_mode_and_client(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _make_repo(tmp)
            eval_sess = _session(tmp, ScriptedConversationLLM([]), home, config=DEFAULT_CONFIG)
            eval_sess.client_capabilities = {"next_steps"}
            self.assertNotIn("suggest_next_steps", [t.name for t in eval_sess.build_strategist_tools()])

            # A client that cannot draw chips (REPL, RPC, older interfaces) never gets the tool.
            plain = _session(tmp, ScriptedConversationLLM([]), home)
            plain.set_mode("coder")
            self.assertNotIn("suggest_next_steps", [t.name for t in plain.build_strategist_tools()])

            sess = _chips_session(tmp, ScriptedConversationLLM([]), home)
            for mid in MODES:
                sess.set_mode(mid)
                names = [t.name for t in sess.build_strategist_tools()]
                self.assertEqual("suggest_next_steps" in names, get_mode_spec(mid)["next_steps"], mid)

    def test_tool_alone_emits_event_and_the_reply_follows(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Explain calc", [
                    _call("n1", "suggest_next_steps", {"steps": ["Run the tests", "Run the tests", "  Add  a docstring "]}),
                    _final("calc.py adds two numbers."),
                ]),
            ])
            events = []
            sess = _chips_session(tmp, llm, home, events=events)
            result = sess.run_turn("Explain calc")
            self.assertFalse(sess.memory.is_suspended())
            self.assertIn("adds two numbers", result["reply"])
            step_events = [e for e in events if e.get("type") == "hotfix_next_steps"]
            self.assertEqual(len(step_events), 1)
            self.assertEqual(step_events[0]["steps"], ["Run the tests", "Add a docstring"])
            # Called with no reply yet, the result asks for one and forbids pointing at chips.
            tool_texts = [m["content"] for m in sess.memory.get_msgs() if m.get("role") == "tool"]
            self.assertTrue(any("Never mention" in text for text in tool_texts))

    def test_one_step_is_rejected_and_five_are_kept(self):
        """suggest_next_steps needs 2 to 5 distinct labels; one is not a choice."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _make_repo(tmp)
            events = []
            sess = _chips_session(tmp, ScriptedConversationLLM([]), home, events=events)
            tool = None
            for item in sess.build_strategist_tools():
                if item.name == "suggest_next_steps":
                    tool = item
                    break
            self.assertIsNotNone(tool)
            one = tool.fn(["Only this"])
            self.assertTrue(str(one).startswith("Error:"))
            self.assertEqual([e for e in events if e.get("type") == "hotfix_next_steps"], [])
            five = ["One", "Two", "Three", "Four", "Five", "Six"]
            kept = tool.fn(five)
            self.assertIn("5 next steps", kept)
            step_events = [e for e in events if e.get("type") == "hotfix_next_steps"]
            self.assertEqual(step_events[-1]["steps"], ["One", "Two", "Three", "Four", "Five"])

    def test_steps_riding_on_the_reply_end_the_turn_with_that_reply(self):
        """No second model call, so no "click the chips above" filler replaces the answer."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _make_repo(tmp)
            answer = "calc.py defines add(a, b) and a RATE constant."
            llm = ScriptedConversationLLM([
                ("Explain calc", [
                    _reply_with_steps(answer, ["Show the tests", "Explain RATE"]),
                    _final("Standing by - click one of the chips above."),
                ]),
            ])
            events = []
            sess = _chips_session(tmp, llm, home, events=events)
            result = sess.run_turn("Explain calc")
            self.assertEqual(result["reply"], answer)
            self.assertEqual(len(llm.strategist_calls), 1)
            self.assertEqual(visible_messages(sess.memory)[-1], {"role": "assistant", "content": answer})
            self.assertEqual(len([e for e in events if e.get("type") == "hotfix_next_steps"]), 1)

    def test_steps_beside_other_tools_keep_the_loop_going(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _make_repo(tmp)
            mixed = _reply_with_steps("Checking calc first.", ["Show the tests"])
            mixed["tool_calls"].append({"id": "r1", "name": "read_slice", "arguments": {"path": "calc.py"}})
            llm = ScriptedConversationLLM([
                ("Explain calc", [mixed, _final("calc.py adds two numbers.")]),
            ])
            sess = _chips_session(tmp, llm, home)
            result = sess.run_turn("Explain calc")
            self.assertIn("adds two numbers", result["reply"])
            self.assertEqual(len(llm.strategist_calls), 2)


class SelfCustomizeCatalogTests(unittest.TestCase):
    """The self-customize skill is interactive-only, so eval Zone 2 stays unchanged."""

    def test_interactive_zone2_lists_self_customize_and_eval_does_not(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _make_repo(tmp)
            interactive_llm = ScriptedConversationLLM([("Hello", [_final("Hi.")])])
            interactive = _session(tmp, interactive_llm, home)
            interactive.run_turn("Hello")
            interactive_text = "\n".join(
                str(m.get("content") or "")
                for m in interactive_llm.strategist_calls[0]["messages"]
            )
            self.assertIn("self-customize", interactive_text)
            self.assertIn("@self/prompt/skills_builtin/self-customize/SKILL.md", interactive_text)

            eval_llm = ScriptedConversationLLM([("Fix", [_final("Done.")])])
            eval_sess = _session(tmp, eval_llm, home, config=DEFAULT_CONFIG)
            eval_sess.run_turn("Fix")
            eval_text = "\n".join(
                str(m.get("content") or "")
                for m in eval_llm.strategist_calls[0]["messages"]
            )
            self.assertNotIn("self-customize", eval_text)
            self.assertIn("filesystem-recon", eval_text)


if __name__ == "__main__":
    unittest.main()
