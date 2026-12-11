"""Tests for the TUI polish pass: versions, chips, settings, logs, timestamps, code copy.

These cover the surface added on top of the base interface in ``test_v4b_interface``:

- both versions always visible on the top bar;
- the mode and thinking chips in the bottom strip, with the mode chip opening a picker;
- the wide reading column;
- local timestamps under both sides of an exchange, plus the per-turn event stamp;
- collapsed reasoning that opens on request;
- one-click copy for each fenced code block;
- the tabbed Settings modal behind Ctrl+S and the ``settings`` link;
- the stamped event log behind Ctrl+L and the ``logs`` link, including a filter by stamp;
- the metadata export, as a clipboard payload.

Everything is driven through the real app with Textual's pilot, on the scripted model from
the harness tests, so no network or live model is involved.
"""

import asyncio
import json
import os
import re
import sys
import tempfile
import time
import unittest

_HARNESS_TESTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "hotfix-harness", "tests"))
if _HARNESS_TESTS not in sys.path:
    sys.path.insert(0, _HARNESS_TESTS)

from test_v4b_conversation import (
    CONVERSATION_SCRIPT,
    ScriptedConversationLLM,
    _final,
    _make_repo,
    _make_session,
)

from hotfix_harness import HARNESS_GENERATION
from hotfix_harness.conversation import SessionEngine
from hotfix_coder import __version__

try:
    from textual.widgets import Button, Input

    from hotfix_coder.interface import (
        COLUMN_WIDTH,
        ActionLink,
        AgentTurn,
        CodeBlockCard,
        Composer,
        CopyLink,
        InterfaceApp,
        ThoughtGroup,
        TraceGroup,
        TurnFooter,
        UserMessage,
        is_newline_key,
    )
    from hotfix_coder.panels import LogsModal, ModePickerModal, SettingsModal, local_time
    from hotfix_coder.surface import split_markdown_fences
except ImportError:  # pragma: no cover - the tui extras are optional
    InterfaceApp = None

SIZE = (200, 50)
STAMP_RE = re.compile(r"^[0-9A-Za-z]{16}$")
TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

# A reply with two fenced blocks and prose between them, which is the shape the code-copy
# feature exists for: a person reading three snippets copies the one they mean.
CODE_REPLY = (
    "Here is the change.\n\n"
    "```python\nRATE = 2\n```\n\n"
    "And the check:\n\n"
    "```bash\npython -c 'import calc'\n```\n"
)
CODE_SCRIPT = [("fenced reply", [_final(CODE_REPLY)])]


