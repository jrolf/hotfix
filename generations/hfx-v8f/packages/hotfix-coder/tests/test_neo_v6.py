"""Automated tests for the live ``hotfix neo-v6`` interface."""

import asyncio
from types import SimpleNamespace

from hotfix_coder.neo_v6.app import NeoV6App
from hotfix_coder.neo_v6.kit import NeoComposer, SettingsModal
from hotfix_coder.neo_v6.onboarding import OnboardingScreen
from hotfix_coder.neo_v6.tokens import PALETTES, lerp_hex
from hotfix_coder.neo_v6.transcript import (
    CodeBlockCard,
    DiffCard,
    LaneCard,
    NoticeLine,
    ToolRow,
    TurnFooter,
    TurnPipe,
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
        self.rewound = []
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

    def rewind(self, turn_index):
        self.rewound.append(turn_index)
        return {"turn_index": turn_index, "removed_text": "", "turns": turn_index - 1}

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
        app = NeoV6App(engine=eng, skip_onboarding=True)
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

            # Undo on the only message stops the turn, rewinds the engine, and empties the chat.
            app.undo_from(1)
            await pilot.pause(0.2)
            assert eng.rewound == [1]
            assert comp.text == ""
            assert not list(app.query(UserMessage))
            assert list(app.query("#neo-empty"))

            # Slash command routes to engine.handle_slash
            comp.clear()
            comp.insert("/status")
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert eng.slash_calls == ["/status"]
            assert len(list(app.query(NoticeLine))) >= 1

    asyncio.run(_run())


def test_undo_clears_message_and_everything_after_it():
    """Undo on message 2 of 3 rewinds the engine to turn 2 and leaves only turn 1, composer empty."""

    async def _run():
        eng = FakeEngine()
        app = NeoV6App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            for idx, text in enumerate(["first ask", "second ask", "third ask"], start=1):
                eng.emit({"type": "hotfix_user_message", "text": text, "local_time": "12:00:00"})
                eng.emit({"type": "message_update", "hop": 0, "channel": "text", "delta": "reply %d" % idx})
                eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "reply": "reply %d" % idx})
                await pilot.pause(0.05)
            eng._running = False
            assert len(list(app.query(UserMessage))) == 3
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.insert("draft text")

            second = list(app.query(UserMessage))[1]
            second.query_one(".neo-undo-msg").press()
            await pilot.pause(0.2)

            assert eng.rewound == [2]
            remaining = list(app.query(UserMessage))
            assert [m.text for m in remaining] == ["first ask"]
            assert len(list(app.query(TurnPipe))) == 1
            assert comp.text == ""
            assert app.focused is comp
            assert app._turn_counter == 1

            # The next message continues as turn 2.
            eng.emit({"type": "hotfix_user_message", "text": "new second", "local_time": "12:01:00"})
            await pilot.pause(0.05)
            assert [m.turn_id for m in app.query(UserMessage)] == [1, 2]

    asyncio.run(_run())


def test_layered_shift_enter_modifier_probe_and_backslash():
    """Protocol keys, stubbed macOS modifier probe, and trailing backslash all insert newlines."""
    probe_state = {"held": True}

    async def _run():
        app = NeoV6App(engine=FakeEngine(), skip_onboarding=True)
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
        app = NeoV6App(engine=eng, skip_onboarding=False)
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
            assert app.theme == "neov6-slate-neon"

    asyncio.run(_run())


def test_settings_theme_label_and_gradient_lerp():
    """Settings uses THEME label, lerp_hex interpolates smoothly, and header clock formats date ~ time."""
    from datetime import datetime
    from hotfix_coder.neo_v6.app import _format_header_clock

    assert lerp_hex("#000000", "#ffffff", 0.5) == "#808080"
    assert _format_header_clock(datetime(2026, 9, 3, 14, 23, 43)) == "Thu Sept 03 ~ 14:23:43"

    async def _run():
        app = NeoV6App(engine=FakeEngine(), skip_onboarding=True)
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
    """Neo V6 must never import the legacy ``hotfix_coder.interface`` module."""
    import sys

    had = "hotfix_coder.interface" in sys.modules
    import hotfix_coder.neo_v6  # noqa: F401

    if not had:
        assert "hotfix_coder.interface" not in sys.modules


