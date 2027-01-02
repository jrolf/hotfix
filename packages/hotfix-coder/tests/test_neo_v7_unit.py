"""Unit-speed Neo V7 checks that do not boot the Textual app.

These cases used to live in ``test_neo_v7.py``. They stay because they prove
bridge, fixture, key-validation, and import-boundary contracts without a pilot.
They are ``unittest.TestCase`` methods so ``unittest discover`` collects them.
"""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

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
        changed = [ev for ev in stub.events if ev["type"] == "file_changed"]
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0]["lines"], lines)
        self.assertFalse(changed[0]["replaced"])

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
            _picker_route_label({"is_local": True, "base_url": "http://localhost:8080/v1"}),
            "Local :8080",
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

    def test_terminal_windows_take_the_size_of_this_one(self):
        """Each terminal that can be sized gets the columns and rows in its own syntax."""
        from hotfix_coder.neo_v7.kit import terminal_window_commands

        argv = ["python", "-m", "hotfix_coder", "neo-v7"]

        def commands(platform, environ, names=None):
            which = (lambda name: name) if names is None else (lambda name: name in names)
            found = terminal_window_commands(
                argv, "/repo", environ=environ, platform=platform, which=which, size=(132, 40)
            )
            return {label: " ".join(command) for label, command in found}

        mac = commands("darwin", {"TERM_PROGRAM": "iTerm.app"})
        self.assertIn("set columns to 132", mac["iTerm2"])
        self.assertIn("set rows to 40", mac["iTerm2"])
        self.assertIn("set number of columns of newTab to 132", mac["Terminal"])
        self.assertIn("set number of rows of newTab to 40", mac["Terminal"])
        wezterm = commands("darwin", {"TERM_PROGRAM": "WezTerm"})["WezTerm"]
        self.assertIn("--config initial_cols=132 --config initial_rows=40 start", wezterm)
        kitty = commands("darwin", {"TERM_PROGRAM": "kitty"})["kitty"]
        self.assertIn("initial_window_width=132c -o initial_window_height=40c", kitty)
        self.assertIn("wt --size 132,40 -d /repo", commands("win32", {})["Windows Terminal"])
        linux = commands("linux", {})
        self.assertIn("--geometry=132x40 --", linux["GNOME Terminal"])
        self.assertIn("-p TerminalColumns=132 -p TerminalRows=40 -e", linux["Konsole"])
        self.assertIn("xterm -geometry 132x40 -e", linux["xterm"])

    def test_a_new_chat_window_has_its_own_session_and_the_running_harness(self):
        """Without a session id both windows would save to the session named default."""
        from hotfix_coder.cli import build_arg_parser
        from hotfix_coder.neo_v7.app import NeoV7App

        opened = []
        app = SimpleNamespace(
            _engine=SimpleNamespace(harness={"id": "hfx-v7b", "label": "HFX-V7B"}),
            _session_cwd=lambda: "/repo",
            _open_terminal=lambda argv, cwd: opened.append((argv, cwd)) or (True, "Terminal"),
            _log=lambda kind, message: None,
            notify=lambda message, **options: None,
        )

        NeoV7App.new_chat_in_window(app)
        NeoV7App.new_chat_in_window(app)

        first, second = [build_arg_parser().parse_args(argv[argv.index("neo-v7") + 1:]) for argv, _ in opened]
        self.assertEqual(first.harness, "hfx-v7b")
        self.assertNotEqual(first.session, "default")
        self.assertNotEqual(first.session, second.session)
        self.assertEqual(opened[0][1], "/repo")

    def test_the_edited_file_list_is_dropped_only_when_the_chat_changes(self):
        """A rename or harness switch keeps the list; New Chat and History do not."""
        from hotfix_coder.neo_v7.app import NeoV7App

        session = SimpleNamespace(session_id="one", config={}, mode="coder")
        app = SimpleNamespace(
            _engine=SimpleNamespace(session=session),
            _state={"session_id": "one", "files": [{"path": "a.py"}]},
            _apply_current_model=lambda current: None,
            _engine_current_model=lambda: {},
            _paint_header_identity=lambda: None,
            _sync_model_ready=lambda probe_local=False: True,
        )

        NeoV7App._refresh_from_engine(app)
        self.assertEqual(len(app._state["files"]), 1)

        session.session_id = "two"
        NeoV7App._refresh_from_engine(app)
        self.assertEqual(app._state["files"], [])

    def test_saved_chat_files_stay_in_the_folder_and_never_overwrite(self):
        """A chat name cannot climb out of the folder, and a second save gets a number."""
        import os
        import tempfile
        from datetime import datetime

        from hotfix_coder.neo_v7.kit import export_file_path, export_folder, write_export

        when = datetime(2026, 12, 25, 14, 5, 9)
        with tempfile.TemporaryDirectory() as folder:
            path = export_file_path(folder, "../../etc/pass wd!", "md", when=when)
            self.assertEqual(os.path.dirname(path), folder)
            self.assertEqual(os.path.basename(path), "hotfix-etc-pass-wd-20261225-140509.md")
            self.assertIn("hotfix-chat-", export_file_path(folder, "", "json", when=when))

            first = write_export(folder, "Cache fix", "md", "one")
            second = write_export(folder, "Cache fix", "md", "two")
            self.assertNotEqual(first, second)
            with open(first, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "one")

            self.assertEqual(export_folder(home=folder), folder)
            os.mkdir(os.path.join(folder, "Downloads"))
            self.assertEqual(export_folder(home=folder), os.path.join(folder, "Downloads"))

    def test_the_save_menu_offers_the_full_record_only_when_it_can_be_exported(self):
        """An older harness without the export still gets Copy and Markdown."""
        from hotfix_coder.neo_v7.app import NeoV7App

        def offered(engine):
            shown = []
            app = SimpleNamespace(
                _engine=engine,
                _settings={"motion": "off"},
                push_screen=shown.append,
                _export_folder=lambda: "/tmp/Downloads",
            )
            NeoV7App.open_save_chat_menu(app)
            return [item["id"] for item in shown[0]._items]

        self.assertEqual(offered(SimpleNamespace()), ["copy", "markdown"])
        full = SimpleNamespace(export_metadata_json=lambda **options: "{}")
        self.assertEqual(offered(full), ["copy", "markdown", "json"])

    def test_new_chat_here_leaves_a_running_turn_alone(self):
        """While a turn runs, the person is told to stop it and nothing is cleared."""
        from hotfix_coder.neo_v7.app import NeoV7App

        started = []
        told = []
        app = SimpleNamespace(
            _state={"running": True},
            _new_session=lambda: started.append(True),
            notify=lambda message, **options: told.append(message),
        )

        NeoV7App.new_chat_here(app)
        self.assertEqual((started, len(told)), ([], 1))

        app._state["running"] = False
        NeoV7App.new_chat_here(app)
        self.assertEqual(started, [True])

    def test_choose_wordmark_prefers_the_stacked_five_row_mark(self):
        """A wide and tall budget gets HOTFIX over CODER; short or narrow falls back."""
        from hotfix_coder.neo_v7.wordmark import (
            HOTFIX_CODER_LINE_5,
            HOTFIX_CODER_PLAIN,
            HOTFIX_CODER_STACKED_5,
            choose_wordmark,
        )

        self.assertEqual(choose_wordmark(120, 20), HOTFIX_CODER_STACKED_5)
        self.assertEqual(choose_wordmark(120, 8), HOTFIX_CODER_LINE_5)
        self.assertEqual(choose_wordmark(20, 4), HOTFIX_CODER_PLAIN)

    def test_crimson_palette_id_resolves_to_flame(self):
        """A saved crimson setting still opens the Flame palette."""
        from hotfix_coder.neo_v7.tokens import get_palette, resolve_palette_id

        self.assertEqual(resolve_palette_id("crimson"), "flame")
        self.assertEqual(get_palette("crimson")["label"], "Flame")

    def test_thinking_view_for_uses_engine_fields_or_the_legacy_auto_level(self):
        """A hosted engine reports certified levels; a frozen one falls back to auto."""
        from hotfix_coder.neo_v7.model import thinking_view_for

        hosted = thinking_view_for(
            {"thinking_effective": "high", "thinking_levels": ["low", "high"], "certified": True},
            {},
        )
        self.assertEqual(hosted["thinking"], "high")
        self.assertEqual(hosted["levels"], ["low", "high"])
        self.assertFalse(hosted["legacy"])

        legacy = thinking_view_for({}, {"default_thinking_level": "off"})
        self.assertEqual(legacy["thinking"], "auto")
        self.assertTrue(legacy["legacy"])
        self.assertIn("high", legacy["levels"])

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
        self.assertEqual(missing["cells"][-1], "-")

    def test_found_route_label_names_the_provider_model_and_where_it_is(self):
        """A found row names the provider, the model, and where the key or server is."""
        from hotfix_coder.neo_v7 import i18n
        from hotfix_coder.neo_v7.onboarding import found_route_label

        previous = i18n.current_language()
        self.addCleanup(i18n.set_language, previous)
        i18n.set_language("en")
        cloud = found_route_label({
            "kind": "cloud",
            "provider": "anthropic",
            "provider_name": "Anthropic",
            "model": "claude-sonnet-5-5",
            "source": "environment",
        })
        self.assertIn("Anthropic", cloud)
        self.assertIn("key found in environment", cloud)
        local = found_route_label({
            "kind": "local",
            "provider": "ollama",
            "provider_name": "Ollama",
            "model": "qwen2.5-coder",
            "base_url": "http://localhost:11434/v1",
        })
        self.assertIn("running at localhost:11434/v1", local)

    def test_pending_from_found_route_leaves_the_key_where_it_was_found(self):
        """A found route carries no key, so certification resolves it in place."""
        from hotfix_coder.neo_v7.onboarding import pending_from_found_route

        cloud = pending_from_found_route({
            "kind": "cloud",
            "provider": "anthropic",
            "provider_name": "Anthropic",
            "model": "claude-sonnet-5-5",
            "base_url": "https://api.anthropic.com",
            "secret_slot": "ANTHROPIC_API_KEY",
        })
        self.assertEqual(cloud["raw_key"], "")
        self.assertTrue(cloud["stored_key"])
        self.assertTrue(cloud["auto_pick"])
        self.assertEqual(cloud["base_url"], "")
        self.assertFalse(cloud["local"])
        local = pending_from_found_route({
            "kind": "local",
            "provider": "ollama",
            "provider_name": "Ollama",
            "model": "qwen2.5-coder",
            "base_url": "http://localhost:11434/v1",
            "secret_slot": "",
        })
        self.assertTrue(local["local"])
        self.assertEqual(local["base_url"], "http://localhost:11434/v1")

    def test_found_step_leads_first_run_and_stays_out_of_the_add_flow(self):
        """First run opens on found routes. The add-model flow never shows that step."""
        from hotfix_coder.neo_v7.onboarding import OnboardingScreen

        row = {
            "kind": "cloud",
            "provider": "anthropic",
            "provider_name": "Anthropic",
            "model": "claude-sonnet-5-5",
            "base_url": "https://api.anthropic.com",
            "secret_slot": "ANTHROPIC_API_KEY",
            "source": "environment",
            "detail": "ANTHROPIC_API_KEY found in environment",
        }
        home = tempfile.TemporaryDirectory(prefix="hfx-found-step-")
        self.addCleanup(home.cleanup)
        with mock.patch.dict(os.environ, {"HOTFIX_HOME": home.name}):
            screen = OnboardingScreen(
                {"motion": "off", "palette": "crimson", "yolo_acknowledged": True},
                lambda name: None,
                found_routes=[row],
            )
            self.assertEqual(screen._first_connect_step(), "found")
            self.assertEqual(
                screen._step_order(),
                ["found", "route", "provider", "config", "models", "dictation"],
            )
            screen._via_found = True
            self.assertEqual(screen._step_order(), ["found", "models", "dictation"])

            empty = OnboardingScreen(
                {"motion": "off", "palette": "crimson", "yolo_acknowledged": True},
                lambda name: None,
                found_routes=[],
            )
            self.assertEqual(empty._first_connect_step(), "route")
            self.assertEqual(
                empty._step_order(),
                ["route", "provider", "config", "models", "dictation"],
            )

            add_flow = OnboardingScreen(
                {"motion": "off", "palette": "crimson"},
                lambda name: None,
                single_purpose=True,
                found_routes=[row],
            )
            self.assertNotIn("found", add_flow._step_order())
            self.assertEqual(add_flow._first_connect_step(), "route")



