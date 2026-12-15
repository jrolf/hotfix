"""Automated tests for the live ``hotfix neo-v5`` interface."""

import asyncio
from types import SimpleNamespace

from hotfix_coder.neo_v5.app import NeoV5App
from hotfix_coder.neo_v5.kit import NeoComposer, SettingsModal
from hotfix_coder.neo_v5.onboarding import OnboardingScreen
from hotfix_coder.neo_v5.tokens import PALETTES, lerp_hex
from hotfix_coder.neo_v5.transcript import (
    CodeBlockCard,
    DiffCard,
    LaneCard,
    NoticeLine,
    ToolRow,
    TurnFooter,
    UserMessage,
)


class FakeEngine:
    """Minimal ``SessionEngine`` stub emitting real engine event dicts."""

    def __init__(self):
        self._listeners = []
        self._running = False
        self.submitted = []
        self.answered = []
        self.aborted = 0
        self.slash_calls = []
        self.session = SimpleNamespace(
            provider="openrouter",
            model="deepseek/deepseek-v4.1-flash-1017",
            mode="agent",
            cwd="/tmp/scratch",
            session_id="sess-test-1234",
            config={"default_thinking_level": "medium", "theme": "crimson"},
        )

    def add_listener(self, fn):
        self._listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self._listeners:
            self._listeners.remove(fn)

    def emit(self, event):
        for fn in list(self._listeners):
            fn(event)

    def is_running(self):
        return self._running

    def submit(self, text):
        self.submitted.append(text)
        self._running = True
        self.emit({"type": "hotfix_user_message", "text": text, "local_time": "14:00:00.00"})
        return {"started": True}

    def answer(self, value, request_id=None):
        self.answered.append((value, request_id))

    def abort(self):
        self.aborted += 1
        self._running = False

    def handle_slash(self, text):
        self.slash_calls.append(text)
        return {"message": "Slash handled: " + text}

    def set_mode(self, mode):
        self.session.mode = mode
        self.emit({"type": "mode_changed", "mode": mode})
        return mode

    def set_model(self, provider, model):
        self.session.provider = provider
        self.session.model = model
        self.emit({"type": "model_changed", "provider": provider, "model": model})

    def set_thinking_level(self, level):
        self.session.config["default_thinking_level"] = level
        self.emit({"type": "thinking_level_changed", "level": level})
        return level

    def set_theme(self, name, persist=True):
        self.session.config["theme"] = name

    def parse_model_target(self, raw):
        return ("openrouter", str(raw).strip())

    def list_models(self):
        return [
            {"id": "deepseek/deepseek-v4.1-flash-1017", "provider": "openrouter", "cost": {"input": 0.14, "output": 0.28}, "contextWindow": 131072},
            {"id": "anthropic/claude-sonnet-5.5", "provider": "openrouter", "cost": {"input": 3.0, "output": 15.0}, "contextWindow": 200000},
        ]

    def list_sessions(self):
        return []

    def visible_messages(self):
        return []

    def log_events(self, limit=150):
        return [{"local_time": "14:00:00", "type": "boot", "text": "FakeEngine ready"}]

    def transcript_markdown(self):
        return "# Transcript\n\nHello"


def test_engine_bridge_streaming_tools_delegation_question_and_retract():
    """EngineBridge drives tools, nested lanes, diffs, Copy Text, question answer, and Retract."""
    eng = FakeEngine()

    async def _run():
        app = NeoV5App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.insert("Fix retry backoff")
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert eng.submitted == ["Fix retry backoff"]

            eng.emit({"type": "tool_execution_start", "toolCallId": "t1", "toolName": "read_file", "args": {"path": "retry.py"}, "hop": 0})
            eng.emit({"type": "tool_execution_end", "toolCallId": "t1", "toolName": "read_file", "args": {"path": "retry.py"}, "result": "ok", "hop": 0})
            eng.emit({"type": "hotfix_delegation_node", "run_id": "r1", "phase": "started", "role": "builder", "contract": {"objective": "Patch retry.py"}, "hop": 1})
            eng.emit({"type": "tool_execution_start", "toolCallId": "t2", "toolName": "write", "agent_id": "r1", "args": {"path": "retry.py", "content": "def f():\n    return 1\n"}, "hop": 1})
            eng.emit({"type": "tool_execution_end", "toolCallId": "t2", "toolName": "write", "agent_id": "r1", "args": {"path": "retry.py", "content": "def f():\n    return 1\n"}, "result": "wrote", "hop": 1})
            eng.emit({"type": "hotfix_delegation_node", "run_id": "r1", "phase": "finished", "role": "builder", "status": "done", "seconds": 2, "actions": 1, "hop": 1})
            eng.emit({"type": "message_update", "hop": 0, "channel": "text", "delta": "Patched retry.py cleanly."})
            eng.emit({"type": "hotfix_mmu_telemetry", "hop": 0, "agent_id": "root", "prompt_tokens": 5000, "cap_tokens": 128000, "cost_usd": 0.0025})
            eng.emit({"type": "extension_ui_request", "request_id": "req-1", "title": "Run full suite?", "options": ["Yes", "No"]})
            await pilot.pause(0.1)

            assert len(list(app.query(ToolRow))) == 1
            assert len(list(app.query(LaneCard))) == 1
            code_cards = list(app.query(CodeBlockCard))
            assert len(code_cards) == 1
            assert str(code_cards[0].query_one(".neo-code-copy").label) == "Copy Text"

            await pilot.press("1")
            await pilot.pause(0.05)
            assert eng.answered == [("Yes", "req-1")]

            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 3, "cost_usd": 0.0025, "trace_id": "tr-1", "reply": "Patched retry.py cleanly."})
            await pilot.pause(0.1)
            assert len(list(app.query(TurnFooter))) == 1

            # Retract puts the prompt back in the composer
            app.retract_turn(1)
            await pilot.pause(0.05)
            assert comp.text == "Fix retry backoff"

            # Slash command routes to engine.handle_slash
            comp.clear()
            comp.insert("/status")
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert eng.slash_calls == ["/status"]
            assert len(list(app.query(NoticeLine))) >= 1

    asyncio.run(_run())


