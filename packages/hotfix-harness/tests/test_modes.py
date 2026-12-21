"""Slice 0 parity and mode-delivery tests for the seven interaction modes."""

import hashlib
import json
import os
import tempfile
import threading
import unittest

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.conversation import (
    INTERACTIVE_CONFIG,
    MODES,
    SessionEngine,
    canonical_mode,
    get_mode_spec,
    public_mode_catalog,
    render_mode_notice,
)
from hotfix_harness.conversation import store
from hotfix_harness.conversation.themes import build_palette
from hotfix_harness.conversation.turns import normalize_mode, render_plan_markdown, visible_messages
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.mmu.compiler import compile_four_zone_frame, prepare_wire_messages
from hotfix_harness.prompt.assemble import load_mode_card, load_role_disposition
from hotfix_harness.roles.strategist import StrategistSession

import sys
sys.path.insert(0, os.path.dirname(__file__))
from test_v4b_conversation import ScriptedConversationLLM, _call, _final, _make_repo


def _wire_digest(messages):
    """Return a deterministic SHA-256 hex digest of OpenAI wire messages."""
    payload = json.dumps(messages, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _eval_wire_messages(tmp_dir):
    """Compile a deterministic eval-profile Strategist frame and return wire messages."""
    store = ArtifactStore(tmp_dir)
    memory = MEMORY()
    disposition = load_role_disposition("strategist", zone1_frozen=True)
    role_spec = {"role": "strategist", "hop": 0, "disposition": disposition}
    memory.add_msg("user", "Investigate the failure in calc.py and fix it.")
    compiled, _, _ = compile_four_zone_frame(
        memory,
        role_spec=role_spec,
        contract_or_rules="Session: profile=eval, Mode: auto",
        runtime_tail={"current_step": 1, "max_steps": 24},
        config=DEFAULT_CONFIG,
        artifact_store=store,
    )
    return prepare_wire_messages(compiled, service="openai")


# Pinned at Slice 0 before any mode changes land; must stay identical across all slices.
PINNED_EVAL_FRAME_SHA256 = "44ed66c6b11a4c78bf07f9447bdb2b91a8cf2e4120490fe73bd9aa22925af05f"


class ModeSliceZeroTests(unittest.TestCase):
    """Pin eval-profile byte parity and expose the stale-Zone-2 mode-switch bug."""

    def test_eval_profile_frame_is_byte_identical(self):
        """Eval-profile Strategist frame compilation must never drift across mode slices."""
        with tempfile.TemporaryDirectory() as tmp:
            wire = _eval_wire_messages(tmp)
            digest = _wire_digest(wire)
            self.assertEqual(len(wire), 4)
            self.assertIn("Mode: auto", str(wire[1].get("content") or ""))
            self.assertNotIn("<live_tail>", str(wire[-1].get("content") or ""))
            if PINNED_EVAL_FRAME_SHA256 is not None:
                self.assertEqual(digest, PINNED_EVAL_FRAME_SHA256)

    def test_eval_strategist_zone2_keeps_mode_auto_line(self):
        """Eval-profile StrategistSession still emits ``Mode: auto`` in Zone 2."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([])
            session = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (
                    llm,
                    {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}},
                ),
                config=dict(DEFAULT_CONFIG),
                cancel_event=threading.Event(),
                stream_events=False,
            )
            zone2 = session._build_zone2_strategist_context("planned_dag")
            self.assertIn("Mode: auto", zone2)

    def test_mid_conversation_mode_switch_updates_next_model_call(self):
        """Switching mode mid-conversation must update what the Strategist sees on the next turn."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Check calc.py", [_final("Checked calc.py.")]),
                ("Explain calc.py", [_final("Explained calc.py.")]),
            ])
            session = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (
                    llm,
                    {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}},
                ),
                config=dict(INTERACTIVE_CONFIG),
                cancel_event=threading.Event(),
                stream_events=False,
            )
            session.run_turn("Check calc.py")
            session.set_mode("ask")
            session.run_turn("Explain calc.py")

            second_call_msgs = llm.strategist_calls[1]["messages"]
            joined = "\n".join(str(m.get("content") or "") for m in second_call_msgs).lower()
            self.assertTrue(
                "read-only" in joined or "edits and shell commands are disabled" in joined,
                "Second Strategist call did not receive read-only/ask guidance after set_mode.",
            )