class _SwitchEngine:
    """The engine members a harness switch calls, recording the order of the important ones."""

    def __init__(self, journal, name, harness=None, messages=None):
        self.journal = journal
        self.name = name
        self.session = SimpleNamespace(session_id="s1", cwd="/work", home_dir=None, mode="coder")
        self.messages = messages if messages is not None else [{"role": "user", "content": "hi"}]
        self.running = False
        if harness is not None:
            self.harness = harness

    def is_running(self):
        return self.running

    def save(self):
        return {"session_id": "s1"} if self.messages else None

    def visible_messages(self):
        return self.messages

    def close(self):
        self.journal.append("close " + self.name)


def _switch_stub(engine, open_engine):
    """Return the slice of ``NeoV7App`` a harness switch touches, with nothing painted.

    The switch methods are the real ones; painting is replaced by no-ops and the
    worker runs at once, so the whole sequence happens inside one call.
    """
    from hotfix_coder.neo_v7.app import NeoV7App

    class SwitchStub:
        _switch_harness = NeoV7App._switch_harness
        _open_harness = NeoV7App._open_harness
        _adopt_harness = NeoV7App._adopt_harness
        _harness_switch_failed = NeoV7App._harness_switch_failed
        _close_engine = NeoV7App._close_engine
        _pin_harness = NeoV7App._pin_harness
        _on_harness_switch = NeoV7App._on_harness_switch
        _cannot_send = NeoV7App._cannot_send

        def __getattr__(self, name):
            if name.startswith("_"):
                return lambda *args, **kwargs: None
            raise AttributeError(name)

        def notify(self, message, **_kwargs):
            self.notices.append(message)

        def run_worker(self, work, **_kwargs):
            work()

        def call_from_thread(self, fn, *args):
            fn(*args)

        def query(self, _selector):
            return []

    stub = SwitchStub()
    stub._engine = engine
    stub._open_engine = open_engine
    stub._switching_harness = ""
    stub._resending = False
    stub._bridge = None
    stub._state = {"running": False, "mode": "coder"}
    stub._settings = {"language": "en"}
    stub._turn_prompts = {1: "hi"}
    stub.notices = []
    return stub


