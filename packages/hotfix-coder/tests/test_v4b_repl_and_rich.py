"""REPL and Rich terminal renderer tests (``hotfix_coder.repl`` / ``rich_repl``)."""

import io
import os
import sys
import tempfile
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
    _read,
)
from hotfix_coder.repl import run_repl
from hotfix_harness.conversation import SessionEngine


class V4bTerminalParityTests(unittest.TestCase):
    """The REPL drives the same engine: streamed text, tool steps, slash commands."""

    def test_repl_streams_text_and_handles_mode_and_sessions(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as sessions_dir:
            _make_repo(tmp)
            llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
            sess = _make_session(tmp, llm)
            engine = SessionEngine(sess, sessions_dir=sessions_dir)
            lines = ["What does calc.py do?", "/ask", "/sessions", "/quit"]

            def scripted_input(prompt=""):
                if not lines:
                    raise EOFError()
                return lines.pop(0)

            out = io.StringIO()
            run_repl(engine, input_fn=scripted_input, out=out)
            text = out.getvalue()
            self.assertIn("calc.py defines add(a, b)", text)
            self.assertIn("read_slice", text)
            self.assertIn("Mode: ask", text)
            self.assertIn("What does calc.py do?", text)
            self.assertEqual(sess.mode, "ask")

    def test_rich_repl_draws_markdown_steps_diffs_and_cost(self):
        from hotfix_coder.rich_repl import GLYPHS

        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
            engine = SessionEngine(_make_session(tmp, llm))
            lines = ["What does calc.py do?", "Does it handle floats?", "Set RATE to 2 in calc.py", "/quit"]

            def scripted_input(prompt=""):
                return lines.pop(0)

            out = io.StringIO()
            run_repl(engine, input_fn=scripted_input, out=out, rich_ui=True)
            text = out.getvalue()
            self.assertIn("Hotfix", text)
            self.assertIn(" AGENT ", text)
            self.assertIn("calc.py defines add(a, b)", text)
            self.assertIn("%s read_slice calc.py" % GLYPHS["dot"], text)
            self.assertIn("%s builder  Change the RATE constant to 2." % GLYPHS["tree_open"], text)
            self.assertIn("%s  %s edited calc.py" % (GLYPHS["tree_rail"], GLYPHS["edit"]), text)
            self.assertIn("- RATE = 1", text)
            self.assertIn("+ RATE = 2", text)
            self.assertIn("%s %s verifier passed" % (GLYPHS["tree_close"], GLYPHS["ok"]), text)
            self.assertIn("$0.0000 turn", text)
            self.assertIn("changed calc.py", text)

    def test_rich_repl_plan_panel_and_notice_during_live_turn(self):
        from hotfix_coder.rich_repl import make_rich_renderer, THEME
        from rich.console import Console

        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            engine = SessionEngine(_make_session(tmp, ScriptedConversationLLM(PLAN_SCRIPT)))
            buf = io.StringIO()
            console = Console(file=buf, width=100, theme=THEME, force_terminal=False)
            listener, view = make_rich_renderer(engine, console=console)
            engine.add_listener(listener)
            engine.set_mode("plan")
            listener({"type": "hotfix_user_message", "text": "x"})
            view["notice"]("(stopping the turn...)")
            listener({"type": "hotfix_turn_result", "reply": "", "turn_cost_usd": 0.0})
            engine.submit("Plan the RATE change to 2")
            engine.wait_idle(30)
            view["close"]()
            text = buf.getvalue()
            self.assertIn("(stopping the turn...)", text)
            self.assertIn("Plan approval", text)
            self.assertIn("# Plan: Set RATE to 2", _read(tmp, engine.plan_pending()))
            self.assertIn("Plan: Set RATE to 2", text)
            self.assertIn("1  Build it", text)
            self.assertEqual(view["options"], ["Build it", "Keep planning"])
            self.assertIn(" PLAN ", view["prompt"]() + buf.getvalue())

    def test_edit_diff_lines_and_multiline_input(self):
        from hotfix_coder.rich_repl import contract_label, edit_diff_lines
        from hotfix_coder.repl import read_message

        self.assertEqual(contract_label("## Task (verbatim)\nBuild it\n\n## Strategist Plan\nChange RATE to 2."), "Change RATE to 2.")
        self.assertEqual(
            contract_label("## Task (verbatim)\nBuild it\n\n## Verification Failure\ntest_scaled fails\n\n## Next Action\nFix it"),
            "test_scaled fails",
        )
        self.assertEqual(contract_label("Map the parser module"), "Map the parser module")

        diff = edit_diff_lines({"path": "a.py", "edits": [
            {"oldText": "x = 1", "newText": "x = 2"},
            {"oldText": "y = 1", "newText": "y = 3"},
        ]})
        self.assertEqual(diff, [
            ("remove", "- x = 1"), ("add", "+ x = 2"),
            ("gap", "..."),
            ("remove", "- y = 1"), ("add", "+ y = 3"),
        ])
        capped = edit_diff_lines({"edits": [{"oldText": "", "newText": "\n".join("l%d" % i for i in range(50))}]}, max_lines=5)
        self.assertEqual(capped[-1], ("gap", "... 45 more lines"))

        typed = ["Rename these: \\", "parse_row to read_row,\\", "dump_row to write_row"]
        self.assertEqual(
            read_message(lambda prompt: typed.pop(0), "> "),
            "Rename these:\nparse_row to read_row,\ndump_row to write_row",
        )


if __name__ == "__main__":
    unittest.main()