def test_seven_modes_picker_chip_cycle_and_legacy_alias():
    """Mode picker shows all seven modes, chip shows badge for Thinker, cycle wraps, and agent->Coder."""
    from hotfix_coder.neo_v6.kit import TablePickerModal
    from hotfix_coder.neo_v6.tokens import MODES

    async def _run():
        eng = FakeEngine()
        app = NeoV6App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            # Legacy FakeEngine mode="agent" renders as "Coder".
            btn = app.query_one("#neo-mode-btn")
            assert "Coder" in str(btn.label)

            # Mode picker lists all 7 modes.
            app.open_mode_modal()
            await pilot.pause(0.05)
            assert isinstance(app.screen, TablePickerModal)
            table = app.screen.query_one("#tbl-picker")
            assert table.row_count == 7
            assert [str(key.value) for key in table.rows] == [m["id"] for m in MODES]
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


def test_short_model_names_and_chip():
    """short_model_name strips provider prefixes and the model chip shows no slash."""
    from hotfix_coder.neo_v6.tokens import short_model_name

    assert short_model_name("deepseek/deepseek-v4.1-flash-1017") == "deepseek-v4.1-flash-1017"
    assert short_model_name("qwen4-35b-a3b") == "qwen4-35b-a3b"
    assert short_model_name("") == ""

    async def _run():
        eng = FakeEngine()
        app = NeoV6App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            lbl = str(app.query_one("#neo-model-btn").label)
            assert "/" not in lbl
            assert "deepseek-v4.1-flash-1017" in lbl

    asyncio.run(_run())


def test_credit_fit_and_composer_right_border_alignment():
    """Credit renders full, short, or hidden without breaking composer right border alignment."""
    from hotfix_coder.neo_v6.tokens import GLYPHS

    allowed = {
        "Made with " + GLYPHS["heart"] + " by James Rolfsen",
        "Made with " + GLYPHS["heart"] + " by James",
        "",
    }

    async def _run():
        for w in (200, 120, 100, 80, 60):
            app = NeoV6App(engine=FakeEngine(), skip_onboarding=True)
            async with app.run_test(size=(w, 30)) as pilot:
                await pilot.pause(0.05)
                credit = app.query_one("#neo-credit-link")
                ren = credit.render()
                rendered = ren.plain if hasattr(ren, "plain") else str(ren)
                if not credit.display:
                    rendered = ""
                assert rendered in allowed
                box = app.query_one("#neo-composer-box")
                main_row = app.query_one("#neo-composer-main")
                assert box.region.right >= main_row.region.right

    asyncio.run(_run())


def test_composer_box_click_focuses_composer():
    """Clicking empty space in #neo-composer-box focuses #neo-composer."""

    async def _run():
        app = NeoV6App(engine=FakeEngine(), skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            app.query_one("#neo-rail-btn").focus()
            await pilot.pause(0.02)
            await pilot.click("#neo-composer-box")
            await pilot.pause(0.05)
            assert app.focused is app.query_one("#neo-composer", NeoComposer)

    asyncio.run(_run())


def test_thinking_traces_hop0_and_hop1():
    """Hop 0 thinking creates a collapsed ThoughtBlock; hop 1 thinking lands inside its LaneCard."""
    from hotfix_coder.neo_v6.transcript import ThoughtBlock

    eng = FakeEngine()

    async def _run():
        app = NeoV6App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            eng.emit({"type": "hotfix_user_message", "text": "Trace thinking", "local_time": "12:00:00"})
            eng.emit({"type": "message_update", "hop": 0, "agent_id": "root", "role": "strategist", "channel": "thinking", "delta": "Plan step 1"})
            eng.emit({"type": "hotfix_delegation_node", "run_id": "lane-1", "phase": "started", "role": "scout", "contract": {"objective": "Scan"}, "hop": 1})
            eng.emit({"type": "message_update", "hop": 1, "agent_id": "lane-1", "role": "scout", "channel": "thinking", "delta": "Check files"})
            app._bridge.drain()
            app._flush_stream_queues()
            await pilot.pause(0.05)

            tbs = list(app.query(ThoughtBlock))
            assert len(tbs) == 2
            assert tbs[0]._collapsed is True
            lane = app.query_one(LaneCard)
            assert len(list(lane.query(ThoughtBlock))) == 1
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "cost_usd": 0.0, "event_id": "ev1234567890abcd", "reply": "Ok."})
            await pilot.pause(0.05)

    asyncio.run(_run())


