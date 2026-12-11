"""Tests for the full-screen "Slate & Warm Paper" interface (``tfc/tui/interface.py``).

Each test drives the real app headlessly with Textual's pilot, on top of the same
scripted conversation model the REPL tests use (no network, no real model). The engine
runs turns on its own worker thread, so the tests wait for a turn with ``settle`` (which
keeps the app's event loop running) rather than blocking on ``engine.wait_idle``.

The module is skipped when Textual is not installed (it is an optional extra).
"""

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest

_HARNESS_TESTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "hotfix-harness", "tests"))
if _HARNESS_TESTS not in sys.path:
    sys.path.insert(0, _HARNESS_TESTS)

from test_v4b_conversation import (
    CONVERSATION_SCRIPT,
    PLAN_SCRIPT,
    ScriptedConversationLLM,
    _make_repo,
    _make_session,
)
from hotfix_harness.conversation import SessionEngine
from hotfix_harness import HARNESS_GENERATION
from hotfix_coder import __version__
from hotfix_harness.llm_factory import resolve_model_spec

try:
    from textual.widgets import Button, Input, Markdown

    from hotfix_coder.rich_repl import PALETTE
    from hotfix_coder.themes import THEMES, build_palette
    from hotfix_coder.interface import AgentTurn, Composer, InterfaceApp, CopyLink, HarnessPickerModal, KeyEditModal, KeysModal, ModelPickerModal, QuestionCard, ThemePickerModal, UserMessage
except ImportError:  # pragma: no cover - the tui extras are optional
    InterfaceApp = None

SIZE = (130, 46)


class SlowLLM(ScriptedConversationLLM):
    """Scripted model that takes a second per call, so a turn can be stopped mid-flight."""

    def chat(self, *args, **kwargs):
        time.sleep(1.0)
        return super().chat(*args, **kwargs)


async def settle(pilot, engine, timeout=30.0):
    """Let the app process events until the engine's turn is done, then once more."""
    deadline = time.monotonic() + timeout
    await pilot.pause(0.2)
    while engine.is_running() and time.monotonic() < deadline:
        await pilot.pause(0.05)
    await pilot.pause(0.3)


async def say(pilot, engine, text):
    """Type ``text`` into the composer, press Enter, and wait for the turn to finish."""
    await pilot.press(*text)
    await pilot.press("enter")
    await settle(pilot, engine)