class HarnessSwitchTests(unittest.TestCase):
    def run_switch(self, stub, target, journal):
        """Switch ``stub`` to ``target`` with the pin writer and bridge recording into ``journal``."""
        from hotfix_coder.neo_v7 import app as app_module
        from hotfix_harness import generations

        class Bridge:
            def __init__(self, engine, _app):
                self.engine = engine

            def attach(self):
                journal.append("attach " + self.engine.name)

        def pin(generation_id, home_dir=None):
            journal.append("pin " + generation_id)

        with mock.patch.object(generations, "save_harness_pin", side_effect=pin), \
                mock.patch.object(app_module, "EngineBridge", Bridge):
            stub._switch_harness(target)

    def test_carried_model_prefers_the_raw_config_ids(self):
        """A switch must carry the id the session selected, not the adopted display id."""
        from hotfix_coder.neo_v7.kit import carried_model

        engine = FakeEngine()
        engine.session.config["default_provider"] = "cerebras-ai"
        engine.session.config["default_model"] = "qwen-3.8-27b"
        engine.session.provider = "cerebras"
        engine.session.model = "qwen-3.8-27b"
        carried = carried_model(engine)
        self.assertEqual(carried["default_provider"], "cerebras-ai")
        self.assertEqual(carried["default_model"], "qwen-3.8-27b")

    def test_running_harness_is_the_installed_one_unless_the_engine_says(self):
        from hotfix_coder.neo_v7.kit import format_self_report, running_harness
        from hotfix_harness import HARNESS_GENERATION, HARNESS_ID

        self.assertEqual(HARNESS_ID, running_harness(None)["id"])
        self.assertEqual(HARNESS_GENERATION, running_harness(mock.Mock(spec=[]))["label"])

        hosted = SimpleNamespace(
            harness={"id": "neo-01a", "label": "NEO-01A", "version": "0.1.0", "path": "/forge/neo"},
            session=None,
        )
        self.assertEqual("NEO-01A", running_harness(hosted)["label"])
        report = format_self_report(hosted)
        self.assertIn("Harness NEO-01A (neo-01a)", report)
        self.assertIn("Engine /forge/neo", report)

    def test_a_switch_pins_rebinds_then_closes_the_old_engine(self):
        journal = []
        old = _SwitchEngine(journal, "old")
        new = _SwitchEngine(journal, "new", harness={"id": "hfx-v8d", "label": "HFX-V8D"})
        opened = []

        def open_engine(generation_id, **kwargs):
            opened.append((generation_id, kwargs))
            return new

        stub = _switch_stub(old, open_engine)
        self.run_switch(stub, "hfx-v8d", journal)

        self.assertIs(new, stub._engine)
        self.assertEqual(["pin hfx-v8d", "attach new", "close old"], journal)
        self.assertEqual("hfx-v8d", opened[0][0])
        self.assertEqual("s1", opened[0][1]["resume"])
        self.assertEqual("/work", opened[0][1]["workspace"])
        self.assertEqual("", stub._switching_harness)

    def test_a_harness_that_cannot_start_leaves_everything_as_it_was(self):
        journal = []
        old = _SwitchEngine(journal, "old")

        def open_engine(_generation_id, **_kwargs):
            raise ValueError("hfx-v8d is not installed.")

        stub = _switch_stub(old, open_engine)
        self.run_switch(stub, "hfx-v8d", journal)

        self.assertIs(old, stub._engine)
        self.assertEqual([], journal)
        self.assertEqual("", stub._switching_harness)
        self.assertIn("not installed", stub.notices[-1])

    def test_a_switch_with_nothing_said_keeps_the_session_id(self):
        """After ``/new`` the next save must not land on the ``default`` conversation."""
        journal = []
        opened = []

        def open_engine(_generation_id, **kwargs):
            opened.append(kwargs)
            return _SwitchEngine(journal, "new")

        stub = _switch_stub(_SwitchEngine(journal, "old", messages=[]), open_engine)
        self.run_switch(stub, "hfx-v8d", journal)

        self.assertEqual("", opened[0]["resume"])
        self.assertEqual("s1", opened[0]["session_id"])

    def test_a_stopped_harness_resumes_only_what_it_saved(self):
        for saved, expected in (("s1", "s1"), ("", "")):
            journal = []
            opened = []
            old = _SwitchEngine(journal, "old")
            old.stopped = "The HFX-V8D harness stopped."
            old.saved_session_id = saved

            def open_engine(_generation_id, **kwargs):
                opened.append(kwargs["resume"])
                return _SwitchEngine(journal, "new")

            self.run_switch(_switch_stub(old, open_engine), "hfx-v8d", journal)

            self.assertEqual([expected], opened)

    def test_a_missing_record_after_a_stop_starts_fresh(self):
        journal = []
        old = _SwitchEngine(journal, "old")
        old.stopped = "The HFX-V8D harness stopped."
        old.saved_session_id = "s1"
        new = _SwitchEngine(journal, "new")

        def open_engine(_generation_id, **kwargs):
            if kwargs["resume"]:
                # What the installed engine raises; a hosted one raises ValueError.
                raise FileNotFoundError("s1.json")
            return new

        stub = _switch_stub(old, open_engine)
        self.run_switch(stub, "hfx-v8d", journal)

        self.assertIs(new, stub._engine)

    def test_a_turn_started_meanwhile_cancels_the_switch(self):
        journal = []
        old = _SwitchEngine(journal, "old")
        new = _SwitchEngine(journal, "new")

        def open_engine(_generation_id, **_kwargs):
            old.running = True
            return new

        stub = _switch_stub(old, open_engine)
        self.run_switch(stub, "hfx-v8d", journal)

        self.assertIs(old, stub._engine)
        self.assertEqual(["close new"], journal)

    def test_a_running_turn_refuses_the_switch(self):
        journal = []
        old = _SwitchEngine(journal, "old")
        old.running = True
        stub = _switch_stub(old, mock.Mock())

        self.run_switch(stub, "hfx-v8d", journal)

        stub._open_engine.assert_not_called()
        self.assertEqual([], journal)

    def test_picking_the_running_harness_only_moves_the_pin(self):
        from hotfix_harness import HARNESS_ID

        journal = []
        stub = _switch_stub(_SwitchEngine(journal, "old"), mock.Mock())

        self.run_switch(stub, HARNESS_ID, journal)

        stub._open_engine.assert_not_called()
        self.assertEqual(["pin " + HARNESS_ID], journal)

    def test_text_is_held_while_the_harness_is_stopped_but_harness_still_works(self):
        engine = _SwitchEngine([], "old")
        engine.stopped = "The HFX-V8D harness stopped."
        stub = _switch_stub(engine, mock.Mock())

        self.assertTrue(stub._cannot_send("hello"))
        self.assertFalse(stub._cannot_send("/harness hfx-v7c"))

    def test_an_engine_request_to_switch_is_handled_in_this_window(self):
        journal = []
        old = _SwitchEngine(journal, "old")
        old.pending_switch = {"id": "hfx-v8d"}
        new = _SwitchEngine(journal, "new")
        stub = _switch_stub(old, lambda _id, **_kwargs: new)
        stub.exit = mock.Mock()

        from hotfix_coder.neo_v7 import app as app_module
        from hotfix_harness import generations

        with mock.patch.object(generations, "save_harness_pin"), \
                mock.patch.object(app_module, "EngineBridge"):
            stub._on_harness_switch({"type": "harness_switch", "target": "hfx-v8d"})

        self.assertIsNone(old.pending_switch)
        self.assertIs(new, stub._engine)
        stub.exit.assert_not_called()

    def test_the_picker_marks_the_hosted_generation_as_running(self):
        from hotfix_coder.neo_v7.app import NeoV7App
        from hotfix_harness import config, generations

        rows = [
            {"id": "hfx-v7c", "generation": "HFX-V7C", "status": "certified", "active": True},
            {"id": "hfx-v8d", "generation": "HFX-V8D", "status": "experimental", "active": False},
        ]
        engine = _SwitchEngine([], "hosted", harness={"id": "hfx-v8d", "label": "HFX-V8D"})
        shown = []
        stub = SimpleNamespace(
            _engine=engine,
            _settings={"motion": "off"},
            _focus_composer=mock.Mock(),
            push_screen=lambda screen, on_close: shown.append(on_close),
        )

        with mock.patch.object(config, "list_tfc_harnesses", return_value=rows), \
                mock.patch.object(generations, "effective_pin", return_value="hfx-v8d"), \
                mock.patch("hotfix_coder.neo_v7.app.TablePickerModal") as modal:
            NeoV7App.open_harness_modal(stub)

        self.assertEqual("hfx-v8d", modal.call_args[1]["active_id"])
        self.assertEqual(1, len(shown))
        # However the picker closes, the next keystroke belongs to the composer.
        shown[0](None)
        stub._focus_composer.assert_called_once_with()