class ModeCatalogTests(unittest.TestCase):
    """Verify the seven-mode catalog, alias mapping, and prompt-card loading."""

    def test_canonical_and_legacy_alias_mapping(self):
        """Legacy mode names map to canonical IDs; unknown modes default to coder."""
        self.assertEqual(canonical_mode("agent"), "coder")
        self.assertEqual(canonical_mode("auto"), "coder")
        self.assertEqual(canonical_mode("plan"), "planner")
        self.assertEqual(canonical_mode("ask"), "thinker")
        self.assertEqual(canonical_mode("bogus"), "coder")
        self.assertEqual(canonical_mode(""), "coder")
        for mid in MODES:
            self.assertEqual(canonical_mode(mid), mid)

    def test_eval_profile_preserves_legacy_modes(self):
        """Eval profile keeps legacy IDs unmapped and defaults unknown to auto."""
        self.assertEqual(normalize_mode("auto", profile="eval"), "auto")
        self.assertEqual(normalize_mode("agent", profile="eval"), "agent")
        self.assertEqual(normalize_mode("plan", profile="eval"), "plan")
        self.assertEqual(normalize_mode("ask", profile="eval"), "ask")
        self.assertEqual(normalize_mode("coder", profile="eval"), "auto")

    def test_all_seven_cards_load_and_stay_under_word_budget(self):
        """Every packaged mode card loads non-empty and stays under 180 words."""
        catalog = public_mode_catalog()
        self.assertEqual([c["id"] for c in catalog], list(MODES))
        self.assertEqual(len(catalog), 7)
        for item in catalog:
            card = load_mode_card(item["id"])
            self.assertTrue(card, "Missing card for %s" % item["id"])
            self.assertLess(len(card.split()), 180, "Card too long for %s" % item["id"])
            notice = render_mode_notice(item["id"])
            self.assertIn("## Session mode: %s" % item["label"], notice)
            self.assertIn(card, notice)

    def test_user_override_card_wins_over_packaged_card(self):
        """A user override under <HOTFIX_HOME>/prompt/modes/<id>.md replaces the packaged card."""
        with tempfile.TemporaryDirectory() as home:
            override_dir = os.path.join(home, "prompt", "modes")
            os.makedirs(override_dir, exist_ok=True)
            with open(os.path.join(override_dir, "thinker.md"), "w", encoding="utf-8") as handle:
                handle.write("Custom thinker override.")
            card = load_mode_card("thinker", home_dir=home)
            self.assertEqual(card, "Custom thinker override.")
            notice = render_mode_notice("thinker", home_dir=home)
            self.assertIn("## Session mode: Thinker (read only)", notice)
            self.assertIn("Custom thinker override.", notice)