def test_layered_shift_enter_modifier_probe_and_backslash():
    """Protocol keys, stubbed macOS modifier probe, and trailing backslash all insert newlines."""
    probe_state = {"held": True}

    async def _run():
        app = NeoV5App(engine=FakeEngine(), skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            comp = app.query_one("#neo-composer", NeoComposer)
            comp._modifier_probe = lambda: probe_state["held"]
            comp.focus()
            comp.insert("Para 1")
            await pilot.press("enter")
            comp.insert("Para 2\\")
            probe_state["held"] = False
            await pilot.press("enter")
            comp.insert("Para 3")
            await pilot.pause(0.05)
            assert comp.text == "Para 1\nPara 2\nPara 3"
            assert not app._engine.submitted

            await pilot.press("enter")
            await pilot.pause(0.05)
            assert app._engine.submitted == ["Para 1\nPara 2\nPara 3"]

    asyncio.run(_run())


def test_onboarding_deepseek_first_and_vertical_theme_preview():
    """ModelChooser front-loads DeepSeek V4.1 and Theme page previews all 7 themes vertically."""
    eng = FakeEngine()

    async def _run():
        app = NeoV5App(engine=eng, skip_onboarding=False)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            # Launch onboarding explicitly to test route -> model chooser -> theme preview
            app.push_screen(OnboardingScreen(app._settings, app._preview_palette, engine=eng))
            await pilot.pause(0.1)
            await pilot.click("#onb-choose-api")
            await pilot.pause(0.1)

            rec_btn = app.screen.query_one("#onb-use-recommended")
            assert "DeepSeek V4.1" in str(rec_btn.label)
            alt_panel = app.screen.query_one("#onb-alt-panel")
            assert alt_panel.has_class("hidden")
            await pilot.click("#onb-alt-toggle")
            await pilot.pause(0.05)
            assert not alt_panel.has_class("hidden")

            await pilot.click("#onb-use-recommended")
            await pilot.pause(0.1)
            assert app.screen._step == "theme"
            tlist = app.screen.query_one("#onb-theme-list")
            assert tlist.option_count == len(PALETTES) == 7
            await pilot.press("down")
            await pilot.pause(0.05)
            assert app.theme == "neov5-slate-neon"

    asyncio.run(_run())


def test_settings_theme_label_and_gradient_lerp():
    """Settings uses THEME label, lerp_hex interpolates smoothly, and header clock formats date ~ time."""
    from datetime import datetime
    from hotfix_coder.neo_v5.app import _format_header_clock

    assert lerp_hex("#000000", "#ffffff", 0.5) == "#808080"
    assert _format_header_clock(datetime(2026, 9, 3, 14, 23, 43)) == "Thu Sept 03 ~ 14:23:43"

    async def _run():
        app = NeoV5App(engine=FakeEngine(), skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            app.open_settings_modal()
            await pilot.pause(0.1)
            assert isinstance(app.screen, SettingsModal)
            labels = [str(lbl.render()) for lbl in app.screen.query(".settings-label")]
            assert "THEME" in labels
            assert "COLOR PALETTE" not in labels

    asyncio.run(_run())


def test_v5_never_imports_old_interface():
    """Neo V5 must never import the legacy ``hotfix_coder.interface`` module."""
    import sys

    had = "hotfix_coder.interface" in sys.modules
    import hotfix_coder.neo_v5  # noqa: F401

    if not had:
        assert "hotfix_coder.interface" not in sys.modules


def test_seven_modes_picker_chip_cycle_and_legacy_alias():
    """Mode picker shows all seven modes, chip shows badge for Thinker, cycle wraps, and agent->Coder."""
    from hotfix_coder.neo_v5.kit import OptionPickerModal
    from hotfix_coder.neo_v5.tokens import MODES

    async def _run():
        eng = FakeEngine()
        app = NeoV5App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            # Legacy FakeEngine mode="agent" renders as "Coder".
            btn = app.query_one("#neo-mode-btn")
            assert "Coder" in str(btn.label)

            # Mode picker lists all 7 modes.
            app.open_mode_modal()
            await pilot.pause(0.05)
            assert isinstance(app.screen, OptionPickerModal)
            olist = app.screen.query_one("#opt-picker-list")
            assert len(olist.options) == 7
            assert [opt.id for opt in olist.options] == [m["id"] for m in MODES]
            await pilot.press("escape")
            await pilot.pause(0.05)

            # Thinker shows READ ONLY badge on chip.
            app._set_mode("thinker")
            await pilot.pause(0.05)
            assert "Thinker  READ ONLY" in str(app.query_one("#neo-mode-btn").label)

            # Cycle wraps around all 7 modes back to thinker.
            seen = []
            for _ in range(7):
                app.action_cycle_mode()
                seen.append(app._state["mode"])
            assert len(seen) == 7
            assert seen[-1] == "thinker"

    asyncio.run(_run())