class _EditComposer:
    """The composer members an edit uses, with no screen."""

    def __init__(self, text=""):
        self.text = text
        self.document = SimpleNamespace(end=(0, 0))

    def load_text(self, text):
        self.text = text

    def clear(self):
        self.text = ""

    def record_sent(self, text):
        pass

    def move_cursor(self, location):
        pass

    def focus(self):
        pass


def _edit_stub(engine, draft=""):
    """Return the slice of ``NeoV7App`` that edits a sent message, with nothing painted.

    The edit methods are the real ones. ``journal`` records what reaches the
    conversation, and ``undo_ok`` decides whether the rewind is accepted.
    """
    from hotfix_coder.neo_v7.app import NeoV7App

    class EditStub:
        begin_edit = NeoV7App.begin_edit
        cancel_edit = NeoV7App.cancel_edit
        _end_edit = NeoV7App._end_edit
        _send_from_composer = NeoV7App._send_from_composer
        _resend_edited = NeoV7App._resend_edited
        _cannot_send = NeoV7App._cannot_send

        def query_one(self, selector, _kind=None):
            return self.composer if selector == "#neo-composer" else mock.Mock()

        def notify(self, message, **_kwargs):
            pass

        def _focus_composer(self):
            pass

        def _submit_prompt(self, text, edit_tid=0):
            if edit_tid:
                self._resend_edited(edit_tid, text)
            else:
                self.journal.append(("send", text))

        def _apply_undo(self, tid, resend=False):
            self.journal.append(("rewind", tid))
            return self.undo_ok

        def _send_to_engine(self, text):
            self.journal.append(("send", text))

        def stop_run(self):
            self.journal.append(("stop",))

        def _when_engine_idle(self, callback, attempts=50, on_timeout=None):
            self.waiting = (callback, on_timeout)

    stub = EditStub()
    stub._engine = engine
    stub._replayer = SimpleNamespace(running=False)
    stub._switching_harness = ""
    stub._resending = False
    stub._editing_tid = 0
    stub._edit_draft = ""
    stub._turn_counter = 3
    stub._turn_prompts = {1: "one", 2: "two", 3: "three"}
    stub.composer = _EditComposer(draft)
    stub.journal = []
    stub.undo_ok = True
    return stub