def test_reveal_queue_batch_flush_and_tool_order():
    """RevealQueue paces >20 char batches, passes <=20 chars at once, and flushes before tools."""
    from hotfix_coder.neo_v6.streamer import RevealQueue

    out = []
    q = RevealQueue(out.append, app=None, threshold=20, chars_per_tick=25)
    q.feed("x" * 10)
    q.tick()
    assert out == ["x" * 10]

    out.clear()
    q.feed("y" * 60)
    q.tick()
    assert len(out[0]) == 25
    q.tick()
    assert len(out[1]) == 25
    q.tick()
    assert len(out[2]) == 10
    assert q.pending == ""

    out.clear()
    q.feed("z" * 60)
    q.flush()
    assert out == ["z" * 60]
    assert q.pending == ""

    # Default pacing is 10 chars per 0.05 s, doubling only above a 4000-char backlog.
    from hotfix_coder.neo_v6.kit import ThinkingPulse
    from hotfix_coder.neo_v6.tokens import STREAM_CHARS_PER_TICK, STREAM_TICK_SECONDS

    assert (STREAM_CHARS_PER_TICK, STREAM_TICK_SECONDS) == (10, 0.05)
    assert ThinkingPulse.TICK_SECONDS == 0.18
    out.clear()
    paced = RevealQueue(out.append, app=None)
    paced.feed("a" * 5000)
    paced.tick()
    assert len(out[0]) == 20
    paced.flush()
    out.clear()
    paced.feed("b" * 100)
    paced.tick()
    assert len(out[0]) == 10

    async def _run():
        eng = FakeEngine()
        app = NeoV6App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            eng.emit({"type": "hotfix_user_message", "text": "Order check", "local_time": "12:00:00"})
            eng.emit({"type": "message_update", "hop": 0, "channel": "text", "delta": "A" * 100})
            await pilot.pause(0.04)
            eng.emit({"type": "tool_execution_start", "toolCallId": "t1", "toolName": "read_file", "args": {"path": "a.py"}, "hop": 0})
            await pilot.pause(0.05)
            assert app._prose_queue is None or app._prose_queue.pending == ""
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "cost_usd": 0.0, "event_id": "1234567890abcdef", "reply": ""})
            await pilot.pause(0.05)

    asyncio.run(_run())


def test_no_quote_buttons_and_four_char_trace_copy():
    """No Quote buttons exist; TurnFooter shows 4-char trace + '...' and copies full id."""
    from textual.widgets import Button

    eng = FakeEngine()

    async def _run():
        app = NeoV6App(engine=eng, skip_onboarding=True)
        copied = []
        app.copy_text_with_toast = lambda txt, msg="": copied.append((txt, msg))
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            eng.emit({"type": "hotfix_user_message", "text": "Check actions", "local_time": "12:00:00"})
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "cost_usd": 0.0, "event_id": "abcd1234ef567890", "reply": "Done."})
            await pilot.pause(0.15)

            quote_btns = [b for b in app.query(Button) if str(b.label).strip() == "Quote"]
            assert quote_btns == []
            trace_btn = app.query_one(".neo-footer-trace", Button)
            assert str(trace_btn.label) == "Trace: abcd..."
            assert str(app.query_one(".neo-rec-copy", Button).label) == "Copy Msg"
            await pilot.click(".neo-footer-trace")
            await pilot.pause(0.02)
            assert copied and copied[0][0] == "abcd1234ef567890"

    asyncio.run(_run())


