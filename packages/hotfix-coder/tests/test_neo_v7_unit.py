"""Unit-speed Neo V7 checks that do not boot the Textual app.

These cases used to live in ``test_neo_v7.py``. They stay because they prove
bridge, fixture, key-validation, and import-boundary contracts without a pilot.
They are ``unittest.TestCase`` methods so ``unittest discover`` collects them.
"""

import unittest

from neo_v7_fixtures import FakeEngine


class NeoV7UnitTests(unittest.TestCase):
    def test_demo_fixture_diff_lines_are_strings(self):
        """Every scripted ``diff_line`` uses the live engine's string shape.

        The tuple shape once lived only in the demo fixture, so fixture-driven tests passed
        while every live edit crashed. Fixtures must never drift from the bridge again.
        """
        from hotfix_coder.neo_v7.script import SCENARIOS

        seen = 0
        for name, events in SCENARIOS.items():
            for ev in events:
                if ev["type"] == "diff_line":
                    self.assertIsInstance(ev["line"], str, (name, ev))
                    seen += 1
        self.assertGreater(seen, 0)

    def test_bridge_emits_diff_lines_in_edit_diff_lines_shape(self):
        """The bridge forwards ``edit_diff_lines`` strings unchanged: +, -, context, and gap."""
        from hotfix_coder.neo_v7.bridge import EngineBridge
        from hotfix_coder.rich_repl import edit_diff_lines

        class StubApp:
            def __init__(self):
                self.events = []
                self.logs = []

            def _on_ui_event(self, ev):
                self.events.append(ev)

            def _log(self, kind, msg):
                self.logs.append((kind, msg))

        old_block = "\n".join(["a", "b", "c", "d", "e", "f", "g", "h"])
        new_block = "\n".join(["a", "B", "c", "d", "e", "f", "G", "h"])
        args = {
            "path": "pkg/mod.py",
            "edits": [
                {"oldText": old_block, "newText": new_block},
                {"oldText": "x = 1", "newText": "x = 2"},
            ],
        }
        stub = StubApp()
        bridge = EngineBridge(FakeEngine(), stub)
        start = {"type": "tool_execution_start", "toolCallId": "e1", "toolName": "edit", "args": args, "hop": 0}
        end = {"type": "tool_execution_end", "toolCallId": "e1", "toolName": "edit", "args": args, "result": "ok", "hop": 0}
        bridge._handle_engine_event(start)
        bridge._handle_engine_event(end)

        lines = [ev["line"] for ev in stub.events if ev["type"] == "diff_line"]
        expected = [text for _kind, text in edit_diff_lines(args)]
        self.assertEqual(lines, expected)
        self.assertTrue(all(isinstance(line, str) for line in lines))
        self.assertIn("+ B", lines)
        self.assertIn("- b", lines)
        self.assertIn("  c", lines)
        self.assertIn("...", lines)
        self.assertEqual(stub.logs, [])

    def test_openrouter_key_problem_catches_copy_mistakes_before_any_network_call(self):
        """Empty, shortened, wrong-prefix, and short keys each get their own plain explanation."""
        from hotfix_coder.neo_v7.onboarding import openrouter_key_problem

        good_key = "sk-or-v1-" + "a" * 64
        self.assertEqual(openrouter_key_problem(good_key), "")
        self.assertEqual(openrouter_key_problem("", has_saved_key=True), "")
        self.assertIn("Paste your OpenRouter API key first", openrouter_key_problem(""))
        self.assertIn("shortened key", openrouter_key_problem("sk-or-v1-abc...wxyz"))
        self.assertIn("start with sk-or-v1-", openrouter_key_problem("sk-proj-" + "a" * 60))
        self.assertIn("too short", openrouter_key_problem("sk-or-v1-abc123"))

    def test_v5_never_imports_old_interface(self):
        """Neo V7 must never import the legacy ``hotfix_coder.interface`` module."""
        import sys

        had = "hotfix_coder.interface" in sys.modules
        import hotfix_coder.neo_v7  # noqa: F401

        if not had:
            self.assertNotIn("hotfix_coder.interface", sys.modules)


if __name__ == "__main__":
    unittest.main()
