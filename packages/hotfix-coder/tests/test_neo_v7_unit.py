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

    def test_theme_lerp_and_header_clock(self):
        """``lerp_hex`` interpolates smoothly and the header clock formats date ~ time."""
        from datetime import datetime

        from hotfix_coder.neo_v7.app import _format_header_clock
        from hotfix_coder.neo_v7.tokens import lerp_hex

        self.assertEqual(lerp_hex("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(
            _format_header_clock(datetime(2026, 9, 3, 14, 23, 43)),
            "Thu Sept 03 ~ 14:23:43",
        )

    def test_short_model_name_strips_provider_prefixes(self):
        """``short_model_name`` drops the provider prefix and leaves bare ids alone."""
        from hotfix_coder.neo_v7.tokens import short_model_name

        self.assertEqual(short_model_name("deepseek/deepseek-v4.1-flash-1017"), "deepseek-v4.1-flash-1017")
        self.assertEqual(short_model_name("qwen4-35b-a3b"), "qwen4-35b-a3b")
        self.assertEqual(short_model_name(""), "")

    def test_picker_route_names_local_ports_and_openrouter_pins(self):
        """The Route column says where a turn is served: local port, provider, or the OpenRouter pin."""
        from hotfix_coder.neo_v7.app import _picker_route_label

        self.assertEqual(
            _picker_route_label({"is_local": True, "base_url": "http://localhost:8741/v1"}),
            "Local :8741",
        )
        self.assertEqual(
            _picker_route_label({"provider": "anthropic", "provider_name": "Anthropic"}),
            "Anthropic",
        )
        pinned = {
            "provider": "openrouter",
            "provider_name": "OpenRouter",
            "pinned_providers": ["z-ai/fp8"],
        }
        self.assertEqual(_picker_route_label(pinned), "OpenRouter (z-ai/fp8)")

    def test_terminal_window_commands_pick_the_current_terminal_then_fall_back(self):
        """macOS prefers the scriptable terminal in use, always offers Terminal.app, and
        Linux and Windows get their usual launchers; open_terminal_window tries each."""
        from hotfix_coder.neo_v7.kit import open_terminal_window, terminal_window_commands

        def every(name):
            return "/usr/bin/" + name

        argv = ["python", "-m", "hotfix_coder", "neo-v7", "--resume", "abc"]
        mac_iterm = terminal_window_commands(
            argv, "/repo", environ={"TERM_PROGRAM": "iTerm.app"}, platform="darwin", which=every
        )
        self.assertEqual([label for label, _ in mac_iterm], ["iTerm2", "Terminal"])
        terminal_script = " ".join(mac_iterm[-1][1])
        self.assertIn("cd /repo && python -m hotfix_coder neo-v7 --resume abc", terminal_script)

        mac_ghostty = terminal_window_commands(
            argv, "/repo", environ={"TERM_PROGRAM": "ghostty"}, platform="darwin", which=every
        )
        self.assertEqual([label for label, _ in mac_ghostty], ["Terminal"])

        linux = terminal_window_commands(
            argv, "/repo", environ={}, platform="linux", which=lambda name: name == "xterm"
        )
        self.assertEqual([label for label, _ in linux], ["xterm"])

        windows = terminal_window_commands(argv, "C:\\repo", environ={}, platform="win32", which=every)
        self.assertEqual(windows[0][1][:3], ["wt", "-d", "C:\\repo"])

        started = []

        def flaky(command):
            if command[0] == "osascript" and not started:
                started.append("failed")
                raise OSError("not allowed")
            started.append(command[0])

        ok, detail = open_terminal_window(
            argv,
            "/repo",
            environ={"TERM_PROGRAM": "iTerm.app"},
            platform="darwin",
            which=every,
            run=flaky,
        )
        self.assertTrue(ok)
        self.assertEqual(detail, "Terminal")
        self.assertFalse(open_terminal_window(argv, "/repo", platform="linux", environ={}, which=lambda name: None)[0])

    def test_think_chip_label_shows_na_when_no_level_is_certified(self):
        from hotfix_coder.neo_v7.tokens import think_chip_label

        self.assertEqual(think_chip_label({"thinking": "NA"}), "Think: NA")
        self.assertEqual(think_chip_label({}), "Think: NA")

    def test_picker_row_thinking_cell_reports_certified_levels_na_or_missing(self):
        from hotfix_coder.neo_v7.app import _model_picker_row

        certified = _model_picker_row({
            "id": "stub-model",
            "provider": "openrouter",
            "certified": True,
            "thinking_levels": ["none", "medium"],
        })
        self.assertEqual(certified["cells"][-1], "none medium")

        na_row = _model_picker_row({
            "id": "plain-model",
            "provider": "openrouter",
            "certified": True,
            "thinking_levels": [],
        })
        self.assertEqual(na_row["cells"][-1], "NA")

        missing = _model_picker_row({
            "id": "new-model",
            "provider": "openrouter",
            "certified": False,
            "thinking_levels": [],
        })
        self.assertEqual(missing["cells"][-1], "not certified")


if __name__ == "__main__":
    unittest.main()