def test_welcome_forge_and_resume_modal():
    """Welcome screen shows no inline session list; Resume a session opens ResumeSessionModal."""
    from hotfix_coder.neo_v6.onboarding import ResumeSessionModal

    async def _run():
        app = NeoV6App(engine=FakeEngine(), skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            assert not list(app.query("#neo-empty-recent"))
            await pilot.click("#neo-welcome-resume")
            await pilot.pause(0.05)
            assert isinstance(app.screen, ResumeSessionModal)
            await pilot.press("escape")
            await pilot.pause(0.05)

    asyncio.run(_run())


def test_jump_to_latest_above_composer():
    """Jump to latest button sits directly above the composer box."""

    async def _run():
        app = NeoV6App(engine=FakeEngine(), skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            jump = app.query_one("#neo-jump-latest")
            jump.add_class("shown")
            await pilot.pause(0.05)
            box = app.query_one("#neo-composer-box")
            assert jump.region.bottom == box.region.y

    asyncio.run(_run())


def _emit_six_specialist_turn(app):
    """Drive one realistic turn: thought, prose, tool, a parallel group with a nested lane,
    a sequential lane, a verifier notice, closing prose, and the turn footer."""
    ev = app._on_ui_event
    ev({"type": "user_message", "text": "Invoke each specialist once.", "stamp": "12:00:00.00"})
    ev({"type": "thinking_delta", "hop": 0, "role": "strategist", "delta": "Plan a tiny bounded task for each specialist."})
    ev({"type": "prose_delta", "delta": "Round 1 - five specialists in parallel."})
    ev({"type": "prose_end"})
    ev({"type": "tool_start", "id": "t1", "name": "read_file", "detail": "greet.py"})
    ev({"type": "tool_end", "id": "t1", "summary": "15 lines"})
    ev({"type": "delegation_open", "id": "d1", "concurrency": "parallel", "count": 3})
    ev({"type": "lane_open", "id": "l1", "role": "scout", "label": "## Task (verbatim)\n\n**Read** exactly one file", "parent": None})
    ev({"type": "lane_open", "id": "l2", "role": "researcher", "label": "Perform exactly one web search", "parent": None})
    ev({"type": "lane_open", "id": "l3", "role": "architect", "label": "Produce a design sketch only", "parent": None})
    ev({"type": "lane_open", "id": "n1", "role": "verifier", "label": "Check the scout's line count", "parent": "l1"})
    ev({"type": "lane_step", "id": "l1", "text": "read_slice greet.py"})
    ev({"type": "lane_text", "agent_id": "l2", "delta": "I'll run the single required search.\nPython 3.13 was released Oct 7, 2024."})
    ev({"type": "thinking_delta", "hop": 1, "agent_id": "l3", "role": "architect", "delta": "Check belongs in main()."})
    ev({"type": "lane_step", "id": "n1", "text": "wc -l greet.py"})
    ev({"type": "lane_close", "id": "n1", "summary": "done", "duration": 0, "actions": 1})
    for lid in ("l1", "l2", "l3"):
        ev({"type": "lane_close", "id": lid, "summary": "done", "duration": 1, "actions": 1})
    ev({"type": "delegation_close", "id": "d1"})
    ev({"type": "delegation_open", "id": "d2", "concurrency": "sequential", "count": 1})
    ev({"type": "lane_open", "id": "l4", "role": "builder", "label": "Write greet.py", "parent": None})
    ev({"type": "lane_step", "id": "l4", "text": "write greet.py"})
    ev({"type": "lane_close", "id": "l4", "summary": "done", "duration": 2, "actions": 1})
    ev({"type": "delegation_close", "id": "d2"})
    ev({"type": "hotfix_verifier_gate", "status": "passed", "defect_count": 0})
    ev({"type": "thinking_delta", "hop": 0, "role": "strategist", "delta": "All back."})
    ev({"type": "prose_delta", "delta": "All six specialists invoked and returned."})
    ev({"type": "turn_end", "status": "Done", "duration": 9, "turn_cost": 0.0082, "trace_id": "56Q7abcdef012345", "ok": True})
    app._flush_stream_queues()


def _assert_pipe_geometry(app):
    """Every visible PipeFrame draws one unbroken curve, and every child sits on column +3."""
    from hotfix_coder.neo_v6.transcript import PipeFrame

    lines = [strip.text for strip in app.screen._compositor.render_strips()]
    frames = [f for f in app.query(PipeFrame) if f.region.height > 0]
    assert frames, "no visible pipe frames"
    for frame in frames:
        reg = frame.region
        x = reg.x
        assert reg.bottom <= len(lines), "frame %r extends past the screen" % frame
        assert lines[reg.y][x] == "\u256d", (frame, lines[reg.y])
        assert lines[reg.y][x + 1] == "\u2500", (frame, lines[reg.y])
        assert lines[reg.bottom - 1][x] == "\u2570", (frame, lines[reg.bottom - 1])
        assert lines[reg.bottom - 1][x + 1] == "\u2500", (frame, lines[reg.bottom - 1])
        for y in range(reg.y + 1, reg.bottom - 1):
            assert lines[y][x] == "\u2502", ("gap in %r at row %d" % (frame, y), lines[y])
            assert lines[y][x + 1] == " ", ("gutter overwritten in %r at row %d" % (frame, y), lines[y])
        # The head label begins exactly on the text column.
        assert lines[reg.y][x + 3] != " ", (frame, lines[reg.y])
        for child in frame.children:
            if child.region.height > 0:
                assert child.region.x == x + 3, (frame, child, child.region)
        body = frame.query_one(".neo-pipe-body")
        for child in body.children:
            if child.region.height > 0:
                assert child.region.x == x + 3, (frame, child, child.region)


def test_pipe_geometry_is_unbroken_at_every_width_and_density():
    """The strategist, group, lane, and nested-lane pipes are single aligned curves."""
    async def _run(width, density):
        app = NeoV6App(settings={"density": density, "motion": "off", "rail": "hidden"}, skip_onboarding=True)
        async with app.run_test(size=(width, 120)) as pilot:
            await pilot.pause(0.05)
            _emit_six_specialist_turn(app)
            await pilot.pause(0.2)
            app.query_one("#neo-stage").scroll_home(animate=False)
            await pilot.pause(0.05)
            _assert_pipe_geometry(app)

    for width in (80, 120, 160):
        for density in ("expanded", "live"):
            asyncio.run(_run(width, density))


async def _settle(pilot, predicate, timeout=3.0):
    """Poll until ``predicate()`` holds; Markdown reflow is asynchronous under load."""
    waited = 0.0
    while waited < timeout:
        if predicate():
            return True
        await pilot.pause(0.05)
        waited += 0.05
    return predicate()


def test_follow_scroll_user_intent_and_tail_pad():
    """Streaming keeps the view at the end; wheel-up releases; reaching the tail pad re-arms;
    submitting always resumes following."""
    wheel = SimpleNamespace(ctrl=False, shift=False, stop=lambda: None)
    eng = FakeEngine()

    async def _run():
        app = NeoV6App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause(0.05)
            stage = app.query_one("#neo-stage")
            eng.emit({"type": "hotfix_user_message", "text": "Stream a lot", "local_time": "12:00:00"})
            for idx in range(120):
                app._on_ui_event({"type": "prose_delta", "delta": "Line %d of a long streamed reply.\n\n" % idx})
            app._flush_stream_queues()
            await _settle(pilot, lambda: stage.max_scroll_y > 20 and stage.scroll_y == stage.max_scroll_y)
            assert stage.follow is True
            assert stage.max_scroll_y > 20
            assert stage.scroll_y == stage.max_scroll_y

            # Wheel up releases follow; later growth must not move the view.
            for _ in range(3):
                stage._on_mouse_scroll_up(wheel)
            await pilot.pause(0.1)
            assert stage.follow is False
            assert app.query_one("#neo-jump-latest").has_class("shown")
            held = stage.scroll_y
            for idx in range(30):
                app._on_ui_event({"type": "prose_delta", "delta": "More text %d.\n\n" % idx})
            app._flush_stream_queues()
            await pilot.pause(0.3)
            assert stage.scroll_y == held
            assert stage.follow is False

            # Scrolling down until a tail-pad row is visible re-arms follow.
            for _ in range(200):
                if stage.follow:
                    break
                stage._on_mouse_scroll_down(wheel)
                await pilot.pause(0.01)
            assert stage.follow is True
            assert not app.query_one("#neo-jump-latest").has_class("shown")

            # Release again, then a new submit resumes following and lands at the end.
            stage._on_mouse_scroll_up(wheel)
            stage._on_mouse_scroll_up(wheel)
            await pilot.pause(0.05)
            assert stage.follow is False
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.insert("Next question")
            await pilot.press("enter")
            await _settle(pilot, lambda: stage.scroll_y == stage.max_scroll_y)
            assert stage.follow is True
            assert stage.scroll_y == stage.max_scroll_y

    asyncio.run(_run())


def test_brand_flame_and_warm_accents():
    """Top-left brand is the fire emoji; user card and Send use brass, Stop uses ember_deep."""
    from textual.widgets import Button

    from hotfix_coder.neo_v6.tokens import accent_roles

    async def _run():
        app = NeoV6App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            strips = app.screen._compositor.render_strips()
            assert "\U0001F525 Hotfix Coder" in strips[0].text
            accents = accent_roles(app._settings["palette"])
            send = app.query_one("#neo-primary-btn")
            assert send.styles.color.hex.lower() == accents["brass"]
            app._on_ui_event({"type": "user_message", "text": "hi", "turn_id": 1})
            await pilot.pause(0.1)
            card = app.query_one(".neo-user-msg")
            assert card.styles.border_top[1].hex.lower() == accents["brass"]
            assert card.border_title in (None, "")
            assert card.border_subtitle in (None, "")
            assert len(card.query(".neo-who-user")) == 1
            assert [str(b.label) for b in card.query(Button)] == ["Undo", "Copy Msg"]
            assert send.has_class("stop")
            assert send.styles.background.hex.lower() == accents["ember_deep"]

    asyncio.run(_run())


def test_welcome_wordmark_and_mode_chips_fit_every_width():
    """HOTFIX CODER renders whole (never clipped) and every mode chip is fully visible."""
    from hotfix_coder.neo_v6.onboarding import pack_rows
    from hotfix_coder.neo_v6.tokens import MODES
    from hotfix_coder.neo_v6.wordmark import HOTFIX_CODER_LINE_5, WORDMARK_VARIANTS

    assert pack_rows([5, 5, 5], 11) == [[0, 1], [2]]
    assert len(HOTFIX_CODER_LINE_5) == 5

    async def _check(width):
        app = NeoV6App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(width, 44)) as pilot:
            await pilot.pause(0.2)
            screen_rows = [strip.text for strip in app.screen._compositor.render_strips()]
            screen_text = "\n".join(screen_rows)
            # Some variant must be drawn whole: every one of its rows present on screen.
            drawn = [
                v for v in WORDMARK_VARIANTS
                if all(row.strip() in screen_text for row in v)
            ]
            assert drawn, "no complete wordmark variant at width %d" % width
            if width >= 160:
                assert any(v is HOTFIX_CODER_LINE_5 for v in drawn)
            if width == 50:
                # 44 rows leave room for a block variant even in a narrow column.
                assert any(len(v) > 1 for v in drawn)
            assert "C  O  D  E  R" not in screen_text
            card = app.query_one("#neo-empty")
            inner = card.content_region
            chips = list(app.query(".welcome-mode-btn"))
            assert len(chips) == len(MODES)
            for chip in chips:
                region = chip.region
                assert region.x >= inner.x and region.right <= inner.right, (width, str(chip.label))
                assert str(chip.label) in screen_rows[region.y]

    for width in (50, 80, 120, 160):
        asyncio.run(_check(width))


def test_mode_picker_is_navigable_table():
    """Ctrl+M opens a Mode / Promise / Current table; arrows move rows and Enter switches mode."""
    from textual.widgets import DataTable

    from hotfix_coder.neo_v6.kit import TablePickerModal
    from hotfix_coder.neo_v6.tokens import MODES

    async def _run():
        app = NeoV6App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            app.open_mode_modal()
            await pilot.pause(0.2)
            assert isinstance(app.screen, TablePickerModal)
            table = app.screen.query_one(DataTable)
            assert [str(c.label) for c in table.columns.values()] == ["Mode", "Promise", "Current"]
            assert table.row_count == len(MODES)
            assert app.screen.focused is table
            start = table.cursor_row
            await pilot.press("down")
            await pilot.pause(0.05)
            assert table.cursor_row == start + 1
            target = MODES[start + 1]["id"]
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert not isinstance(app.screen, TablePickerModal)
            assert app._state["mode"] == target

    asyncio.run(_run())


def test_clipboard_native_fallback_and_composer_cut():
    """Copy reaches the OS tool; composer Cut removes text and puts it on the clipboard."""
    from hotfix_coder.neo_v6.kit import copy_native_clipboard, native_clipboard_command

    on_path = lambda name: "/usr/bin/" + name
    assert native_clipboard_command("darwin", which=on_path) == ["pbcopy"]
    assert native_clipboard_command("win32", which=on_path) == ["clip"]
    assert native_clipboard_command("linux", which=on_path, environ={"WAYLAND_DISPLAY": "w"}) == ["wl-copy"]
    assert native_clipboard_command("linux", which=on_path, environ={})[0] == "xclip"
    assert native_clipboard_command("linux", which=lambda name: None, environ={}) is None

    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs["input"]))
        return SimpleNamespace(returncode=0)

    assert copy_native_clipboard("h\u00e9llo", command=["pbcopy"], run=fake_run) is True
    assert calls == [(["pbcopy"], "h\u00e9llo".encode("utf-8"))]

    def broken_run(argv, **kwargs):
        raise OSError("missing")

    assert copy_native_clipboard("x", command=["pbcopy"], run=broken_run) is False

    async def _run():
        app = NeoV6App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.focus()
            comp.insert("cut me please")
            comp.select_all()
            await pilot.press("ctrl+x")
            await pilot.pause(0.05)
            assert comp.text == ""
            assert app.clipboard == "cut me please"

            app.copy_text_with_toast("copied words", "Copied")
            assert app.clipboard == "copied words"

    asyncio.run(_run())