class EditMessageTests(unittest.TestCase):
    """Edit puts a sent message back in the composer and rewinds only on Send."""

    def test_cancel_leaves_the_conversation_alone_and_returns_the_draft(self):
        stub = _edit_stub(FakeEngine(), draft="half a thought")
        stub.begin_edit(2)
        self.assertEqual("two", stub.composer.text)
        # Moving to another message must not mistake the first one for the draft.
        stub.begin_edit(1)
        self.assertEqual("one", stub.composer.text)
        stub.cancel_edit()
        self.assertEqual("half a thought", stub.composer.text)
        self.assertEqual([], stub.journal)

    def test_send_rewinds_to_the_message_then_sends_the_new_text(self):
        stub = _edit_stub(FakeEngine(), draft="half a thought")
        stub.begin_edit(2)
        stub._send_from_composer("two, changed")
        stub.waiting[0]()
        self.assertEqual([("rewind", 2), ("send", "two, changed")], stub.journal)
        self.assertEqual("half a thought", stub.composer.text)
        stub._send_from_composer("next")
        self.assertEqual(("send", "next"), stub.journal[-1])

    def test_a_running_turn_is_stopped_and_nothing_else_sends_meanwhile(self):
        engine = FakeEngine()
        engine._running = True
        stub = _edit_stub(engine)
        stub.begin_edit(3)
        stub._send_from_composer("three, changed")
        stub._send_from_composer("too soon")
        self.assertEqual([("stop",)], stub.journal)
        stub.waiting[0]()
        self.assertEqual([("stop",), ("rewind", 3), ("send", "three, changed")], stub.journal)

    def test_a_refused_rewind_or_a_timeout_reopens_the_edit(self):
        for outcome in ("refused", "timeout"):
            stub = _edit_stub(FakeEngine())
            stub.undo_ok = False
            stub.begin_edit(2)
            stub._send_from_composer("two, changed")
            stub.waiting[0 if outcome == "refused" else 1]()
            self.assertEqual("two, changed", stub.composer.text, outcome)
            self.assertEqual(2, stub._editing_tid, outcome)
            self.assertFalse(stub._resending, outcome)
            self.assertNotIn(("send", "two, changed"), stub.journal, outcome)

    def test_engine_turn_index_skips_a_steer_the_screen_did_not_count(self):
        from hotfix_coder.neo_v7.model import engine_turn_index

        messages = [{"role": "user", "content": text} for text in ("one", "a steer", "two", "two")]
        prompts = {1: "one", 2: "two", 3: "two"}
        self.assertEqual([1, 3, 4], [engine_turn_index(messages, prompts, tid) for tid in (1, 2, 3)])
        # With nothing to match against, the screen's own number is used.
        self.assertEqual(2, engine_turn_index([], prompts, 2))