async def settle(pilot, engine, timeout=40.0):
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
class PolishTests(unittest.TestCase):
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

    def _engine(self, script=None):
        llm = ScriptedConversationLLM(script or CONVERSATION_SCRIPT)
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

    # ------------------------------------------------------------------ layout

    def test_reading_column_is_restored_to_108_and_keeps_side_padding(self):
        async def scenario(app, pilot, engine):
            self.assertEqual(COLUMN_WIDTH, 108)
            await say(pilot, engine, "What does calc.py do?")
            user = app.query(UserMessage).first()
            self.assertLessEqual(user.size.width, 108)
            self.assertLess(user.size.width, app.size.width)
            self.assertGreater(user.region.x, 0)

        self.run_app(scenario)

    def test_trace_rows_are_separated_from_the_reply_by_a_blank_line(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "Set RATE to 2 in calc.py")
            turn = app.query(AgentTurn).first()
            group = turn.query(TraceGroup).last()
            self.assertGreater(group.styles.margin.bottom, 0)

        self.run_app(scenario)

    # ------------------------------------------------------------------ top bar & versions

    def test_minimalist_top_bar_shows_hotfixcoder_and_moves_versions_to_settings(self):
        async def scenario(app, pilot, engine):
            brand = str(app.query_one("#brand").content)
            self.assertIn("HotfixCoder.com", brand)
            self.assertEqual(len(app.query("#versions")), 0)
            ctx = app.settings_context()
            self.assertIn(__version__, ctx["versions"]["hotfix coder"])
            self.assertIn(HARNESS_GENERATION, ctx["versions"]["hotfix harness"])

        self.run_app(scenario)

    def test_top_right_buttons_are_ordered_and_open_settings(self):
        from textual.widgets import Button

        async def scenario(app, pilot, engine):
            actions = app.query_one("#actions")
            button_ids = [btn.id for btn in actions.query(Button)]
            self.assertEqual(button_ids, ["opensettings", "openlogs", "copychat"])
            await pilot.click("#opensettings")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, SettingsModal)
            await pilot.click("#settings-close")
            await pilot.pause(0.2)
            self.assertNotIsInstance(app.screen, SettingsModal)

        self.run_app(scenario)

    def test_shortcuts_button_opens_modal_and_attribution_is_present(self):
        from hotfix_coder.panels import ShortcutsModal

        async def scenario(app, pilot, engine):
            attr = str(app.query_one("#attribution").content)
            self.assertIn("Made with love by James Rolfsen", attr)
            await pilot.click("#shortcuts-btn")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, ShortcutsModal)
            await pilot.click("#shortcuts-close")
            await pilot.pause(0.2)
            self.assertNotIsInstance(app.screen, ShortcutsModal)

        self.run_app(scenario)

    def test_backdrop_click_dismisses_modal(self):
        from hotfix_coder.panels import ModePickerModal

        async def scenario(app, pilot, engine):
            await pilot.click("#mode-chip")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, ModePickerModal)
            modal = app.screen
            modal.on_click(type("E", (), {"widget": modal, "stop": lambda self: None})())
            await pilot.pause(0.2)
            self.assertNotIsInstance(app.screen, ModePickerModal)

        self.run_app(scenario)

    def test_turn_footer_order_and_clickable_trace_id(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "What does calc.py do?")
            turn = app.query(AgentTurn).first()
            trace_link = turn.query_one(".tracelink")
            self.assertTrue(str(trace_link.content).startswith("Trace: "))
            foot_text = str(turn.query_one(".turnfooter").content)
            self.assertIn("turn", foot_text)
            self.assertIn("session", foot_text)
            self.assertLess(foot_text.index("turn"), foot_text.index("session"))

        self.run_app(scenario)

    # ------------------------------------------------------------------ chips

    def test_mode_chip_opens_the_mode_picker_and_applies_the_choice(self):
        async def scenario(app, pilot, engine):
            chip = app.query_one("#mode-chip", Button)
            self.assertEqual(chip.label, "agent")
            chip.press()
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, ModePickerModal)
            picker = app.screen
            picker.query_one("#mode-list").highlighted = 1
            await pilot.press("enter")
            await pilot.pause(0.2)
            self.assertEqual(engine.session.mode, "plan")
            self.assertEqual(app.query_one("#mode-chip", Button).label, "plan")

        self.run_app(scenario)

    def test_thinking_chip_cycles_the_level(self):
        async def scenario(app, pilot, engine):
            chip = app.query_one("#think-chip", Button)
            self.assertIn("off", str(chip.label))
            chip.press()
            await pilot.pause(0.2)
            self.assertEqual(engine.session.config["default_thinking_level"], "low")
            self.assertIn("think: low", str(app.query_one("#think-chip", Button).label))

        self.run_app(scenario)

    # ------------------------------------------------------------------ timestamps and stamps

    def test_every_message_carries_a_local_timestamp_and_the_turn_its_stamp(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "What does calc.py do?")
            user = app.query(UserMessage).first()
            self.assertRegex(user.timestamp, TIME_RE)
            stamp_line = str(user.query(".msgtime").first().content)
            self.assertRegex(stamp_line, TIME_RE)
            footer = str(app.query(".turnfooter").first().content)
            trace_label = str(app.query(".tracelink").first().content)
            # The footer ends with the clickable Trace: <16-char-id> link, so a person can copy it.
            ids = [token for token in trace_label.split() if STAMP_RE.match(token)]
            self.assertTrue(ids, trace_label)
            logged = engine.log_events()
            turn_events = [event for event in logged if event.get("type") == "hotfix_turn_result"]
            self.assertIn(turn_events[-1]["event_id"], ids)
            self.assertIn(turn_events[-1]["local_time"], footer)

        self.run_app(scenario)

    def test_event_ids_sort_and_decode_to_their_time(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "What does calc.py do?")
            events = engine.log_events()
            self.assertGreater(len(events), 2)
            ids = [event["event_id"] for event in events]
            self.assertTrue(all(STAMP_RE.match(value) for value in ids), ids)
            # Within one turn the stamps must be non-decreasing in their time prefix; the
            # exact order inside a tenth of a millisecond comes from the float ``ts``.
            prefixes = [value[:8] for value in ids]
            self.assertEqual(prefixes, sorted(prefixes))
            stamps = [event["ts"] for event in events]
            self.assertEqual(stamps, sorted(stamps))

        self.run_app(scenario)

    def test_a_resumed_session_redraws_the_same_timestamps_and_stamps(self):
        """History comes from the log, so a redrawn reply keeps the stamp already quoted.

        This is the property that makes an event id worth copying: the id a person sent to
        someone still names that turn after the app restarts and repaints it from disk.
        """
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "What does calc.py do?")
            first_trace = str(app.query(".tracelink").first().content)
            first_user = app.query(UserMessage).first().timestamp
            turn_event = engine.turn_event(1)
            self.assertIn(turn_event["event_id"], first_trace)

            # Reopen the same session the way /resume does: history is rebuilt from memory
            # plus the log, with no live turn state at all.
            await app._rebuild_history()
            await pilot.pause(0.2)
            rebuilt_footer = str(app.query(".turnfooter").first().content)
            rebuilt_trace = str(app.query(".tracelink").first().content)
            rebuilt_user = app.query(UserMessage).first().timestamp
            self.assertIn(turn_event["event_id"], rebuilt_trace)
            self.assertEqual(rebuilt_user, first_user)
            self.assertIn(turn_event["local_time"], rebuilt_footer)

        self.run_app(scenario)

    # ------------------------------------------------------------------ reasoning

    def test_reasoning_is_collapsed_until_opened(self):
        async def scenario(app, pilot, engine):
            app._begin_turn("what does calc do")
            await pilot.pause(0.1)
            # Feed the reasoning deltas the way the engine does: thinking-channel updates
            # that only accumulate into a buffer until the timer drains them.
            app._on_engine_event({"type": "message_update", "hop": 0, "channel": "thinking", "delta": "look at calc"})
            app._on_engine_event({"type": "message_update", "hop": 0, "channel": "thinking", "delta": ".py"})
            app._flush_thinking()
            await pilot.pause(0.2)
            groups = list(app.query(ThoughtGroup))
            self.assertEqual(len(groups), 1)
            group = groups[0]
            self.assertTrue(group.query(".thought-body").first().has_class("collapsed"))
            self.assertIn("Thought", str(group.query(".thought-header").first().content))
            group.toggle()
            await pilot.pause(0.1)
            self.assertFalse(group.query(".thought-body").first().has_class("collapsed"))
            self.assertEqual(group.thought_text, "look at calc.py")

        self.run_app(scenario)

    # ------------------------------------------------------------------ code copy

    def test_each_fenced_block_gets_its_own_copy_control(self):
        copied = []

        async def scenario(app, pilot, engine):
            app.copy_to_clipboard = lambda text: copied.append(text)
            await say(pilot, engine, "fenced reply")
            cards = list(app.query(CodeBlockCard))
            self.assertEqual(len(cards), 2)
            self.assertEqual(cards[0].lang, "python")
            self.assertIn("RATE = 2", cards[0].code)
            self.assertEqual(cards[1].lang, "bash")
            for card in cards:
                link = card.query(CopyLink).first()
                link.on_click(type("E", (), {"stop": lambda self: None})())
            self.assertIn("RATE = 2\n", copied)
            self.assertIn("python -c 'import calc'\n", copied)
            # The whole-message copy still has the original fences, so nothing was lost.
            turn = app.query(AgentTurn).first()
            self.assertIn("```python", turn.raw_text())

        self.run_app(scenario, engine=self._engine(CODE_SCRIPT))

    def test_surface_split_keeps_a_reply_without_fences_intact(self):
        parts = split_markdown_fences("Just words, no code.")
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["kind"], "prose")
        self.assertEqual(parts[0]["text"], "Just words, no code.")
        mixed = split_markdown_fences("before\n```\nx\n```\nafter")
        self.assertEqual([part["kind"] for part in mixed], ["prose", "code", "prose"])
        self.assertEqual(mixed[1]["code"], "x\n")

    # ------------------------------------------------------------------ newline keys

    def test_input_guard_clears_flow_control_and_restores_it(self):
        """Ctrl+S must reach the app as a key, not freeze the terminal as XOFF.

        Proven on a real pty rather than reasoned about: the guard clears IXON/IXOFF while the
        interface runs and puts the exact original attributes back on exit, so the person's
        next shell command behaves.
        """
        import pty
        import termios

        from hotfix_coder.interface import TerminalInputGuard

        master, slave = pty.openpty()
        try:
            before = termios.tcgetattr(slave)[0]

            class _Stream:
                def fileno(self):
                    return slave

            guard = TerminalInputGuard(stream=_Stream())
            # Keep the test's own stdout clean: the escape sequences are for a real terminal.
            guard._write = lambda sequence: None
            guard.enable()
            during = termios.tcgetattr(slave)[0]
            guard.restore()
            after = termios.tcgetattr(slave)[0]
            self.assertFalse(bool(during & termios.IXON))
            self.assertFalse(bool(during & termios.IXOFF))
            self.assertEqual(bool(after & termios.IXON), bool(before & termios.IXON))
        finally:
            os.close(master)
            os.close(slave)

    def test_input_guard_is_a_no_op_without_a_tty(self):
        """A redirected stdin (a pipe, a test runner) must not stop the interface starting."""
        import io

        from hotfix_coder.interface import TerminalInputGuard

        guard = TerminalInputGuard(stream=io.StringIO("not a tty"))
        guard._write = lambda sequence: None
        guard.enable()
        self.assertIsNone(guard._saved)
        self.assertFalse(guard._tty)
        guard.restore()

    def test_shift_enter_variants_all_mean_newline(self):
        for key in ("shift+enter", "shift+\r", "alt+enter", "ctrl+enter", "ctrl+j"):
            self.assertTrue(is_newline_key(key), key)
        for key in ("enter", "escape", "a", "shift+tab"):
            self.assertFalse(is_newline_key(key), key)

    def test_csi_u_shift_enter_decodes_to_a_newline_key(self):
        # The end-to-end fix for Shift+Enter is that iTerm2's report decodes to a key the
        # composer treats as a newline. Verify the decode directly, since the pilot bypasses
        # the terminal parser and would not exercise it.
        from textual._xterm_parser import XTermParser

        for sequence, expected in (
            ("\x1b[13;2u", "shift+enter"),          # CSI-u (kitty protocol)
            ("\x1b[27;2;13~", "shift+\r"),          # xterm modifyOtherKeys level 2
            ("\x1b[13;3u", "alt+enter"),            # Option+Enter in iTerm2
        ):
            parser = XTermParser()
            keys = [event.key for event in parser.feed(sequence)]
            self.assertIn(expected, keys, sequence)
            self.assertTrue(is_newline_key(expected), expected)
        # Ctrl+S and Cmd+S both have to survive the same decode path.
        for sequence, expected in (("\x1b[115;5u", "ctrl+s"), ("\x1b[115;9u", "super+s")):
            parser = XTermParser()
            keys = [event.key for event in parser.feed(sequence)]
            self.assertIn(expected, keys, sequence)

    # ------------------------------------------------------------------ selection copy

    def test_selection_bar_has_an_explicit_copy_button(self):
        copied = []

        async def scenario(app, pilot, engine):
            app.copy_to_clipboard = lambda text: copied.append(text)
            app.screen.get_selected_text = lambda: "code_span = 1"
            app._copy_selection_if_new()
            await pilot.pause(0.1)
            self.assertTrue(app.query_one("#selection-bar").has_class("shown"))
            copied.clear()
            await pilot.click("#copy-sel-btn")
            await pilot.pause(0.1)
            self.assertEqual(copied, ["code_span = 1"])

        self.run_app(scenario)

    # ------------------------------------------------------------------ settings

    def test_ctrl_s_opens_tabbed_settings_and_edits_preferences(self):
        async def scenario(app, pilot, engine):
            await pilot.press("ctrl+s")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, SettingsModal)
            modal = app.screen
            body = str(modal.query_one("#settings-env-body").content)
            self.assertIn("hotfix coder", body)
            self.assertIn(HARNESS_GENERATION, body)
            self.assertIn(__version__, body)

            await pilot.press("ctrl+4")
            await pilot.pause(0.1)
            self.assertEqual(modal._active, "preferences")
            # The preference list opens with a Mode header, then the four modes.
            rows = modal._pref_rows()
            self.assertEqual([row[2] for row in rows[:4]], ["agent", "plan", "auto", "ask"])
            headers = modal._pref_header_count()
            modal.on_option_list_option_selected(_selection("settings-prefs-list", headers + 3))
            await pilot.pause(0.1)
            self.assertEqual(engine.session.mode, "ask")

        self.run_app(scenario)

    def test_ctrl_s_then_tab_buttons_switch_panes(self):
        async def scenario(app, pilot, engine):
            await pilot.press("ctrl+s")
            await pilot.pause(0.2)
            modal = app.screen
            await pilot.click("#settings-tab-keys")
            await pilot.pause(0.1)
            self.assertEqual(modal._active, "keys")
            self.assertFalse(modal.query_one("#settings-keys").has_class("hidden"))
            self.assertTrue(modal.query_one("#settings-environment").has_class("hidden"))

        self.run_app(scenario)

    def test_settings_model_tab_hands_off_to_the_searchable_picker(self):
        async def scenario(app, pilot, engine):
            await pilot.press("ctrl+s")
            await pilot.pause(0.2)
            await pilot.click("#settings-tab-model")
            await pilot.pause(0.1)
            await pilot.click("#settings-choose-model")
            await pilot.pause(0.3)
            from hotfix_coder.interface import ModelPickerModal

            self.assertIsInstance(app.screen, ModelPickerModal)

        self.run_app(scenario)

    def test_settings_keys_tab_opens_the_masked_editor(self):
        async def scenario(app, pilot, engine):
            await pilot.press("ctrl+s")
            await pilot.pause(0.2)
            await pilot.click("#settings-tab-keys")
            await pilot.pause(0.1)
            await pilot.click("#settings-key-add")
            await pilot.pause(0.3)
            from hotfix_coder.interface import KeyEditModal

            self.assertIsInstance(app.screen, KeyEditModal)
            self.assertTrue(app.screen.query_one("#keys-value", Input).password)

        self.run_app(scenario)

    # ------------------------------------------------------------------ logs and export

    def test_ctrl_l_opens_logs_and_an_event_stamp_finds_its_row(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "What does calc.py do?")
            turn_events = [event for event in engine.log_events() if event.get("type") == "hotfix_turn_result"]
            self.assertTrue(turn_events)
            stamp = turn_events[-1]["event_id"]

            await pilot.press("ctrl+l")
            await pilot.pause(0.3)
            self.assertIsInstance(app.screen, LogsModal)
            modal = app.screen
            self.assertGreater(len(modal._shown), 0)
            # Pasting the stamp from a message footer narrows to that exact event.
            modal.query_one("#logs-filter", Input).value = stamp
            modal._rebuild(stamp)
            await pilot.pause(0.1)
            self.assertEqual([event["event_id"] for event in modal._shown], [stamp])
            await pilot.press("escape")
            await pilot.pause(0.1)

        self.run_app(scenario)

    def test_logs_copy_all_metadata_puts_versions_and_events_on_the_clipboard(self):
        copied = []

        async def scenario(app, pilot, engine):
            app.copy_to_clipboard = lambda text: copied.append(text)
            await say(pilot, engine, "What does calc.py do?")
            await pilot.press("ctrl+l")
            await pilot.pause(0.3)
            await pilot.click("#logs-copy-all")
            await pilot.pause(0.3)
            payload = [text for text in copied if text.startswith("{")]
            self.assertTrue(payload, "the export bundle was not copied")
            bundle = json.loads(payload[-1])
            self.assertEqual(bundle["format"], "hotfix-export/1")
            self.assertEqual(bundle["versions"]["harness_generation"], HARNESS_GENERATION)
            self.assertEqual(bundle["versions"]["coder_version"], __version__)
            self.assertEqual(bundle["session"]["session_id"], engine.session.session_id)
            self.assertGreater(len(bundle["events"]), 0)
            self.assertIn("memory", bundle)

        self.run_app(scenario)

    def test_export_redacts_credentials_but_keeps_metrics(self):
        async def scenario(app, pilot, engine):
            engine.session.config["default_api_key"] = "sk-or-v1-should-never-be-exported"
            engine.session.config["brave_api_key"] = "abc123"
            await say(pilot, engine, "What does calc.py do?")
            bundle = engine.export_metadata_bundle(client_versions={"coder_version": __version__})
            config = bundle["session"]["config"]
            self.assertEqual(config["default_api_key"], "[redacted]")
            self.assertEqual(config["brave_api_key"], "[redacted]")
            self.assertEqual(config["default_model"], engine.session.config["default_model"])
            text = engine.export_metadata_json(client_versions={"coder_version": __version__})
            self.assertNotIn("should-never-be-exported", text)

        self.run_app(scenario)

    def test_logs_save_writes_the_bundle_beside_the_session(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "What does calc.py do?")
            await pilot.press("ctrl+l")
            await pilot.pause(0.3)
            await pilot.click("#logs-save")
            await pilot.pause(0.4)
            export_path = engine.events_log_path().replace(".events.jsonl", ".export.json")
            self.assertTrue(os.path.isfile(export_path), export_path)
            with open(export_path, "r", encoding="utf-8") as handle:
                bundle = json.load(handle)
            self.assertEqual(bundle["format"], "hotfix-export/1")

        self.run_app(scenario)

    # ------------------------------------------------------------------ footer

    def test_footer_row_holds_facts_and_a_second_copy_control(self):
        async def scenario(app, pilot, engine):
            await say(pilot, engine, "What does calc.py do?")
            footer = app.query(TurnFooter).first()
            facts = str(footer.query(".turnfooter").first().content)
            self.assertIn("turn", facts)
            self.assertIn("session", facts)
            self.assertTrue(any(TIME_RE.search(token.lstrip("\u2713\u2717\u25a0 ")) for token in facts.split("  ")), facts)
            link = footer.query(".footcopy").first()
            self.assertEqual(link._what, "message")
            self.assertEqual(link._get_text(), app.query(AgentTurn).first().raw_text())

        self.run_app(scenario)


def _selection(option_list_id, index):
    """Return a fake ``OptionList.OptionSelected`` message pointing at ``index``.

    The settings modal reads only ``option_list.id`` and ``option_index``, so a tiny
    namespace is enough to drive its selection handler from a test.
    """

    class _OptionList:
        id = option_list_id

    class _Event:
        option_list = _OptionList()
        option_index = index

    return _Event()


if __name__ == "__main__":
    unittest.main()