def test_credit_is_whole_or_absent_at_every_width():
    """Sweep widths 60-200: credit is "James Rolfsen", "James", or nothing; session cost is whole or absent."""
    import re

    whole = re.compile("Made with \u2665 by James( Rolfsen)?(?![A-Za-z])")

    async def _check(width):
        app = NeoV6App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(width, 40)) as pilot:
            await pilot.pause(0.2)
            row = app.query_one("#neo-controls-inside")
            line = app.screen._compositor.render_strips()[row.region.y].text
            seen = "Made" in line or "by J" in line
            if seen:
                assert whole.search(line), (width, line)
            # The session cost follows the same rule: whole or absent.
            if "Sess" in line:
                assert re.search(r"Session: \$\d+\.\d{4}", line), (width, line)
            return seen and "Rolfsen" in line

    full_seen = False
    for width in range(60, 201, 10):
        full_seen = asyncio.run(_check(width)) or full_seen
    assert full_seen, "the full credit should appear at the widest sizes"


def test_stop_shows_stopping_drops_late_events_and_watchdog_closes_turn():
    """Stop reads "Stopping..." at once, ignores late content, and closes locally after the watchdog."""

    async def _run():
        eng = FakeEngine()
        eng.abort = lambda: setattr(eng, "aborted", eng.aborted + 1)  # a hung engine ignores abort
        app = NeoV6App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        app.STOP_WATCHDOG_S = 0.3
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.insert("Grep everything")
            await pilot.press("enter")
            await pilot.pause(0.05)
            eng.emit({"type": "message_update", "hop": 0, "channel": "text", "delta": "Searching..."})
            await pilot.pause(0.1)

            await pilot.press("escape")
            await pilot.pause(0.02)
            assert eng.aborted == 1
            assert str(app.query_one("#neo-primary-btn").label) == "Stopping..."

            # Late content from the aborting turn never renders.
            app._on_ui_event({"type": "tool_start", "id": "late", "name": "grep", "args": {"pattern": "x"}, "hop": 0})
            assert not list(app.query(ToolRow))

            await pilot.pause(0.5)
            footers = list(app.query(TurnFooter))
            assert len(footers) == 1
            assert str(app.query_one("#neo-primary-btn").label) == "Send"

            # The engine's real (late) turn end is ignored: still one footer.
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 9, "aborted": True, "reply": ""})
            await pilot.pause(0.1)
            assert len(list(app.query(TurnFooter))) == 1

            # A message sent while the engine is still unwinding waits for idle.
            comp.insert("Next")
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert eng.submitted == ["Grep everything"]
            eng._running = False
            await pilot.pause(0.3)
            assert eng.submitted == ["Grep everything", "Next"]

    asyncio.run(_run())


def test_stop_with_prompt_engine_end_cancels_watchdog():
    """When the engine ends the turn promptly after Stop, there is exactly one Stopped footer."""

    async def _run():
        eng = FakeEngine()
        app = NeoV6App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        app.STOP_WATCHDOG_S = 0.3
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.insert("Do work")
            await pilot.press("enter")
            await pilot.pause(0.05)
            eng._running = True
            eng.abort = lambda: None
            await pilot.press("escape")
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "aborted": True, "reply": ""})
            eng._running = False
            await pilot.pause(0.5)
            footers = list(app.query(TurnFooter))
            assert len(footers) == 1
            assert app._stopping_tid is None and app._abandoned_tid is None

    asyncio.run(_run())