class RouteCardLayoutTests(unittest.TestCase):
    """Pure layout choices for the first-run route cards."""

    def test_route_cards_stack_on_a_small_window(self):
        """The two setup cards stack below 100 columns or 30 rows."""
        from hotfix_coder.neo_v7.onboarding import route_cards_stacked

        self.assertTrue(route_cards_stacked(80, 24))
        self.assertFalse(route_cards_stacked(130, 46))
        self.assertFalse(route_cards_stacked(200, 60))

    def test_recovery_retry_is_hidden_when_it_cannot_work(self):
        """Retry Last is withheld for a missing key and an unreachable local server."""
        from hotfix_coder.neo_v7.transcript import recovery_can_retry

        self.assertFalse(recovery_can_retry("missing_api_key"))
        self.assertFalse(recovery_can_retry("local_unreachable"))
        self.assertTrue(recovery_can_retry("ready"))
        self.assertTrue(recovery_can_retry(""))

    def test_model_row_label_marks_current_and_untested_models(self):
        """The picker name cell marks the current model and untested rows."""
        from hotfix_coder.neo_v7 import i18n
        from hotfix_coder.neo_v7.kit import model_row_label
        from hotfix_coder.neo_v7.tokens import GLYPHS

        previous = i18n.current_language()
        self.addCleanup(i18n.set_language, previous)
        i18n.set_language("en")
        self.assertEqual(
            model_row_label("DeepSeek", True, True),
            GLYPHS["bullet_done"] + " " + GLYPHS["check"] + " DeepSeek",
        )
        self.assertEqual(model_row_label("Qwen", False, True), "  " + GLYPHS["check"] + " Qwen")
        self.assertEqual(model_row_label("GLM", False, False), "  x GLM")

    def test_merge_file_change_keeps_both_edits_and_a_write_replaces(self):
        """Review shows every edit in order; a later write replaces the file's lines."""
        from hotfix_coder.neo_v7.kit import merge_file_change, write_review_lines

        rows = merge_file_change([], "calc.py", 1, 1, ["- RATE = 1", "+ RATE = 2"])
        rows = merge_file_change(rows, "calc.py", 1, 1, ["- RATE = 2", "+ RATE = 3"])
        self.assertEqual(rows[0]["hunks"], ["- RATE = 1", "+ RATE = 2", "...", "- RATE = 2", "+ RATE = 3"])
        self.assertEqual((rows[0]["added"], rows[0]["removed"]), (2, 2))

        written = merge_file_change([], "notes.txt", 2, 0, write_review_lines("alpha\nsecond\n"))
        self.assertEqual(written[0]["hunks"], ["+ alpha", "+ second"])

        replaced = merge_file_change(written, "notes.txt", 1, 0, write_review_lines("beta\n"), replaced=True)
        self.assertEqual(replaced[0]["hunks"], ["+ beta"])
        self.assertEqual(replaced[0]["added"], 1)

    def test_friendly_time_and_history_hide_the_environment_notice(self):
        """History shows a short local time, and a notice title becomes the chat name."""
        from datetime import datetime

        from hotfix_coder.environment_notice import NOTICE_HEADER
        from hotfix_coder.neo_v7 import i18n
        from hotfix_coder.neo_v7.kit import friendly_time
        from hotfix_coder.neo_v7.onboarding import ResumeSessionModal

        previous = i18n.current_language()
        self.addCleanup(i18n.set_language, previous)
        i18n.set_language("en")
        now = datetime(2026, 12, 28, 18, 0)
        today = datetime(2026, 12, 28, 9, 14).timestamp()
        yesterday = datetime(2026, 12, 27, 18, 2).timestamp()
        older = datetime(2026, 12, 24, 9, 14).timestamp()
        self.assertEqual(friendly_time(today, now), "Today 09:14")
        self.assertEqual(friendly_time(str(yesterday), now), "Yesterday 18:02")
        self.assertEqual(friendly_time(older, now), "Dec 24 09:14")
        self.assertEqual(friendly_time("already readable", now), "already readable")

        modal = ResumeSessionModal(
            [
                {
                    "session_id": "abc",
                    "updated_at": today,
                    "name": "Invoices",
                    "title": NOTICE_HEADER + " hidden",
                    "turns": 1,
                },
                {
                    "session_id": "def",
                    "updated_at": today,
                    "name": "",
                    "title": NOTICE_HEADER,
                    "turns": 1,
                },
            ],
            on_select=lambda sid: None,
        )
        self.assertEqual(modal._rows[0]["cells"][1], "Invoices")
        self.assertEqual(modal._rows[0]["cells"][2], "Invoices")
        self.assertEqual(modal._rows[1]["cells"][2], "Untitled chat")

    def test_restore_labels_name_the_files(self):
        """The footer names one file or a count, and the notice names each action."""
        from hotfix_coder.neo_v7 import i18n
        from hotfix_coder.neo_v7.kit import restore_button_label, restore_result_text

        previous = i18n.current_language()
        self.addCleanup(i18n.set_language, previous)
        i18n.set_language("en")
        self.assertEqual(restore_button_label(["notes.txt"]), "Restore notes.txt")
        self.assertEqual(restore_button_label(["a.py", "b.py", "c.py"]), "Restore 3 files")
        text = restore_result_text(
            [
                {"action": "remove", "path": "notes.txt"},
                {"action": "restore", "path": "config.py"},
            ]
        )
        self.assertEqual(text, "Removed notes.txt. Restored config.py. Your messages were not undone.")

    def test_secret_card_prompt_leads_with_the_key_name(self):
        """The key card starts with a translated sentence, then the agent's purpose."""
        from hotfix_coder.neo_v7 import i18n
        from hotfix_coder.neo_v7.kit import secret_card_prompt

        previous = i18n.current_language()
        self.addCleanup(i18n.set_language, previous)
        i18n.set_language("en")
        self.assertEqual(
            secret_card_prompt("BRAVE_API_KEY", "Search the web."),
            "Paste your BRAVE_API_KEY key. Search the web.",
        )
        self.assertEqual(
            secret_card_prompt("BRAVE_API_KEY", "Paste your BRAVE_API_KEY key. Search the web."),
            "Paste your BRAVE_API_KEY key. Search the web.",
        )

    def test_slash_list_filters_registry_and_modes(self):
        """Typing /mo offers model and mode; a space closes the list."""
        from hotfix_coder.neo_v7.kit import filter_app_commands
        from hotfix_coder.neo_v7.tokens import APP_ACTIONS, MODES

        commands = [row["command"] for row in filter_app_commands("/mo", APP_ACTIONS, MODES)]
        self.assertIn("/model", commands)
        self.assertIn("/mode", commands)
        self.assertEqual(filter_app_commands("/model deepseek", APP_ACTIONS, MODES), [])
        self.assertEqual(filter_app_commands("hello", APP_ACTIONS, MODES), [])

    def test_help_and_info_and_unknown_command_text(self):
        """Help is grouped, info is a short report, and an unknown command suggests a match."""
        from hotfix_coder.neo_v7 import i18n
        from hotfix_coder.neo_v7.kit import format_help_text, format_info_report, unknown_command_text
        from hotfix_coder.neo_v7.tokens import APP_ACTIONS, slash_commands

        previous = i18n.current_language()
        self.addCleanup(i18n.set_language, previous)
        i18n.set_language("en")
        help_text = format_help_text(APP_ACTIONS)
        self.assertIn("Menu", help_text)
        self.assertIn("/help", help_text)
        self.assertIn("/cd", help_text)
        self.assertIn("/voice", help_text)
        self.assertIn("/dictation", slash_commands())
        self.assertIn("Chats", help_text)
        info = format_info_report(
            {
                "coder_version": "0.18.2",
                "harness_label": "NEO-04B",
                "harness_id": "neo-04b",
                "provider": "openrouter",
                "model": "demo",
                "thinking": "off",
                "mode": "coder",
                "workspace": "/work",
                "home": "/tmp/hotfix",
                "settings": "/tmp/hotfix/settings.json",
                "chats": "/tmp/Downloads",
                "language": "en",
                "theme": "crimson",
                "python": "3.12.11",
                "textual": "8.2.8",
                "search_key": "not saved",
                "mcp": "0",
                "skills": "1",
            }
        )
        self.assertIn("Hotfix Coder 0.18.2", info)
        self.assertIn("neo-04b", info)
        self.assertGreaterEqual(len(info.splitlines()), 8)
        self.assertLessEqual(len(info.splitlines()), 14)
        unknown = unknown_command_text("/exprot", slash_commands())
        self.assertIn("/export", unknown)

    def test_header_icons_collapse_only_when_the_row_cannot_hold_them(self):
        """A wide window keeps every icon; a very narrow one keeps only Settings."""
        from hotfix_coder.neo_v7.app import header_icons_collapsed
        from hotfix_coder.neo_v7.tokens import HEADER_ICONS

        icons = [row["glyph"] for row in HEADER_ICONS]
        self.assertFalse(header_icons_collapsed(130, "NEO-04B", icons))
        self.assertTrue(header_icons_collapsed(80, "NEO-04B", icons))
        self.assertTrue(header_icons_collapsed(60, "NEO-04B", icons))
        self.assertTrue(header_icons_collapsed(40, "NEO-04B", icons))

    def test_activity_label_names_the_running_step(self):
        """The live row turns a tool event into a short present-tense phrase."""
        from hotfix_coder.neo_v7 import i18n
        from hotfix_coder.neo_v7.kit import activity_label

        previous = i18n.current_language()
        self.addCleanup(i18n.set_language, previous)
        i18n.set_language("en")
        self.assertEqual(activity_label("file_read", "tasks.py"), "Reading tasks.py")
        self.assertEqual(activity_label("read", "src/tasks.py"), "Reading tasks.py")
        self.assertEqual(activity_label("grep", "RESET_HOUR"), "Searching for RESET_HOUR")
        self.assertEqual(activity_label("file_edit", "config.py"), "Editing config.py")
        self.assertEqual(activity_label("write", "notes.txt"), "Writing notes.txt")
        self.assertEqual(activity_label("bash_scoped", "pytest -q --tb=short"), "Running: pytest -q --tb=short")
        self.assertEqual(activity_label("web_search", "hotfix coder"), "Searching the web: hotfix coder")
        self.assertEqual(activity_label("web_fetch", "https://example.com/docs"), "Reading example.com")
        self.assertEqual(activity_label("delegate_task", "check the tests"), "Starting a helper: check the tests")
        self.assertEqual(activity_label("job_wait", ""), "Waiting for a running command")
        self.assertEqual(activity_label("mystery", "x"), "Working: mystery")

    def test_model_chip_says_no_model_when_not_ready(self):
        """The chip, welcome card, and side panel share this label."""
        from hotfix_coder.neo_v7 import i18n
        from hotfix_coder.neo_v7.tokens import model_chip_label

        previous = i18n.current_language()
        self.addCleanup(i18n.set_language, previous)
        i18n.set_language("en")
        self.assertEqual(
            model_chip_label({"model": "deepseek/deepseek-v4.1-flash-1017", "model_ready": False}),
            "No model",
        )
        self.assertEqual(
            model_chip_label({"model": "anthropic/claude-sonnet-5.5", "is_local": False}),
            "claude-sonnet-5.5",
        )

    def test_first_run_walks_the_tour_after_language(self):
        """Language is followed by the three tour pages, then connect."""
        from hotfix_coder.neo_v7.onboarding import OnboardingScreen

        screen = OnboardingScreen(
            {"motion": "off", "palette": "crimson"},
            lambda name: None,
            start_step="language",
            found_routes=[],
        )
        self.assertEqual(
            screen._step_order(),
            ["language", "dictation", "theme", "tour_what", "tour_more", "tour_yolo", "route", "provider", "config", "models"],
        )

    def test_dictation_offer_is_first_run_only(self):
        """The dictation offer is on a first run, absent in the add-model flow, and absent once offered."""
        from hotfix_coder.neo_v7.onboarding import OnboardingScreen

        first = OnboardingScreen(
            {"motion": "off", "palette": "crimson"},
            lambda name: None,
            start_step="language",
            found_routes=[],
        )
        self.assertIn("dictation", first._step_order())
        add_flow = OnboardingScreen(
            {"motion": "off", "palette": "crimson"},
            lambda name: None,
            single_purpose=True,
            found_routes=[],
        )
        self.assertNotIn("dictation", add_flow._step_order())
        offered = OnboardingScreen(
            {"motion": "off", "palette": "crimson", "dictation_offered": True},
            lambda name: None,
            start_step="language",
            found_routes=[],
        )
        self.assertNotIn("dictation", offered._step_order())

    def test_named_cloud_providers_leave_custom_off_the_list(self):
        """Custom Connection is a button, so the named list has no custom_api row."""
        from hotfix_coder.neo_v7.onboarding import named_cloud_providers
        from hotfix_coder.neo_v7.tokens import API_PROVIDERS

        ids = [row["id"] for row in named_cloud_providers()]
        self.assertNotIn("custom_api", ids)
        self.assertIn("custom_api", [row["id"] for row in API_PROVIDERS])
        self.assertEqual(ids[0], "openrouter")

    def test_centered_label_pads_a_short_name(self):
        """A language name shorter than the row is padded on the left."""
        from hotfix_coder.neo_v7.onboarding import centered_label

        self.assertEqual(centered_label("English", 11), "  English")
        self.assertEqual(centered_label("English", 7), "English")
        self.assertEqual(centered_label("English", 3), "English")

    def test_link_choice_label_starts_with_the_chevron(self):
        """Connect-page helper rows start with the chevron and a space."""
        from hotfix_coder.neo_v7.onboarding import link_choice_label
        from hotfix_coder.neo_v7.tokens import GLYPHS

        self.assertEqual(link_choice_label("How do I get a key?"), GLYPHS["chevron"] + " How do I get a key?")

    def test_key_help_steps_are_numbered_for_openrouter_and_others(self):
        """OpenRouter key help includes credit; another provider skips that step."""
        from hotfix_coder.neo_v7.onboarding import key_help_instruction_lines

        openrouter = key_help_instruction_lines("openrouter")
        other = key_help_instruction_lines("anthropic")
        self.assertEqual(len(openrouter), 5)
        self.assertTrue(openrouter[1].startswith("2. Add a small amount of credit."))
        self.assertIn("sk-or-", openrouter[3])
        self.assertEqual(len(other), 4)
        self.assertTrue(other[1].startswith("2. Choose Create Key."))
        self.assertNotIn("credit", " ".join(other).lower())

    def test_fit_cell_truncates_with_dots(self):
        """A long model cell ends with ... when it does not fit."""
        from hotfix_coder.neo_v7.onboarding import fit_cell

        self.assertEqual(fit_cell("short", 10), "short")
        self.assertEqual(fit_cell("DeepSeek V4.1 Flash", 10), "DeepSee...")

    def test_sort_setup_models_puts_certified_then_recommended_first(self):
        """Certified rows lead; recommended ids follow among the rest."""
        from hotfix_coder.neo_v7.onboarding import sort_setup_models

        rows = [
            {"id": "other", "certified": False},
            {"id": "rec-b", "certified": False},
            {"id": "done", "certified": True},
            {"id": "rec-a", "certified": False},
        ]
        ordered = sort_setup_models(rows, ["rec-a", "rec-b"])
        self.assertEqual([row["id"] for row in ordered], ["done", "rec-a", "rec-b", "other"])

    def test_models_action_label_follows_certification(self):
        """The Choose a Model button names Chat with Hotfix only after a check."""
        from hotfix_coder.neo_v7.onboarding import models_action_label

        self.assertEqual(models_action_label(True), "Chat with Hotfix")
        self.assertEqual(models_action_label(False), "Select a model.")

    def test_models_table_drops_prices_at_eighty_columns(self):
        """At 80 columns Choose a Model keeps mark, Model, and ID only."""
        from hotfix_coder.neo_v7.onboarding import models_table_shows_prices

        self.assertFalse(models_table_shows_prices(80))
        self.assertTrue(models_table_shows_prices(81))
        self.assertTrue(models_table_shows_prices(130))

    def test_tour_capability_rows_use_four_mode_colors(self):
        """What Hotfix Can Do names four capabilities in four different hues."""
        from hotfix_coder.neo_v7.onboarding import tour_capability_rows
        from hotfix_coder.neo_v7.tokens import MODE_COLORS

        rows = tour_capability_rows()
        self.assertEqual(len(rows), 4)
        labels = [row[0] for row in rows]
        self.assertEqual(labels, ["Build and fix", "Research", "Connect", "Automate"])
        colors = [MODE_COLORS[row[1]] for row in rows]
        self.assertEqual(len(set(colors)), 4)

    def test_secret_service_entry_matches_a_known_key_name(self):
        """A Brave key name finds the Brave registry row; an unknown name does not."""
        from hotfix_coder.neo_v7.kit import secret_service_entry

        brave = secret_service_entry("BRAVE_API_KEY")
        self.assertIsNotNone(brave)
        self.assertEqual(brave["id"], "brave")
        self.assertTrue(str(brave.get("key_url") or "").startswith("http"))
        self.assertIsNone(secret_service_entry("NOT_A_REAL_KEY"))
        self.assertIsNone(secret_service_entry(""))

    def test_collapse_text_keeps_short_messages_and_cuts_long_ones(self):
        """1450 and 1500 stay whole; 1501 and 1550 collapse, preferring a line break."""
        from hotfix_coder.neo_v7.model import collapse_text

        short = "a" * 1450
        shown, collapsed = collapse_text(short, 1500, 1400)
        self.assertEqual(shown, short)
        self.assertFalse(collapsed)

        exact = "b" * 1500
        shown, collapsed = collapse_text(exact, 1500, 1400)
        self.assertEqual(shown, exact)
        self.assertFalse(collapsed)

        over = "c" * 1501
        shown, collapsed = collapse_text(over, 1500, 1400)
        self.assertTrue(collapsed)
        self.assertEqual(shown, "c" * 1400)

        longer = "d" * 1550
        shown, collapsed = collapse_text(longer, 1500, 1400)
        self.assertTrue(collapsed)
        self.assertEqual(len(shown), 1400)

        lined = ("line\n" * 400)
        shown, collapsed = collapse_text(lined, 1500, 1400)
        self.assertTrue(collapsed)
        self.assertTrue(shown.endswith("line"))
        self.assertLessEqual(len(shown), 1400)

    def test_collapse_text_closes_an_open_markdown_fence(self):
        """A cut that lands inside a code fence appends the closing fence."""
        from hotfix_coder.neo_v7.model import collapse_text

        text = "intro\n```\n" + ("x" * 1600)
        shown, collapsed = collapse_text(text, 1500, 1400)
        self.assertTrue(collapsed)
        self.assertTrue(shown.endswith("```"))
        self.assertEqual(shown.count("```") % 2, 0)

    def test_next_step_action_reads_actions_and_exact_phrases_only(self):
        """A named action or an exact phrase runs at once; nearby wording does not."""
        from hotfix_coder.neo_v7.model import next_step_action

        self.assertEqual(next_step_action({"label": "Open the panel", "action": "settings"}), ("settings", ""))
        self.assertEqual(next_step_action({"label": "Theme", "action": "theme", "arg": "flame"}), ("theme", "flame"))
        self.assertEqual(next_step_action("Open Settings"), ("settings", ""))
        self.assertEqual(next_step_action("Open Routines"), ("routines", ""))
        self.assertEqual(next_step_action("Open the Routines dashboard"), ("routines", ""))
        self.assertEqual(next_step_action("Open Chat History"), ("history", ""))
        self.assertEqual(next_step_action("open settings"), ("", ""))
        self.assertEqual(next_step_action("Please open Settings"), ("", ""))
        self.assertEqual(next_step_action({"label": "Show the diff"}), ("", ""))
        self.assertEqual(next_step_action({"label": "Nope", "action": "not-an-action"}), ("", ""))

    def test_clone_group_label_counts_running_and_done_lanes(self):
        """One, two, and three clone lanes each get a Parallel head line."""
        from hotfix_coder.neo_v7.model import clone_group_label

        self.assertEqual(clone_group_label(1, 1), "Parallel . 1 clone . 1 running")
        self.assertEqual(clone_group_label(1, 0), "Parallel . 1 clone . all done")
        self.assertEqual(clone_group_label(2, 2), "Parallel . 2 clones . 2 running")
        self.assertEqual(clone_group_label(2, 1), "Parallel . 2 clones . 1 running")
        self.assertEqual(clone_group_label(3, 2), "Parallel . 3 clones . 2 running")
        self.assertEqual(clone_group_label(3, 0), "Parallel . 3 clones . all done")

    def test_key_text_reads_defaults_and_a_saved_remap(self):
        """The display key follows the default map, then a saved remap."""
        from hotfix_coder.neo_v7.tokens import key_text

        self.assertEqual(key_text("settings"), "Ctrl+S")
        self.assertEqual(key_text("settings", {"settings": "ctrl+e"}), "Ctrl+E")
        self.assertEqual(key_text("theme"), "Ctrl+T / Cmd+T")

    def test_validate_keymap_change_refuses_reserved_bare_and_taken_keys(self):
        """Enter, a bare letter, and a key another command owns are all refused."""
        from hotfix_coder.neo_v7.tokens import validate_keymap_change

        ok, message = validate_keymap_change("settings", "enter")
        self.assertFalse(ok)
        self.assertIn("reserved", message.lower())

        ok, message = validate_keymap_change("settings", "a")
        self.assertFalse(ok)

        ok, message = validate_keymap_change("settings", "ctrl+p")
        self.assertFalse(ok)
        self.assertIn("model", message)

        ok, message = validate_keymap_change("settings", "ctrl+e")
        self.assertTrue(ok)
        self.assertEqual(message, "")

        ok, message = validate_keymap_change("escape", "ctrl+e")
        self.assertFalse(ok)

    def test_save_user_settings_keeps_the_keymap_key(self):
        """A keymap dict round-trips through settings.json."""
        import json
        import tempfile
        from hotfix_harness.config import save_user_settings

        home = tempfile.mkdtemp(prefix="hotfix-keymap-")
        try:
            save_user_settings({"keymap": {"settings": "ctrl+e"}}, home_dir=home)
            path = home + "/settings.json"
            with open(path, encoding="utf-8") as handle:
                data = json.loads(handle.read())
            self.assertEqual(data.get("keymap"), {"settings": "ctrl+e"})
        finally:
            import shutil
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