class Zone4ModeDeliveryTests(unittest.TestCase):
    """Verify Zone 4 mode delivery, prefix invariance, transition records, guards, and timebox skip."""

    def _session(self, tmp, llm, extra_config=None):
        cfg = dict(INTERACTIVE_CONFIG)
        cfg.update(extra_config or {})
        return StrategistSession(
            cwd=tmp,
            llm_builder=lambda role=None: (
                llm,
                {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}},
            ),
            config=cfg,
            cancel_event=threading.Event(),
            stream_events=False,
        )

    def test_zone1_and_zone2_bytes_identical_across_unguarded_mode_switch(self):
        """Switching between Coder and Executor leaves Zone 1 and Zone 2 bytes identical while updating Zone 4."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Turn one", [_final("Done one.")]),
                ("Turn two", [_final("Done two.")]),
            ])
            sess = self._session(tmp, llm)
            sess.run_turn("Turn one")
            sess.set_mode("executor")
            sess.run_turn("Turn two")

            call1 = llm.strategist_calls[0]["messages"]
            call2 = llm.strategist_calls[1]["messages"]
            self.assertEqual(call1[0], call2[0])
            self.assertEqual(call1[1], call2[1])
            self.assertEqual(call1[2], call2[2])
            self.assertIn("Execute without interruption.", str(call2[-1].get("content") or ""))
            self.assertNotIn("Mode:", str(call1[1].get("content") or ""))

    def test_transition_control_record_injected_once_and_hidden_from_visible_transcript(self):
        """Mid-conversation switch injects one mode_switch control record hidden from visible_messages."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("First", [_final("Reply one.")]),
                ("Second", [_final("Reply two.")]),
                ("Third", [_final("Reply three.")]),
            ])
            sess = self._session(tmp, llm)
            sess.run_turn("First")
            sess.set_mode("thinker")
            sess.run_turn("Second")
            sess.run_turn("Third")

            controls = [
                m for m in sess.memory.get_msgs()
                if (m.get("metadata") or {}).get("control") == "mode_switch"
            ]
            self.assertEqual(len(controls), 1)
            self.assertIn("Session mode changed from Coder to Thinker", controls[0]["content"])
            vis = visible_messages(sess.memory)
            self.assertEqual([m["role"] for m in vis], ["user", "assistant", "user", "assistant", "user", "assistant"])

    def test_thinker_denies_edit_and_delegate_returns_mode_read_only(self):
        """Thinker denies mutating tools on every hop and delegate_task returns Error [MODE_READ_ONLY]."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Change calc", [
                    _call("d1", "delegate_task", {
                        "assignments": [{
                            "task_id": "T1",
                            "role": "builder",
                            "objective": "Edit calc.py",
                            "allowed_paths": ["calc.py"],
                        }],
                    }),
                    _final("Cannot edit in Thinker mode."),
                ]),
            ])
            sess = self._session(tmp, llm)
            sess.set_mode("thinker")
            self.assertEqual(sess.policy_engine.evaluate("edit", {})["decision"], "deny")
            sess.run_turn("Change calc")
            tool_msgs = [m for m in sess.memory.get_msgs() if m.get("role") == "tool"]
            self.assertTrue(any("Error [MODE_READ_ONLY]" in str(m.get("content") or "") for m in tool_msgs))

    def test_explorer_skips_interactive_soft_timebox_nudge(self):
        """Explorer and Executor suppress interactive soft timebox nudges."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Explore repo", [
                    _call("r1", "read_slice", {"path": "calc.py", "start_line": 1, "end_line": 5}),
                    _final("Explored."),
                ]),
            ])
            sess = self._session(tmp, llm, extra_config={"interactive_soft_checkin_s": 0.0001})
            sess.set_mode("explorer")
            sess.run_turn("Explore repo")
            controls = [
                m for m in sess.memory.get_msgs()
                if (m.get("metadata") or {}).get("control") == "interactive_timebox"
            ]
            self.assertEqual(controls, [])