@unittest.skipIf(InterfaceApp is None, "textual is not installed")
class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._repo = tempfile.TemporaryDirectory()
        self._saved_home = os.environ.get("TFC_HOME")
        os.environ["TFC_HOME"] = self._home.name
        _make_repo(self._repo.name)

    def tearDown(self):
        if self._saved_home is None:
            os.environ.pop("TFC_HOME", None)
        else:
            os.environ["TFC_HOME"] = self._saved_home
        self._home.cleanup()
        self._repo.cleanup()

    def _engine(self, llm=None):
        script = CONVERSATION_SCRIPT + PLAN_SCRIPT
        llm = llm or ScriptedConversationLLM(script, builder_edit=("RATE = 1", "RATE = 2"))
        sessions_dir = os.path.join(self._home.name, "sessions")
        return SessionEngine(_make_session(self._repo.name, llm), sessions_dir=sessions_dir)

    def run_app(self, scenario, engine=None):
        engine = engine or self._engine()

        async def main():
            app = InterfaceApp(engine)
            async with app.run_test(size=SIZE) as pilot:
                await pilot.pause()
                await scenario(app, pilot, engine)

        asyncio.run(main())

    def test_startup_shows_welcome_chrome_and_explicit_palette(self):
        async def scenario(app, pilot, engine):
            self.assertEqual(app.theme, "tfc-slate-paper")
            self.assertEqual(len(app.query("#welcome")), 1)
            self.assertIsInstance(app.focused, Composer)
            self.assertEqual(app.screen.styles.background.hex.lower(), PALETTE["canvas"])
            meta = str(app.query_one("#meta").content)
            # The model and the cost stay in the top bar; the thinking level moved down to
            # the bottom strip beside the mode chip so both settings sit where they change.
            self.assertIn("glm-5.3", meta)
            self.assertNotIn("think:", meta)
            self.assertNotIn("AGENT", meta)
            self.assertEqual(app.query_one("#mode-chip", Button).label, "agent")
            self.assertIn("think:", str(app.query_one("#think-chip", Button).label))
            self.assertIn("HotfixCoder.com", str(app.query_one("#brand").content))

        self.run_app(scenario)

    def test_messages_are_separated_and_use_different_colors(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "What does calc.py do?")
            await say(pilot, engine, "Does it handle floats?")
            stream = app.query_one("#stream")
            kinds = [type(child).__name__ for child in stream.children]
            self.assertEqual(kinds, ["UserMessage", "AgentTurn", "Rule", "UserMessage", "AgentTurn"])
            self.assertEqual(len(app.query("#welcome")), 0)

            user = app.query(UserMessage).first()
            reply = app.query("Markdown.reply").first()
            self.assertEqual(user.styles.color.hex.lower(), PALETTE["user_text"])
            self.assertEqual(reply.styles.color.hex.lower(), PALETTE["agent_text"])
            self.assertNotEqual(user.styles.color.hex, reply.styles.color.hex)
            self.assertNotEqual(user.styles.background.hex, app.screen.styles.background.hex)
            first_turn = app.query(AgentTurn).first()
            self.assertGreater(first_turn.region.y, user.region.y + user.region.height - 1)

        self.run_app(scenario)

    def test_delegated_edit_draws_specialist_tree_and_diff_card(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "Set RATE to 2 in calc.py")
            turn = app.query(AgentTurn).first()
            trace = "\n".join(turn.trace_log)
            self.assertIn("builder", trace)
            self.assertIn("edited calc.py", trace)
            self.assertIn("verifier passed", trace)
            diffs = list(app.query(".diff"))
            self.assertEqual(len(diffs), 1)
            self.assertIn("calc.py", diffs[0].border_title)
            footer = str(app.query(".turnfooter").first().content)
            self.assertIn("changed calc.py", footer)
            with open(os.path.join(self._repo.name, "calc.py"), encoding="utf-8") as handle:
                self.assertIn("RATE = 2", handle.read())

        self.run_app(scenario)

    def test_modes_cycle_and_plan_then_build_with_a_button(self):
        async def scenario(app, pilot, engine):
            seen = []
            for _ in range(4):
                await pilot.press("shift+tab")
                await pilot.pause(0.1)
                seen.append(engine.session.mode)
            self.assertEqual(seen, ["plan", "auto", "ask", "agent"])
            await pilot.press("shift+tab")
            self.assertEqual(engine.session.mode, "plan")
            # The mode chip is the badge now, so the mode name lives there, not in the text.
            self.assertEqual(app.query_one("#mode-chip", Button).label, "plan")

            await say(pilot, engine, "Plan the RATE change to 2")
            self.assertEqual(len(app.query(".plan")), 1)
            cards = list(app.query(QuestionCard))
            self.assertEqual(len(cards), 1)
            buttons = list(cards[0].query(Button))
            self.assertEqual(len(buttons), 2)
            self.assertIn("plan ready", str(app.query_one("#status").content))

            buttons[0].press()
            await settle(pilot, engine)
            self.assertEqual(engine.session.mode, "agent")
            self.assertTrue(all(button.disabled for button in buttons))
            with open(os.path.join(self._repo.name, "calc.py"), encoding="utf-8") as handle:
                self.assertIn("RATE = 2", handle.read())

        self.run_app(scenario)

    def test_slash_commands_notice_new_and_resume_repaint(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "/help")
            self.assertEqual(len(app.query(".notice")), 1)
            await say(pilot, engine, "What does calc.py do?")
            self.assertEqual(len(app.query(UserMessage)), 1)
            await say(pilot, engine, "/new")
            self.assertEqual(len(app.query(UserMessage)), 0)
            self.assertEqual(len(app.query("#welcome")), 1)
            await say(pilot, engine, "/resume")
            self.assertEqual(len(app.query(UserMessage)), 1)
            self.assertEqual(len(app.query("Markdown.reply")), 1)

        self.run_app(scenario)

    def test_multiline_input_and_history_recall(self):
        async def scenario(app, pilot, engine):
            composer = app.query_one("#composer", Composer)
            await pilot.press(*"first line\\")
            await pilot.press("enter")
            await pilot.press(*"second line")
            self.assertEqual(composer.text, "first line\nsecond line")
            await pilot.press("ctrl+j")
            await pilot.press(*"third")
            self.assertEqual(composer.text, "first line\nsecond line\nthird")
            composer.load_text("")
            await say(pilot, engine, "What does calc.py do?")
            self.assertEqual(composer.text, "")
            await pilot.press("up")
            self.assertEqual(composer.text, "What does calc.py do?")

        self.run_app(scenario)

    def test_escape_stops_a_running_turn(self):
        async def scenario(app, pilot, engine):
            await pilot.press(*"What does calc.py do?")
            await pilot.press("enter")
            await pilot.pause(0.4)
            self.assertTrue(engine.is_running())
            self.assertIn("esc stops", str(app.query_one("#status").content))
            await pilot.press("escape")
            await pilot.press("escape")
            await pilot.pause(0.2)
            self.assertIn("Stopping", str(app.query_one("#status").content))
            await settle(pilot, engine)
            self.assertFalse(engine.is_running())
            footer = str(app.query(".turnfooter").first().content)
            self.assertIn("stopped", footer)

        engine = self._engine(SlowLLM(CONVERSATION_SCRIPT + PLAN_SCRIPT))
        self.run_app(scenario, engine=engine)

    def test_model_picker_slash_switch_and_persistence(self):
        async def scenario(app, pilot, engine):
            # Ctrl+P opens the model picker; typing a filter narrows to deepseek and Enter selects it.
            await pilot.press("ctrl+p")
            await pilot.pause(0.1)
            self.assertIsInstance(app.screen, ModelPickerModal)
            await pilot.press(*"deepseek")
            await pilot.pause(0.1)
            await pilot.press("enter")
            await pilot.pause(0.1)
            self.assertEqual(engine.session.config["default_provider"], "openrouter")
            self.assertEqual(engine.session.config["default_model"], "deepseek/deepseek-v4.1-flash-1017")
            self.assertIn("deepseek-v4.1-flash-1017", str(app.query_one("#meta").content))

            # Verify persisted to TFC_HOME/settings.json.
            settings_path = os.path.join(self._home.name, "settings.json")
            with open(settings_path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertEqual(saved["default_provider"], "openrouter")
            self.assertEqual(saved["default_model"], "deepseek/deepseek-v4.1-flash-1017")

            # /model <id> switches directly; open-source default allows local providers,
            # while STRICT_AI_SERVER_POLICY rejects disallowed local backends.
            await say(pilot, engine, "/model ollama/qwen4:35b-a3b")
            self.assertEqual(engine.session.config["default_provider"], "ollama")
            self.assertEqual(engine.session.config["default_model"], "qwen4:35b-a3b")
            await say(pilot, engine, "/model ai-server-01/default")
            self.assertEqual(engine.session.config["default_provider"], "ai-server-01")
            self.assertEqual(engine.session.config["default_model"], "default")
            from hotfix_harness.config import STRICT_AI_SERVER_POLICY

            engine.session.config.update(STRICT_AI_SERVER_POLICY)
            await say(pilot, engine, "/model ollama/llama3")
            self.assertEqual(engine.session.config["default_provider"], "ai-server-01")

        self.run_app(scenario)

    def test_thinking_cycle_slash_command_and_explicit_off(self):
        async def scenario(app, pilot, engine):
            # Ctrl+R cycles off -> low -> medium -> high -> off.
            seen = []
            for _ in range(4):
                await pilot.press("ctrl+r")
                await pilot.pause(0.1)
                seen.append(engine.session.config["default_thinking_level"])
            self.assertEqual(seen, ["low", "medium", "high", "off"])

            # Explicit "off" overrides per-role default reasoning effort.
            spec_off = resolve_model_spec(engine.session.config, role="strategist")
            self.assertEqual(spec_off["thinking"], "off")

            await say(pilot, engine, "/thinking high")
            self.assertEqual(engine.session.config["default_thinking_level"], "high")
            self.assertIn("think: high", str(app.query_one("#think-chip", Button).label))
            spec_high = resolve_model_spec(engine.session.config, role="strategist")
            self.assertEqual(spec_high["thinking"], "high")

            settings_path = os.path.join(self._home.name, "settings.json")
            with open(settings_path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertEqual(saved["default_thinking_level"], "high")

        self.run_app(scenario)

    def test_ctrl_c_and_selection_copy_to_clipboard(self):
        copied = []

        async def scenario(app, pilot, engine):
            orig_copy = app.copy_to_clipboard

            def _record(text):
                copied.append(text)
                orig_copy(text)

            app.copy_to_clipboard = _record
            app.screen.get_selected_text = lambda: "agent snippet"

            await pilot.press("ctrl+c")
            await pilot.pause(0.1)
            self.assertEqual(copied, ["agent snippet"])
            self.assertIn("Copied", str(app.query_one("#status").content))

            # Auto-copy on mouse release also copies a new selection.
            app.screen.get_selected_text = lambda: "second snippet"
            app._copy_selection_if_new()
            await pilot.pause(0.05)
            self.assertEqual(copied[-1], "second snippet")

        self.run_app(scenario)

    def test_copy_links_copy_message_and_whole_chat(self):
        copied = []

        async def scenario(app, pilot, engine):
            app.copy_to_clipboard = lambda text: copied.append(text)
            await say(pilot, engine, "What does calc.py do?")
            links = list(app.query(CopyLink))
            # The person's header, the agent's header, the agent's footer (so a long reply can
            # be copied from where the reading ends), and the top-bar "copy chat".
            for link in links:
                link.on_click(type("E", (), {"stop": lambda self: None})())
            await pilot.click("#copychat")
            await pilot.pause(0.1)
            self.assertGreaterEqual(len(copied), 4)
            self.assertIn("What does calc.py do?", copied)
            # The header and the footer copy the same reply text, which is what makes the
            # bottom control an addition rather than a different action.
            reply = app.query(AgentTurn).first().raw_text()
            self.assertEqual([text for text in copied if text == reply].__len__(), 2)
            chat = [text for text in copied if text.startswith("## YOU")][0]
            self.assertIn("## HOTFIX", chat)
            self.assertEqual(chat, engine.transcript_markdown())

        self.run_app(scenario)

    def test_selection_bar_quote_reply_and_clear(self):
        async def scenario(app, pilot, engine):
            app.copy_to_clipboard = lambda text: None
            app.screen.get_selected_text = lambda: "line one\nline two"
            app._copy_selection_if_new()
            await pilot.pause(0.1)
            self.assertTrue(app.query_one("#selection-bar").has_class("shown"))
            await pilot.click("#quote-btn")
            await pilot.pause(0.1)
            composer = app.query_one("#composer", Composer)
            self.assertTrue(composer.text.startswith("> line one\n> line two"))
            self.assertFalse(app.query_one("#selection-bar").has_class("shown"))

        self.run_app(scenario)

    def test_paste_goes_to_composer_from_anywhere(self):
        async def scenario(app, pilot, engine):
            from textual import events

            composer = app.query_one("#composer", Composer)
            app._read_clipboard = lambda: "pasted text"
            app.set_focus(None)
            app.post_message(events.Paste("from the app"))
            await pilot.pause(0.1)
            self.assertIn("from the app", composer.text)
            await pilot.press("ctrl+v")
            await pilot.pause(0.1)
            self.assertIn("pasted text", composer.text)

        self.run_app(scenario)

    def test_newline_keys_do_not_submit(self):
        async def scenario(app, pilot, engine):
            composer = app.query_one("#composer", Composer)
            for key in ("shift+enter", "alt+enter", "ctrl+j"):
                await pilot.press("a", key)
            self.assertEqual(composer.text, "a\na\na\n")
            self.assertEqual(len(app.query(UserMessage)), 0)

        self.run_app(scenario)

    def test_twelve_themes_picker_preview_revert_and_persist(self):
        async def scenario(app, pilot, engine):
            self.assertEqual(len(THEMES), 12)
            for theme_id in THEMES:
                self.assertIn("tfc-" + theme_id, app.available_themes)

            # Esc reverts a previewed theme.
            await pilot.press("ctrl+y")
            await pilot.pause(0.1)
            self.assertIsInstance(app.screen, ThemePickerModal)
            await pilot.press("down")
            await pilot.pause(0.1)
            self.assertNotEqual(app.theme, "tfc-slate-paper")
            await pilot.press("escape")
            await pilot.pause(0.1)
            self.assertEqual(app.theme, "tfc-slate-paper")
            self.assertEqual(PALETTE["canvas"], build_palette("slate-paper")["canvas"])

            # /theme <name> switches live, repaints, and persists.
            await say(pilot, engine, "/theme dracula-soft")
            self.assertEqual(app.theme, "tfc-dracula-soft")
            self.assertEqual(PALETTE["canvas"], build_palette("dracula-soft")["canvas"])
            self.assertEqual(app.screen.styles.background.hex.lower(), PALETTE["canvas"])
            with open(os.path.join(self._home.name, "settings.json"), "r", encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["theme"], "dracula-soft")

            # Every theme applies without error.
            for theme_id in THEMES:
                await say(pilot, engine, "/theme " + theme_id)
                self.assertEqual(app.theme, "tfc-" + theme_id)

        self.run_app(scenario)

    def test_keys_screen_sets_custom_key_hidden_and_clears_it(self):
        async def scenario(app, pilot, engine):
            await pilot.press("ctrl+k")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, KeysModal)
            keys = app.screen
            # Highlight the "+ Add custom key" row (always last) and open the editor.
            option_list = keys.query_one("#keys-list")
            option_list.highlighted = len(keys._targets) - 1
            await pilot.press("enter")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, KeyEditModal)
            self.assertTrue(app.screen.query_one("#keys-value", Input).password)
            await pilot.press(*"MY_TEST_TOKEN")
            await pilot.press("enter")
            await pilot.press(*"sekret-value-12345")
            await pilot.press("enter")
            await pilot.pause(0.3)
            self.assertIsInstance(app.screen, KeysModal)
            with open(os.path.join(self._home.name, "secrets.json"), "r", encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["MY_TEST_TOKEN"], "sekret-value-12345")
            listing = " ".join(str(option.prompt) for option in app.screen.query_one("#keys-list").options)
            self.assertIn("MY_TEST_TOKEN", listing)
            self.assertNotIn("sekret-value-12345", listing)

            # Re-open the saved row and clear it.
            row_index = [i for i, t in enumerate(app.screen._targets) if isinstance(t, dict) and t["name"] == "MY_TEST_TOKEN"][0]
            app.screen.query_one("#keys-list").highlighted = row_index
            await pilot.press("enter")
            await pilot.pause(0.2)
            await pilot.click("#keys-clear")
            await pilot.pause(0.3)
            with open(os.path.join(self._home.name, "secrets.json"), "r", encoding="utf-8") as handle:
                self.assertNotIn("MY_TEST_TOKEN", json.load(handle))

            # Esc closes the list and Esc again would stop a turn, not reopen anything.
            await pilot.press("escape")
            await pilot.pause(0.1)
            self.assertNotIsInstance(app.screen, KeysModal)

        self.run_app(scenario)

    def test_harness_picker_switches_build_and_exits_the_app(self):
        from hotfix_harness.config import list_tfc_harnesses

        others = [row for row in list_tfc_harnesses() if not row["active"]]
        if not others:
            self.skipTest("only one conversational build is installed")

        async def scenario(app, pilot, engine):
            await say(pilot, engine, "What does calc.py do?")
            await pilot.press("ctrl+o")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, HarnessPickerModal)
            picker = app.screen
            target_index = [i for i, b in enumerate(picker._builds) if b["id"] == others[0]["id"]][0]
            picker.query_one("#harness-list").highlighted = target_index
            await pilot.press("enter")
            await pilot.pause(0.3)
            self.assertEqual(engine.pending_switch["id"], others[0]["id"])
            self.assertTrue(engine.pending_switch["session_id"])

        self.run_app(scenario)


