"""Pilots for the next full-screen session: draft, facts, presence, cards, traces.

The pure helpers are tested without Textual. The pilots drive ``InterfaceApp``
the same way ``test_v4b_interface`` does: a scripted model, no network, and
events injected through ``_handle_event`` when the check is about drawing.
"""

import asyncio
import io
import json
import os
import sys
import tempfile
import time
import unittest

from rich.console import Console

_HARNESS_TESTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "hotfix-harness", "tests"))
if _HARNESS_TESTS not in sys.path:
    sys.path.insert(0, _HARNESS_TESTS)

from test_v4b_conversation import (  # noqa: E402
    CONVERSATION_SCRIPT,
    PLAN_SCRIPT,
    ScriptedConversationLLM,
    _make_repo,
    _make_session,
)
from hotfix_harness.conversation import SessionEngine  # noqa: E402
from hotfix_coder.surface import parse_you_said, present_as_prose, trace_group_summary  # noqa: E402

try:
    from textual.widgets import Button

    from hotfix_coder.interface import AgentTurn, InterfaceApp, QuestionCard, TraceGroup, UserMessage
except ImportError:  # pragma: no cover - the tui extras are optional
    InterfaceApp = None

SIZE = (130, 46)


def _plain(widget):
    """Return the visible text of a Static-like widget."""
    content = getattr(widget, "content", "")
    if hasattr(content, "plain"):
        return content.plain
    return str(content)


class SurfaceTests(unittest.TestCase):
    def test_you_said_keeps_the_file_and_the_two_numbers(self):
        chips = parse_you_said("the slide said 4, Finance has 1, write CALL.txt")
        self.assertIn("CALL.txt", chips)
        self.assertIn("4 and 1", chips)
        self.assertLessEqual(len(chips), 4)

    def test_port_and_prose_and_a_tool_summary(self):
        self.assertIn("port 9801", parse_you_said("the note says port 9801"))
        self.assertTrue(present_as_prose("EMAIL.txt", ""))
        self.assertTrue(present_as_prose("POST.txt", "write a caption"))
        self.assertFalse(present_as_prose("calc.py", "fix the rate"))
        rows = [{"kind": "tool", "error": ""} for _ in range(8)]
        rows[0]["error"] = "Path '/' escapes workspace root"
        summary = trace_group_summary(rows, seconds=41)
        self.assertIn("8 tool calls", summary)
        self.assertIn("1 error", summary)
        self.assertIn("41s", summary)
        self.assertIn("escapes workspace root", summary)
        thoughts = trace_group_summary([{"kind": "thought"}, {"kind": "thought"}, {"kind": "thought"}])
        self.assertEqual(thoughts, "3 thoughts")