class EngineAndSlashTests(unittest.TestCase):
    """Verify slash commands, mode_changed payloads, resume aliasing, and theme hues."""

    def _engine(self, tmp, llm=None, sessions_dir=None):
        cfg = dict(INTERACTIVE_CONFIG)
        sess = StrategistSession(
            cwd=tmp,
            llm_builder=lambda role=None: (
                llm or ScriptedConversationLLM([]),
                {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}},
            ),
            config=cfg,
            cancel_event=threading.Event(),
            stream_events=False,
        )
        return SessionEngine(sess, sessions_dir=sessions_dir)

    def test_slash_commands_and_legacy_aliases_switch_mode(self):
        """Each canonical slash command, /mode <name>, /mode listing, and legacy aliases work."""
        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine(tmp)
            events = []
            engine.add_listener(events.append)

            for mid in MODES:
                res = engine.handle_slash("/" + mid)
                self.assertEqual(engine.session.mode, mid)
                self.assertIn(get_mode_spec(mid)["label"], res["output"])

            self.assertEqual(engine.set_mode("ask"), "thinker")
            res = engine.handle_slash("/agent")
            self.assertEqual(engine.session.mode, "coder")
            self.assertIn("Mode: Coder", res["output"])

            res = engine.handle_slash("/mode")
            for mid in MODES:
                self.assertIn(mid, res["output"])
            self.assertIn("* coder", res["output"])

            res = engine.handle_slash("/mode breaker")
            self.assertEqual(engine.session.mode, "breaker")
            self.assertIn("Breaker", res["output"])

            mode_events = [e for e in events if e.get("type") == "mode_changed"]
            self.assertTrue(mode_events)
            last = mode_events[-1]
            self.assertEqual(last["label"], "Breaker")
            self.assertEqual(last["summary"], "Challenge and strengthen.")
            self.assertEqual(last["badge"], "")

    def test_saved_agent_session_resumes_as_coder(self):
        """Resuming an older saved session with mode='agent' normalizes to 'coder'."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            sdir = os.path.join(tmp, "sessions")
            engine = self._engine(tmp, sessions_dir=sdir)
            mem = MEMORY()
            mem.add_msg("user", "Hello")
            mem.add_msg("assistant", "Hi")
            store.save_session(sdir, tmp, "legacy_s1", mem, title="Legacy", mode="agent", turns=1)
            engine.load_session("legacy_s1")
            self.assertEqual(engine.session.mode, "coder")
            self.assertEqual(len(engine.state()["mode_catalog"]), 7)

    def test_theme_palettes_include_all_seven_mode_hues(self):
        """Every built-in theme palette defines mode_<id> for all seven modes."""
        palette = build_palette("slate-paper")
        for mid in MODES:
            self.assertIn("mode_" + mid, palette)


class PlannerToExecutorHandoffTests(unittest.TestCase):
    """Verify Planner -> Executor approval, legacy 'Build it', and optional plan sections."""

    def test_render_plan_markdown_old_and_new_signatures(self):
        """Old 4-arg call still works and new optional sections render when non-empty."""
        old_md = render_plan_markdown("Title", "Overview.", ["Step 1"], "Risk 1")
        self.assertIn("# Plan: Title", old_md)
        self.assertIn("## Risks", old_md)
        self.assertNotIn("## Decisions", old_md)

        new_md = render_plan_markdown(
            "Title",
            "Overview.",
            ["Step 1"],
            risks="Risk 1",
            decisions="Use Zone 4.",
            assumptions="Tests pass.",
            acceptance="All 7 modes work.",
        )
        self.assertIn("## Decisions\n\nUse Zone 4.", new_md)
        self.assertIn("## Assumptions\n\nTests pass.", new_md)
        self.assertIn("## Acceptance criteria\n\nAll 7 modes work.", new_md)

    def test_legacy_build_it_approves_plan_into_builder_with_control_record(self):
        """Legacy 'Build it' approval switches to executor and records plan_approved."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("Plan change", [
                    _call("p1", "propose_plan", {
                        "title": "Set RATE",
                        "overview": "Bump RATE.",
                        "steps": ["Edit calc.py"],
                        "decisions": "Keep it simple.",
                        "acceptance": "RATE == 2.",
                    }),
                    _final("Proposed."),
                ]),
                ("Build this plan", [_final("Built it.")]),
            ])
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
            engine.set_mode("planner")
            engine.submit("Plan change")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            plan_path = engine.plan_pending()
            self.assertTrue(plan_path)
            engine.submit("Build it")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            self.assertEqual(sess.mode, "coder")
            approved = [
                m for m in sess.memory.get_msgs()
                if (m.get("metadata") or {}).get("control") == "plan_approved"
            ]
            self.assertEqual(len(approved), 1)
            self.assertIn(plan_path, approved[0]["content"])