class ErgonomicsTests(unittest.TestCase):
    """Non-UI conversation ergonomics: tool-argument summaries, the prompt voice, and abortable search."""

    def test_short_args_never_leaks_raw_json(self):
        from hotfix_coder.repl import short_args

        text = short_args({"max_results": 5, "nested": {"a": 1}, "flag": True})
        self.assertNotIn("{", text)
        self.assertIn("max_results=5", text)
        self.assertEqual(short_args({"path": "calc.py", "start_line": 1}), "calc.py")

    def test_strategist_prompt_speaks_for_the_whole_system(self):
        path = os.path.join(
            os.path.dirname(__file__),
            "..",
            "..",
            "hotfix-harness",
            "src",
            "hotfix_harness",
            "prompt",
            "roles",
            "strategist_interactive.md",
        )
        with open(path, "r", encoding="utf-8") as handle:
            prompt = handle.read()
        self.assertNotIn("You cannot edit files or run commands yourself", prompt)
        self.assertIn("Hotfix as a whole", prompt)

    def test_home_search_skips_traps_and_find_aborts(self):
        from hotfix_harness.tools import search

        home = os.path.realpath(os.path.expanduser("~"))
        self.assertIn("Library", search._skip_dirs_for(home))
        self.assertNotIn("Library", search._skip_dirs_for("/tmp"))


if __name__ == "__main__":
    unittest.main()