@unittest.skipIf(InterfaceApp is None, "textual is not installed")
class SessionPilotTests(unittest.TestCase):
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

    def _engine(self):
        llm = ScriptedConversationLLM(CONVERSATION_SCRIPT + PLAN_SCRIPT)
        sessions_dir = os.path.join(self._home.name, "sessions")
        return SessionEngine(_make_session(self._repo.name, llm), sessions_dir=sessions_dir)

    def run_app(self, scenario):
        engine = self._engine()

        async def main():
            app = InterfaceApp(engine)
            async with app.run_test(size=SIZE) as pilot:
                await pilot.pause()
                await scenario(app, pilot, engine)

        asyncio.run(main())

    def test_draft_line_and_send_button(self):
        async def scenario(app, pilot, engine):
            await pilot.press(*"hello")
            await pilot.pause()
            self.assertIn("Draft. Enter sends.", _plain(app.query_one("#status")))
            self.assertEqual(len(app.query(UserMessage)), 0)
            await pilot.click("#send-btn")
            await _settle(pilot, engine)
            self.assertEqual(len(app.query(UserMessage)), 1)
            self.assertEqual(app.query(UserMessage).first().raw_text, "hello")

        self.run_app(scenario)

    def test_you_said_survives_a_question(self):
        async def scenario(app, pilot, engine):
            await _say(pilot, engine, "the slide said 4, Finance has 1, write CALL.txt")
            labels = " ".join(_plain(chip) for chip in app.query(".said-chip"))
            self.assertIn("CALL.txt", labels)
            self.assertIn("4 and 1", labels)
            app._handle_event({
                "type": "extension_ui_request",
                "title": "Which number stays?",
                "options": ["4", "1"],
            })
            await pilot.pause()
            labels = " ".join(_plain(chip) for chip in app.query(".said-chip"))
            self.assertIn("4 and 1", labels)
            self.assertIn("CALL.txt", labels)
            self.assertEqual(len(app.query(QuestionCard)), 1)

        self.run_app(scenario)

    def test_presence_names_the_tool_and_the_error(self):
        async def scenario(app, pilot, engine):
            await _say(pilot, engine, "What does calc.py do?")
            app._turn["running"] = True
            app._turn["started"] = time.monotonic() - 12
            app._handle_event({
                "type": "tool_execution_start",
                "toolName": "read_slice",
                "toolCallId": "t1",
                "hop": 0,
                "args": {"path": "rates.py"},
            })
            app._handle_event({
                "type": "tool_execution_end",
                "toolName": "read_slice",
                "toolCallId": "t1",
                "hop": 0,
                "isError": True,
                "result": "no such file\nsecond line",
            })
            presence = _plain(app.query(AgentTurn).last().query_one(".presence"))
            self.assertIn("read_slice", presence)
            self.assertIn("no such file", presence)

        self.run_app(scenario)

    def test_a_bracket_in_a_tool_result_does_not_break_the_turn(self):
        async def scenario(app, pilot, engine):
            await _say(pilot, engine, "Try the service")
            app._turn["running"] = True
            app._turn["started"] = time.monotonic() - 4
            payload = '[protocolVersion=2024-11-05", {"jsonrpc":"2.0"}'
            app._handle_event({
                "type": "tool_execution_end",
                "toolName": "bash_scoped",
                "toolCallId": "b1",
                "hop": 0,
                "isError": True,
                "result": payload,
            })
            await pilot.pause()
            notices = " ".join(_plain(node) for node in app.query(".notice"))
            self.assertNotIn("interface error", notices)
            turn = app.query(AgentTurn).last()
            self.assertIn("protocolVersion", turn.raw_text())
            self.assertIn("bash_scoped", _plain(turn.query_one(".presence")))
            header = _plain(app.query(TraceGroup).last().query_one(".trace-header"))
            self.assertIn("protocolVersion", header)

        self.run_app(scenario)

    def test_letter_stays_when_the_reply_refuses(self):
        async def scenario(app, pilot, engine):
            await _say(pilot, engine, "Write the email paragraph for Sam")
            app._you_said_text = "Write the email paragraph for Sam"
            app._handle_event({
                "type": "tool_execution_end",
                "toolName": "write",
                "toolCallId": "w1",
                "hop": 0,
                "result": "wrote EMAIL.txt",
                "args": {"path": "EMAIL.txt", "content": "Hello Sam, the client agreed to 4."},
            })
            await pilot.pause()
            card = app.query_one(".letter")
            self.assertIn("Hello Sam", _plain(card.query_one(".artifact-body")))
            app.query(AgentTurn).last().set_text("I can't send mail")
            self.assertEqual(len(app.query(".letter")), 1)
            self.assertIn("I can't send mail", app.query(AgentTurn).last().raw_text())
            self.assertIn("Hello Sam", _plain(app.query_one(".letter .artifact-body")))

        self.run_app(scenario)

    def test_error_stays_under_a_success_sentence(self):
        async def scenario(app, pilot, engine):
            await _say(pilot, engine, "Run the demo")
            app._handle_event({
                "type": "tool_execution_start",
                "toolName": "run_checks",
                "toolCallId": "c1",
                "hop": 0,
                "args": {"command": "python demo.py"},
            })
            app._handle_event({
                "type": "tool_execution_end",
                "toolName": "run_checks",
                "toolCallId": "c1",
                "hop": 0,
                "isError": True,
                "result": "exit 1 missing ada",
            })
            turn = app.query(AgentTurn).last()
            turn.set_text("Output: ada: 4")
            raw = turn.raw_text()
            self.assertIn("ada: 4", raw)
            self.assertIn("run_checks", raw)
            self.assertIn("exit 1", raw)

        self.run_app(scenario)

    def test_welcome_invites_a_sentence_and_not_now_declines(self):
        async def scenario(app, pilot, engine):
            buffer = io.StringIO()
            Console(file=buffer, width=200, force_terminal=False).print(app._welcome_renderable())
            shown = buffer.getvalue()
            self.assertIn("Try one sentence of your own", shown)
            self.assertNotIn("/agent", shown)
            self.assertIn("Engine", shown)
            self.assertIn("Interface", shown)
            await _say(pilot, engine, "What does calc.py do?")
            app._handle_event({
                "type": "extension_ui_request",
                "title": "Pick a side",
                "options": ["Alpha", "Beta"],
            })
            await pilot.pause()
            card = app.query(QuestionCard).last()
            buttons = list(card.query(Button))
            self.assertEqual(len(buttons), 3)
            decline = [button for button in buttons if str(button.name) == "decline"][0]
            decline.press()
            await _settle(pilot, engine)
            self.assertTrue(all(button.disabled for button in buttons))
            self.assertIn("Not now. Keep going", app.query(UserMessage).last().raw_text)
            self.assertTrue(app.is_running)

        self.run_app(scenario)

    def test_eight_tool_rows_collapse_and_open(self):
        async def scenario(app, pilot, engine):
            await _say(pilot, engine, "What does calc.py do?")
            for index in range(8):
                app._handle_event({
                    "type": "tool_execution_end",
                    "toolName": "grep",
                    "toolCallId": "g%d" % index,
                    "hop": 0,
                    "isError": True,
                    "result": "Path '/' escapes workspace root",
                })
            await pilot.pause()
            group = app.query(TraceGroup).last()
            header = _plain(group.query_one(".trace-header"))
            self.assertIn("8 tool calls", header)
            body = group.query_one(".trace-body")
            self.assertTrue(body.has_class("collapsed"))
            await pilot.click(group.query_one(".trace-header"))
            await pilot.pause()
            self.assertFalse(body.has_class("collapsed"))
            await pilot.click(group.query_one(".trace-header"))
            await pilot.pause()
            self.assertTrue(body.has_class("collapsed"))

        self.run_app(scenario)

    def test_self_roots_and_a_refused_interface_write(self):
        async def scenario(app, pilot, engine):
            await _say(pilot, engine, "Where is your code?")
            app._handle_event({
                "type": "tool_execution_end",
                "toolName": "introspect_self",
                "toolCallId": "i1",
                "hop": 0,
                "isError": False,
                "result": json.dumps({
                    "identity": {
                        "self_source_root": "/engine/hotfix_harness",
                        "coder_source_root": "/iface/hotfix_coder",
                    },
                }),
            })
            await pilot.pause()
            roots = _plain(app.query_one(".roots"))
            self.assertIn("/engine/hotfix_harness", roots)
            self.assertIn("/iface/hotfix_coder", roots)
            app._handle_event({
                "type": "tool_execution_end",
                "toolName": "write",
                "toolCallId": "nope",
                "hop": 0,
                "isError": True,
                "result": "Write denied: '@coder/' active interface root is strictly read-only. Fork a version, do not edit the running tree.",
                "args": {"path": "@coder/interface.py", "content": "hacked\n"},
            })
            turn = app.query(AgentTurn).last()
            self.assertIn("Write denied", turn.raw_text())
            self.assertIn("@coder/", "\n".join(turn.trace_log))
            app._handle_event({
                "type": "extension_ui_request",
                "title": "Activate forged Hotfix version 'hotfix-try' and switch this session to it?",
                "options": ["Approve activation", "Keep current version"],
                "kind": "version_activate_approval",
                "version": "try",
            })
            await pilot.pause()
            card = app.query(QuestionCard).last()
            self.assertIn("hotfix-try", card.border_title + str(card._title))
            decline = [button for button in card.query(Button) if str(button.name) == "decline"][0]
            decline.press()
            await _settle(pilot, engine)
            self.assertTrue(app.is_running)
            self.assertIn("Keep current version", app.query(UserMessage).last().raw_text)

        self.run_app(scenario)


async def _settle(pilot, engine, timeout=30.0):
    """Let the app process events until the engine's turn is done."""
    deadline = time.monotonic() + timeout
    await pilot.pause(0.2)
    while engine.is_running() and time.monotonic() < deadline:
        await pilot.pause(0.05)
    await pilot.pause(0.3)


async def _say(pilot, engine, text):
    """Type ``text`` and press Enter, then wait for the turn."""
    await pilot.press(*text)
    await pilot.press("enter")
    await _settle(pilot, engine)