class OfferModeSwitchTests(unittest.TestCase):
    """Verify interactive-only offer_mode_switch tool and engine confirmation handling."""

    def test_offer_mode_switch_accept_and_decline_and_eval_absent(self):
        """Accepting switches mode and resumes; declining keeps current mode; absent in eval."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            eval_sess = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (
                    ScriptedConversationLLM([]),
                    {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}},
                ),
                config=dict(DEFAULT_CONFIG),
                cancel_event=threading.Event(),
                stream_events=False,
            )
            eval_tool_names = [t.name for t in eval_sess.build_strategist_tools()]
            self.assertNotIn("offer_mode_switch", eval_tool_names)

            llm = ScriptedConversationLLM([
                ("Do it now", [
                    _call("o1", "offer_mode_switch", {"mode": "coder", "reason": "Need edits."}),
                    _final("Not reached."),
                ]),
                ("Switch to Coder", [_final("Switched and done.")]),
                ("Stay in Thinker", [_final("Staying in Thinker.")]),
            ])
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
            engine.set_mode("thinker")
            engine.submit("Do it now")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            self.assertTrue(sess.memory.is_suspended())
            engine.answer("Switch to Coder")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            self.assertEqual(sess.mode, "coder")

            engine.set_mode("thinker")
            engine.submit("Do it now")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            engine.answer("Stay in Thinker")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            self.assertEqual(sess.mode, "thinker")


class LanguageLineTests(unittest.TestCase):
    """Verify Zone 4 reply-language directive, English byte-identity, and Zone 1/2 invariance."""

    def test_default_english_and_unknown_codes_are_byte_identical(self):
        """render_mode_notice with None, 'en', or unknown code is byte-identical to default."""
        for spec in public_mode_catalog():
            mid = spec["id"]
            base = render_mode_notice(mid)
            self.assertEqual(render_mode_notice(mid, language=None), base)
            self.assertEqual(render_mode_notice(mid, language="en"), base)
            self.assertEqual(render_mode_notice(mid, language="klingon"), base)

    def test_non_english_language_line_order_and_budget(self):
        """Language line sits after Personality and before Reply reminder, staying compact."""
        notice = render_mode_notice("coder", language="ja")
        lines = notice.splitlines()
        pers_idx = next(i for i, ln in enumerate(lines) if ln.startswith("Personality:"))
        lang_idx = next(i for i, ln in enumerate(lines) if ln.startswith("Language:"))
        reply_idx = next(i for i, ln in enumerate(lines) if ln.startswith("Reply:"))
        self.assertEqual(lang_idx, pers_idx + 1)
        self.assertEqual(reply_idx, lang_idx + 1)
        self.assertIn("Japanese", lines[lang_idx])
        self.assertLess(len(notice), 1200)

    def test_engine_set_language_updates_zone4_with_identical_zone1_and_zone2(self):
        """Switching language updates Zone 4 mode_notice while leaving Zone 1 and Zone 2 untouched."""
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM([
                ("first", [_final("ok")]),
                ("second", [_final("hai")]),
            ])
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
            engine.submit("first")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")
            engine.set_language("ja")
            engine.submit("second")
            self.assertTrue(engine.wait_idle(120), "turn did not finish")

            self.assertEqual(len(llm.strategist_calls), 2)
            msgs_en = llm.strategist_calls[0]["messages"]
            msgs_ja = llm.strategist_calls[1]["messages"]
            self.assertEqual(msgs_en[0]["content"], msgs_ja[0]["content"])
            user_en = "\n".join(str(m.get("content") or "") for m in msgs_en if m.get("role") == "user")
            user_ja = "\n".join(str(m.get("content") or "") for m in msgs_ja if m.get("role") == "user")
            self.assertNotIn("Language: reply to the user in Japanese", user_en)
            self.assertIn("Language: reply to the user in Japanese", user_ja)


if __name__ == "__main__":
    unittest.main()
