"""Automated tests for the live ``hotfix neo-v7`` interface."""

import asyncio
from types import SimpleNamespace

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.kit import NeoComposer, SettingsModal, StopLink, TurnLiveRow
from hotfix_coder.neo_v7.onboarding import OnboardingScreen
from hotfix_coder.neo_v7.tokens import PALETTES, lerp_hex
from hotfix_coder.neo_v7.transcript import (
    CodeBlockCard,
    DiffCard,
    LaneCard,
    ModeSwitchCard,
    NextStepChips,
    NoticeLine,
    QuestionCard,
    ProseBlock,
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
        self.capabilities = set()
        self.shown_steps = []
        self.languages = []
        self.set_model_calls = []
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

    def declare_client_capabilities(self, capabilities):
        self.capabilities = set(capabilities)

    def set_language(self, language):
        self.languages.append(language)

    def note_next_steps_shown(self, steps):
        self.shown_steps.append(list(steps))

    def rewind(self, turn_index):
        self.rewound.append(turn_index)
        return {"turn_index": turn_index, "removed_text": "", "turns": turn_index - 1}

    def handle_slash(self, text):
        self.slash_calls.append(text)
        return {"output": "Slash handled: " + text, "quit": False}

    def set_mode(self, mode):
        self.session.mode = mode
        self.emit({"type": "mode_changed", "mode": mode})
        return mode

    def set_name(self, name):
        self.session_name = str(name or "").strip()[:60]
        return self.session_name

    def state(self):
        return {"name": getattr(self, "session_name", ""), "sessionId": self.session.session_id}

    def set_model(self, provider, model):
        self.session.provider = provider
        self.session.model = model
        self.set_model_calls.append((provider, model))
        self.emit({"type": "model_changed", "provider": provider, "model": model, "current": self.current_model()})

    def current_model(self):
        """Same shape as ``SessionEngine.current_model()``; local when the provider is."""
        is_local = self.session.provider in ("ai-server-01", "mlx", "ollama", "vllm", "local-8000")
        thinking = str(self.session.config.get("thinking_effective") or self.session.config.get("default_thinking_level") or "medium")
        levels = list(self.session.config.get("thinking_levels") or ["off", "low", "medium", "high"])
        return {
            "provider": self.session.provider,
            "model": self.session.model,
            "name": self.session.model,
            "provider_name": self.session.provider,
            "base_url": "http://localhost:8741/v1" if is_local else "https://openrouter.ai/api/v1",
            "is_local": is_local,
            "thinking_effective": thinking,
            "thinking_levels": levels,
            "thinking_reason": "fixture",
        }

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
            {"id": "deepseek/deepseek-v4.1-flash-1017", "provider": "openrouter", "provider_name": "OpenRouter", "cost": {"input": 0.14, "output": 0.28}, "contextWindow": 131072},
            {"id": "anthropic/claude-sonnet-5.5", "provider": "openrouter", "provider_name": "OpenRouter", "cost": {"input": 3.0, "output": 15.0}, "contextWindow": 200000},
            {"id": "claude-sonnet-5-5", "provider": "anthropic", "provider_name": "Anthropic", "name": "Claude Sonnet 5.5", "cost": {"input": 2.0, "output": 10.0}, "contextWindow": 1000000},
        ]

    def list_sessions(self):
        return []

    def visible_messages(self):
        return []

    def log_events(self, limit=150):
        return [{"local_time": "14:00:00", "type": "boot", "text": "FakeEngine ready"}]

    def transcript_markdown(self):
        return "# Transcript\n\nHello"


def test_live_edit_diff_renders_without_crashing():
    """A real ``edit`` tool event paints a DiffCard and a Review modal from string lines.

    Regression: the bridge emits diff lines as strings ("+ new"), while DiffCard used to
    unpack ``(lineno, sign, code)`` tuples that only the demo fixture produced, so every
    live edit raised ValueError in ``DiffCard.on_mount`` and Textual exited the app.
    """
    eng = FakeEngine()
    args = {
        "path": "src/terrain.js",
        "edits": [{"oldText": "keep()\n/* old */\nend()", "newText": "keep()\nvar cv = 1;\nend()"}],
    }

    async def _run():
        app = NeoV7App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            eng.submit("Fix the terrain")
            eng.emit({"type": "tool_execution_start", "toolCallId": "e1", "toolName": "edit", "args": args, "hop": 0})
            eng.emit({"type": "tool_execution_end", "toolCallId": "e1", "toolName": "edit", "args": args, "result": "ok", "hop": 0})
            await pilot.pause(0.2)

            cards = list(app.query(DiffCard))
            assert len(cards) == 1
            painted = str(cards[0].query_one(".neo-diff-lines").render())
            assert "- /* old */" in painted
            assert "+ var cv = 1;" in painted
            assert "  keep()" in painted

            app.open_review_modal("src/terrain.js")
            await pilot.pause(0.1)
            review = str(app.screen.query_one("#rev-diff-text").render())
            assert "+ var cv = 1;" in review
            assert app._exception is None

    asyncio.run(_run())


def test_demo_fixture_diff_lines_are_strings():
    """Every scripted ``diff_line`` uses the live engine's string shape.

    The tuple shape once lived only in the demo fixture, so fixture-driven tests passed
    while every live edit crashed. Fixtures must never drift from the bridge again.
    """
    from hotfix_coder.neo_v7.script import SCENARIOS

    seen = 0
    for name, events in SCENARIOS.items():
        for ev in events:
            if ev["type"] == "diff_line":
                assert isinstance(ev["line"], str), (name, ev)
                seen += 1
    assert seen > 0


def test_bridge_emits_diff_lines_in_edit_diff_lines_shape():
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
    assert lines == expected
    assert all(isinstance(line, str) for line in lines)
    assert "+ B" in lines and "- b" in lines
    assert "  c" in lines
    assert "..." in lines
    assert stub.logs == []


def test_ui_error_is_contained():
    """An exception inside a widget is logged and toasted, and the app keeps running.

    Textual's stock ``App._handle_exception`` exits on any widget error. NeoV7App
    overrides it once the screen is up; this pins that override so a Textual upgrade
    that renames the hook fails here instead of silently bringing the crash back.
    """
    from textual.containers import Vertical
    from textual.widgets import Static

    class Exploding(Static):
        def on_mount(self):
            raise ValueError("too many values to unpack (expected 3)")

    async def _run():
        app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            app.contain_ui_errors = True
            holder = Vertical(id="holder")
            await app.query_one("#neo-stage").mount(holder)
            await holder.mount(Exploding("boom"))
            # ``pilot.pause`` waits for every widget to drain its queue, and the widget
            # that raised never will, so plain sleeps drive the clock here.
            await asyncio.sleep(0.1)

            assert app.is_running
            assert app._exception is None
            errors = [entry for entry in app._logs if entry["kind"] == "ui_error"]
            assert len(errors) == 1
            assert "too many values to unpack" in errors[0]["message"]
            assert app.query_one(Exploding).display is False

            # Removing the turn that holds the broken widget (as Undo does) still works.
            await asyncio.wait_for(holder.remove(), timeout=2)
            await asyncio.sleep(0.05)
            assert not list(app.query("#holder"))

            # The composer still works after the contained error.
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.insert("still alive")
            await pilot.press("enter")
            await asyncio.sleep(0.1)
            assert app._engine.submitted[-1] == "still alive"

    asyncio.run(_run())


def test_ui_error_boundary_still_exits_headless_and_on_crash_loops():
    """Headless runs and error bursts keep Textual's normal exit so breakage stays loud."""

    def _boom(message):
        try:
            raise ValueError(message)
        except ValueError as error:
            return error

    def _exit_error(coro):
        """Run ``coro`` and return the error ``run_test`` re-raises on exit, if any."""
        try:
            asyncio.run(coro)
        except ValueError as error:
            return str(error)
        return None

    async def _headless_default():
        app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            assert app.contain_ui_errors is None
            app._handle_exception(_boom("headless"))

    async def _burst():
        app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            app.contain_ui_errors = True
            for index in range(app.UI_ERROR_BURST):
                app._handle_exception(_boom("contained %d" % index))
            assert app._exception is None
            app._handle_exception(_boom("one too many"))

    # Textual's stock path records the error and ``run_test`` re-raises it on exit.
    assert _exit_error(_headless_default()) == "headless"
    assert _exit_error(_burst()) == "one too many"


def test_engine_bridge_streaming_tools_delegation_question_and_retract():
    """EngineBridge drives tools, nested lanes, diffs, Copy Snip, question answer, and Retract."""
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, skip_onboarding=True)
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
            # The question card waits until the reply text ahead of it is fully written.
            await pilot.pause(0.35)

            assert len(list(app.query(ToolRow))) == 1
            assert len(list(app.query(LaneCard))) == 1
            code_cards = list(app.query(CodeBlockCard))
            assert len(code_cards) == 1
            assert str(code_cards[0].query_one(".neo-code-copy").label) == "Copy Snip"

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
            notices = [str(n.render()) for n in app.query(NoticeLine)]
            assert any("Slash handled: /status" in text for text in notices)

    asyncio.run(_run())


def test_next_step_chips_render_send_and_clear():
    """``hotfix_next_steps`` becomes chips after the turn; a click sends it; the next turn clears it."""
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            # Attaching declares that this interface draws chips, which is what lets the
            # Strategist offer them at all.
            assert eng.capabilities == {"next_steps"}
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.insert("Fix retry backoff")
            await pilot.press("enter")
            await pilot.pause(0.05)

            steps = ["Run the full test suite", "Tighten the retry backoff"]
            eng.emit({"type": "tool_execution_start", "toolCallId": "n1", "toolName": "suggest_next_steps", "args": {"steps": steps}, "hop": 0})
            eng.emit({"type": "hotfix_next_steps", "steps": steps})
            eng.emit({"type": "tool_execution_end", "toolCallId": "n1", "toolName": "suggest_next_steps", "args": {"steps": steps}, "result": "ok", "hop": 0})
            # Steps wait for the turn to finish; nothing is drawn mid-turn.
            await pilot.pause(0.05)
            assert not list(app.query(NextStepChips))

            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 2, "cost_usd": 0.001, "reply": "Patched."})
            # The real engine is idle once its turn result is out; the fake needs telling.
            eng._running = False
            await pilot.pause(0.1)
            chips = list(app.query(NextStepChips))
            assert len(chips) == 1
            labels = [str(b.label) for b in chips[0].query(".neo-next-step")]
            assert len(labels) == 2
            assert labels[0].endswith("Run the full test suite")
            # The tool call itself is hidden; the chips are its only rendering.
            assert not list(app.query(ToolRow))
            # Once drawn, the engine gets the receipt that lands in the event log.
            # It is sent after the next refresh, so wait for it rather than
            # betting a fixed pause covers that refresh on a busy machine.
            for _ in range(200):
                if eng.shown_steps:
                    break
                await pilot.pause(0.05)
            assert eng.shown_steps == [steps]

            chips[0].query(".neo-next-step").first().press()
            await pilot.pause(0.1)
            assert eng.submitted[-1] == "Run the full test suite"
            assert not list(app.query(NextStepChips))

            # A turn that ends suspended on a question card gets no chips.
            eng.emit({"type": "hotfix_next_steps", "steps": steps})
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "reply": "Which file?", "suspended": True})
            eng._running = False
            await pilot.pause(0.1)
            assert not list(app.query(NextStepChips))

            # Undo removes chips along with the turns it rewinds.
            comp.clear()
            comp.insert("Next")
            await pilot.press("enter")
            await pilot.pause(0.05)
            eng.emit({"type": "hotfix_next_steps", "steps": steps})
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "reply": "Done."})
            eng._running = False
            # Chips mount after the turn closes. A fixed 0.1 s pause missed them
            # on a busy machine, so wait until they appear.
            chips_after = []
            for _ in range(40):
                chips_after = list(app.query(NextStepChips))
                if chips_after:
                    break
                await pilot.pause(0.05)
            assert len(chips_after) == 1
            app.undo_from(3)
            await pilot.pause(0.2)
            assert not list(app.query(NextStepChips))

    asyncio.run(_run())


def test_undo_clears_message_and_everything_after_it():
    """Undo on message 2 of 3 rewinds the engine to turn 2 and leaves only turn 1, composer empty."""

    async def _run():
        eng = FakeEngine()
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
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
        app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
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


# ---------------------------------------------------------------- first-run onboarding
#
# Every first-run path a person can take, driven the way they drive it: by mouse click
# and by keyboard. OpenRouter is stubbed (``_stub_verify``) and every test runs in its own
# HOTFIX_HOME, so no test touches the network or the real ~/.hotfix.

GOOD_KEY = "sk-or-v1-" + "a" * 64
RECOMMENDED = "deepseek/deepseek-v4.1-flash-1017"
REJECTED = {
    "ok": False,
    "auth_required": True,
    "network_error": False,
    "message": "OpenRouter rejected that key (HTTP 401: User not found.). Check https://openrouter.ai/keys.",
}
UNREACHABLE = {
    "ok": False,
    "auth_required": False,
    "network_error": True,
    "message": "Could not reach OpenRouter (timed out). Check your internet connection.",
}


def _isolate_home(monkeypatch, tmp_path):
    """Point Hotfix at a throwaway home with no OpenRouter key; return the secrets file path."""
    monkeypatch.setenv("HOTFIX_HOME", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return tmp_path / "secrets.json"


class _VerifyCalls(list):
    """The api keys each stubbed check received, plus ``providers``: the provider ids, in order."""

    def __init__(self):
        super().__init__()
        self.providers = []


def _stub_verify(monkeypatch, answer=None, delay=0.0):
    """Replace the OpenRouter handshake with ``answer`` (default: verified); return the call log."""
    import time

    import hotfix_harness.onboarding as harness_onboarding

    calls = _VerifyCalls()
    reply = dict(answer or {"ok": True, "message": "OpenRouter key verified."})

    def fake_verify(provider_id, base_url="", api_key="", timeout=3.0):
        calls.append(api_key)
        calls.providers.append(provider_id)
        if delay:
            time.sleep(delay)
        return dict(reply)

    monkeypatch.setattr(harness_onboarding, "verify_provider_connection", fake_verify)

    def fake_probe(provider_id, model_id, api_key="", base_url="", timeout=20.0, home_dir=None, config=None):
        # Onboarding tests stub the URL check. The wake check must not leave the machine.
        return {"ok": True, "message": "%s answered." % model_id}

    monkeypatch.setattr(harness_onboarding, "probe_model", fake_probe)
    return calls


def _first_run_app():
    """A brand new install: no saved language and no ready model, so setup opens on the splash."""
    eng = FakeEngine()
    eng.session.config["language"] = None
    eng.session.model = ""
    app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=False, save_settings=lambda data: None)
    app._needs_onboarding = lambda: True
    return app, eng


async def _wait_for(pilot, predicate, timeout=3.0):
    """Pause in small steps until ``predicate()`` is true (the key check runs on a thread)."""
    waited = 0.0
    while not predicate() and waited < timeout:
        await pilot.pause(0.05)
        waited += 0.05
    assert predicate(), "timed out waiting for the onboarding screen"


async def _click_to_connect_step(pilot):
    """From the splash, click Get Started, Continue, Connect Cloud API, and Continue (OpenRouter)."""
    await pilot.click("#onb-get-started")
    await pilot.pause(0.05)
    await pilot.click("#onb-lang-continue")
    await pilot.pause(0.05)
    await pilot.click("#onb-choose-api")
    await pilot.pause(0.05)
    await pilot.click("#onb-provider-continue")
    await pilot.pause(0.05)


async def _use_model(pilot, screen, timeout=3.0):
    """Wait for the model step and click Use This Model, or continue if picking was skipped.

    Seven or fewer chat models are registered at once, so the screen may already
    be on theme or switch by the time this helper runs.
    """
    await _wait_for(pilot, lambda: screen._step in ("models", "theme", "switch"), timeout=timeout)
    await pilot.pause(0.05)
    if screen._step == "models":
        await pilot.click("#onb-use-model")
        await pilot.pause(0.05)


def _status_text(app):
    """Plain text of the Connect step's status line."""
    return str(app.screen.query_one("#onb-status").render())


def test_openrouter_key_problem_catches_copy_mistakes_before_any_network_call():
    """Empty, shortened, wrong-prefix, and short keys each get their own plain explanation."""
    from hotfix_coder.neo_v7.onboarding import openrouter_key_problem

    assert openrouter_key_problem(GOOD_KEY) == ""
    assert openrouter_key_problem("", has_saved_key=True) == ""
    assert "Paste your OpenRouter API key first" in openrouter_key_problem("")
    assert "shortened key" in openrouter_key_problem("sk-or-v1-abc...wxyz")
    assert "start with sk-or-v1-" in openrouter_key_problem("sk-proj-" + "a" * 60)
    assert "too short" in openrouter_key_problem("sk-or-v1-abc123")


def test_first_run_by_mouse_splash_to_first_chat(monkeypatch, tmp_path):
    """Splash -> Get Started -> language -> Cloud API -> paste + Connect -> Start chatting, all by click."""
    secrets_path = _isolate_home(monkeypatch, tmp_path)
    calls = _stub_verify(monkeypatch)
    app, eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            screen = app.screen
            assert isinstance(screen, OnboardingScreen)
            assert screen._step == "welcome"
            assert "Get Started" in str(screen.query_one("#onb-get-started").label)
            assert str(screen.query_one("#onb-wordmark").render()).strip()
            assert not screen.query_one("#onb-top").display

            await _click_to_connect_step(pilot)
            assert screen._step == "config"
            assert str(screen.query_one("#onb-connect").label) == "Connect"

            screen.query_one("#onb-api-key").value = GOOD_KEY
            await pilot.click("#onb-connect")
            await _wait_for(pilot, lambda: screen._step == "models")
            assert not secrets_path.exists()
            await _use_model(pilot, screen)
            await _wait_for(pilot, lambda: screen._step == "theme")
            assert calls == [GOOD_KEY]
            assert calls.providers == ["openrouter"]
            assert "You're connected" in str(screen.query_one("#onb-title").render())
            assert "Connected. DeepSeek V4.1 is ready." in str(screen.query_one("#onb-connected").render())
            assert eng.session.provider == "openrouter"
            assert eng.session.model == RECOMMENDED
            assert GOOD_KEY in secrets_path.read_text()

            tlist = screen.query_one("#onb-theme-list")
            assert tlist.option_count == len(PALETTES) == 7
            await pilot.press("down")
            await pilot.pause(0.05)
            assert app.theme == "neov7-slate-neon"

            await pilot.click("#onb-done")
            await pilot.pause(0.1)
            assert not isinstance(app.screen, OnboardingScreen)
            assert app.focused is app.query_one("#neo-composer", NeoComposer)

    asyncio.run(_run())


def test_first_run_by_keyboard_paste_and_enter(monkeypatch, tmp_path):
    """The same path with only Enter and a real paste event (trailing newline and all)."""
    from textual import events

    _isolate_home(monkeypatch, tmp_path)
    calls = _stub_verify(monkeypatch)
    app, eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            screen = app.screen
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert screen._step == "language"
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert screen._step == "route"
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert screen._step == "provider"
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert screen._step == "config"

            key_input = screen.query_one("#onb-api-key")
            assert app.focused is key_input
            key_input.post_message(events.Paste(GOOD_KEY + "\n"))
            await pilot.pause(0.05)
            await pilot.press("enter")
            await _wait_for(pilot, lambda: screen._step == "models")
            await pilot.pause(0.05)
            assert app.focused is screen.query_one("#onb-model-filter")
            await pilot.press("enter")
            await _wait_for(pilot, lambda: screen._step == "theme")
            assert calls == [GOOD_KEY]

            await pilot.press("enter")
            await pilot.pause(0.1)
            assert not isinstance(app.screen, OnboardingScreen)
            assert eng.session.model == RECOMMENDED
            assert app.focused is app.query_one("#neo-composer", NeoComposer)

    asyncio.run(_run())


def test_wrong_key_shows_the_whole_error_and_how_to_fix_it(monkeypatch, tmp_path):
    """A rejected key keeps the person on Connect with a readable, actionable, uncut message."""
    secrets_path = _isolate_home(monkeypatch, tmp_path)
    _stub_verify(monkeypatch, REJECTED)
    app, _eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            screen = app.screen
            await _click_to_connect_step(pilot)
            screen.query_one("#onb-api-key").value = "sk-or-v1-" + "b" * 64
            await pilot.click("#onb-connect")
            await _wait_for(pilot, lambda: not screen._connecting)
            await pilot.pause(0.05)

            status = _status_text(app)
            assert "OpenRouter did not accept this key" in status
            assert "openrouter.ai/keys and paste the whole thing." in status
            assert "HTTP 401: User not found." in status
            assert screen.query_one("#onb-status").region.height >= 3
            assert screen._step == "config"
            key_input = screen.query_one("#onb-api-key")
            assert not key_input.disabled
            assert app.focused is key_input
            assert not secrets_path.exists()

    asyncio.run(_run())


def test_obvious_copy_mistakes_are_answered_instantly_without_calling_openrouter(monkeypatch, tmp_path):
    """Blank, shortened (``...``), and wrong-prefix keys never reach the network."""
    _isolate_home(monkeypatch, tmp_path)
    calls = _stub_verify(monkeypatch)
    app, _eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            screen = app.screen
            await _click_to_connect_step(pilot)
            cases = [
                ("", "Paste your OpenRouter API key first"),
                ("sk-or-v1-abc...wxyz", "shortened key"),
                ("sk-proj-" + "c" * 60, "start with sk-or-v1-"),
            ]
            for value, expected in cases:
                screen.query_one("#onb-api-key").value = value
                await pilot.click("#onb-connect")
                # Past Textual's 0.2 s repeat-click guard so the next case's click counts.
                await pilot.pause(0.25)
                assert expected in _status_text(app)
                assert screen._step == "config"
            assert calls == []

    asyncio.run(_run())


def test_slow_check_shows_checking_and_ignores_repeat_clicks(monkeypatch, tmp_path):
    """While OpenRouter answers, the box says Checking..., stays responsive, and checks once."""
    _isolate_home(monkeypatch, tmp_path)
    calls = _stub_verify(monkeypatch, delay=0.6)
    app, _eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            screen = app.screen
            await _click_to_connect_step(pilot)
            screen.query_one("#onb-api-key").value = GOOD_KEY
            await pilot.click("#onb-connect")
            await pilot.pause(0.1)

            connect = screen.query_one("#onb-connect")
            assert str(connect.label) == "Checking..."
            assert connect.disabled
            assert screen.query_one("#onb-api-key").disabled
            assert "Checking your key with OpenRouter" in _status_text(app)
            screen._start_connect()
            await pilot.press("enter")

            await _wait_for(pilot, lambda: screen._step == "models")
            assert calls == [GOOD_KEY]

    asyncio.run(_run())


def test_back_during_a_check_drops_the_late_answer_and_connect_still_works(monkeypatch, tmp_path):
    """Back while Checking... never yanks the person forward later, and Connect works on return."""
    _isolate_home(monkeypatch, tmp_path)
    calls = _stub_verify(monkeypatch, delay=0.5)
    app, _eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            screen = app.screen
            await _click_to_connect_step(pilot)
            screen.query_one("#onb-api-key").value = GOOD_KEY
            await pilot.click("#onb-connect")
            await pilot.pause(0.1)
            back = [b for b in screen.query(".onb-foot-btn") if b.name == "onb-back"][0]
            await pilot.click(back)
            await pilot.pause(0.8)
            assert screen._step == "provider"

            await pilot.click("#onb-provider-continue")
            await pilot.pause(0.05)
            screen.query_one("#onb-api-key").value = GOOD_KEY
            await pilot.click("#onb-connect")
            await _wait_for(pilot, lambda: screen._step == "models")
            assert calls == [GOOD_KEY, GOOD_KEY]

    asyncio.run(_run())


def test_unreachable_openrouter_offers_one_retry_then_saves_the_key(monkeypatch, tmp_path):
    """No internet: first Connect explains and keeps the key; the second saves it to check later."""
    secrets_path = _isolate_home(monkeypatch, tmp_path)
    _stub_verify(monkeypatch, UNREACHABLE)
    app, _eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            screen = app.screen
            await _click_to_connect_step(pilot)
            screen.query_one("#onb-api-key").value = GOOD_KEY
            await pilot.click("#onb-connect")
            await _wait_for(pilot, lambda: "Could not reach OpenRouter" in _status_text(app))
            assert screen._step == "config"
            assert not secrets_path.exists()

            # Textual drops a second click on the same button within 0.2 s; a person reads first.
            await pilot.pause(0.25)
            await pilot.click("#onb-connect")
            await _use_model(pilot, screen)
            await _wait_for(pilot, lambda: screen._step == "theme")
            assert GOOD_KEY in secrets_path.read_text()

    asyncio.run(_run())


def test_model_step_lists_live_models_filters_and_takes_a_typed_id(monkeypatch, tmp_path):
    """After the key checks out, the live list is offered; the filter narrows it and any typed id works."""
    _isolate_home(monkeypatch, tmp_path)
    _stub_verify(
        monkeypatch,
        {
            "ok": True,
            "message": "OpenRouter key verified.",
            "models": [
                RECOMMENDED,
                "anthropic/claude-sonnet-5.5",
                "x-ai/grok-5",
                "filler/one",
                "filler/two",
                "filler/three",
                "filler/four",
                "filler/five",
            ],
        },
    )
    app, eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            screen = app.screen
            await _click_to_connect_step(pilot)
            screen.query_one("#onb-api-key").value = GOOD_KEY
            await pilot.click("#onb-connect")
            await _wait_for(pilot, lambda: screen._step == "models")
            await pilot.pause(0.05)
            mlist = screen.query_one("#onb-model-list")
            ids = [str(mlist.get_option_at_index(i).id) for i in range(mlist.option_count)]
            assert ids[:3] == ["m:" + RECOMMENDED, "m:anthropic/claude-sonnet-5.5", "m:x-ai/grok-5"]
            assert len(ids) == 8
            assert mlist.highlighted == 0

            screen.query_one("#onb-model-filter").value = "grok"
            await pilot.pause(0.05)
            assert mlist.option_count == 2
            assert str(mlist.get_option_at_index(0).id) == "__typed__"
            assert str(mlist.get_option_at_index(1).id) == "m:x-ai/grok-5"

            screen.query_one("#onb-model-filter").value = "moonshotai/kimi-k3"
            await pilot.pause(0.05)
            assert "Use: moonshotai/kimi-k3" in str(mlist.get_option_at_index(0).prompt)
            screen.query_one("#onb-model-filter").focus()
            await pilot.press("enter")
            await _wait_for(pilot, lambda: screen._step == "theme")
            assert eng.session.provider == "openrouter"
            assert eng.session.model == "moonshotai/kimi-k3"

    asyncio.run(_run())


def test_local_server_route_by_clicking_the_card(monkeypatch, tmp_path):
    """Clicking the Local Server card opens the local form; Check & Continue lists the served models.

    The local path never asks OpenRouter (or any cloud provider) anything: the only check
    is against the local server's own address.
    """
    import hotfix_harness.config as harness_config
    import hotfix_harness.onboarding as harness_onboarding

    _isolate_home(monkeypatch, tmp_path)
    calls = _stub_verify(monkeypatch, {"ok": True, "message": "Connected to http://localhost:8741/v1.", "models": ["qwen4"]})
    monkeypatch.setattr(harness_onboarding, "list_local_provider_options", lambda **kwargs: [_LOCAL_MLX_OPTION])
    monkeypatch.setattr(harness_config, "assert_policy_safe_provider", lambda *args, **kwargs: None)
    app, eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            screen = app.screen
            await pilot.click("#onb-get-started")
            await pilot.pause(0.05)
            await pilot.click("#onb-lang-continue")
            await pilot.pause(0.05)
            # The card's kicker text, not its button: the whole card is a click target.
            await pilot.click("#onb-local-card", offset=(4, 1))
            await pilot.pause(0.05)
            assert screen._step == "config"
            assert screen._route == "local"
            assert "Connect Local Server" in str(screen.query_one("#onb-title").render())
            first_row = str(screen.query_one("#onb-local-list").get_option_at_index(0).prompt)
            assert "MLX" in first_row and "ready" in first_row
            assert screen.query_one("#onb-local-anyway").has_class("hidden")

            await pilot.click("#onb-save-local")
            await _use_model(pilot, screen)
            await _wait_for(pilot, lambda: screen._step == "theme")
            # The connect screen names the model from the catalog ("Qwen 4"), not the raw id.
            assert "Connected. Qwen 4 is ready." in str(screen.query_one("#onb-connected").render())
            assert eng.session.provider == "mlx"
            assert calls.providers == ["mlx"]

    asyncio.run(_run())


_LOCAL_MLX_OPTION = {
    "provider": "mlx",
    "name": "MLX",
    "base_url": "http://localhost:8741/v1",
    "default_model": "qwen4",
    "catalog_models": [],
    "detected_models": ["qwen4"],
    "secret_slot": "",
    "key_configured": False,
    "key_source": "",
    "reachable": True,
    "auth_required": False,
    "ready": True,
    "detail": "Connected to http://localhost:8741/v1.",
}


def test_unreachable_local_server_offers_connect_anyway_only_then(monkeypatch, tmp_path):
    """No server answering: the warning plus "Connect anyway", which goes on to the model step."""
    import hotfix_harness.config as harness_config
    import hotfix_harness.onboarding as harness_onboarding

    _isolate_home(monkeypatch, tmp_path)
    _stub_verify(monkeypatch, {"ok": False, "message": "No response from http://localhost:8741/v1.", "network_error": True})
    monkeypatch.setattr(harness_onboarding, "list_local_provider_options", lambda **kwargs: [_LOCAL_MLX_OPTION])
    monkeypatch.setattr(harness_config, "assert_policy_safe_provider", lambda *args, **kwargs: None)
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app.open_add_connection()
            await pilot.pause(0.1)
            screen = app.screen
            assert screen._step == "route"
            await pilot.click("#onb-choose-local")
            await pilot.pause(0.05)
            anyway = screen.query_one("#onb-local-anyway")
            assert anyway.has_class("hidden")
            await pilot.click("#onb-save-local")
            await _wait_for(pilot, lambda: not anyway.has_class("hidden"))
            assert "No response" in _status_text(app)
            assert screen._step == "config"
            await pilot.click("#onb-local-anyway")
            await _wait_for(pilot, lambda: screen._step == "models")
            mlist = screen.query_one("#onb-model-list")
            assert str(mlist.get_option_at_index(0).id) == "m:qwen4"

    asyncio.run(_run())


def test_skip_for_now_and_escape_leave_setup(monkeypatch, tmp_path):
    """Skip for now (a click) and Esc (a key) both close setup without connecting."""
    _isolate_home(monkeypatch, tmp_path)
    calls = _stub_verify(monkeypatch)

    async def _run():
        app, _eng = _first_run_app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            await pilot.click("#onb-get-started")
            await pilot.pause(0.05)
            await pilot.click("#onb-lang-continue")
            await pilot.pause(0.05)
            skip = [b for b in app.screen.query(".onb-foot-btn") if b.name == "onb-skip"][0]
            await pilot.click(skip)
            await pilot.pause(0.05)
            assert not isinstance(app.screen, OnboardingScreen)

        app2, _eng2 = _first_run_app()
        async with app2.run_test(size=(120, 40)) as pilot2:
            await pilot2.pause(0.1)
            assert isinstance(app2.screen, OnboardingScreen)
            await pilot2.press("escape")
            await pilot2.pause(0.05)
            assert not isinstance(app2.screen, OnboardingScreen)
        assert calls == []

    asyncio.run(_run())


def test_stray_click_outside_the_box_keeps_setup_open(monkeypatch, tmp_path):
    """A click on the dimmed backdrop never throws away setup (other modals still close on it)."""
    _isolate_home(monkeypatch, tmp_path)
    _stub_verify(monkeypatch)
    app, _eng = _first_run_app()

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            await pilot.click(offset=(1, 1))
            await pilot.pause(0.05)
            assert isinstance(app.screen, OnboardingScreen)
            await _click_to_connect_step(pilot)
            await pilot.click(offset=(118, 38))
            await pilot.pause(0.05)
            assert isinstance(app.screen, OnboardingScreen)
            assert app.screen._step == "config"

    asyncio.run(_run())


async def _add_anthropic_model(pilot, app, model_id):
    """Drive the add flow: route, Anthropic, paste key, Connect, then pick ``model_id``."""
    app.open_add_connection()
    await pilot.pause(0.1)
    screen = app.screen
    assert isinstance(screen, OnboardingScreen)
    assert screen._step == "route"
    await pilot.click("#onb-choose-api")
    await pilot.pause(0.05)
    assert screen._step == "provider"
    plist = screen.query_one("#onb-provider-list")
    ids = [str(plist.get_option_at_index(i).id) for i in range(plist.option_count)]
    assert ids == ["openrouter", "anthropic", "google", "openai", "cerebras", "groq", "deepseek", "custom_api"]
    plist.highlighted = ids.index("anthropic")
    await pilot.pause(0.05)
    await pilot.click("#onb-provider-continue")
    await pilot.pause(0.05)
    assert screen._step == "config"
    assert "Connect Anthropic Claude" in str(screen.query_one("#onb-title").render())
    screen.query_one("#onb-api-key").value = "sk-ant-test-key"
    await pilot.click("#onb-connect")
    await _wait_for(pilot, lambda: screen._step in ("models", "switch", "theme"))
    await pilot.pause(0.05)
    if screen._step == "models":
        mlist = screen.query_one("#onb-model-list")
        option_ids = [str(mlist.get_option_at_index(i).id) for i in range(mlist.option_count)]
        mlist.highlighted = option_ids.index("m:" + model_id)
        await pilot.click("#onb-use-model")
        await pilot.pause(0.05)
    return screen


def test_add_model_from_workspace_keep_current_saves_and_reopens_picker(monkeypatch, tmp_path):
    """Add flow from the workspace: a new Anthropic model is saved, Keep leaves the session alone."""
    import json

    from hotfix_coder.neo_v7.kit import ModelPickerModal

    secrets_path = _isolate_home(monkeypatch, tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    calls = _stub_verify(
        monkeypatch,
        {
            "ok": True,
            "message": "Anthropic key verified.",
            "models": [
                "claude-sonnet-5-5",
                "claude-next-6",
                "claude-fill-1",
                "claude-fill-2",
                "claude-fill-3",
                "claude-fill-4",
                "claude-fill-5",
                "claude-fill-6",
            ],
        },
    )
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            screen = await _add_anthropic_model(pilot, app, "claude-next-6")
            assert screen._step == "switch"
            assert "Switch to claude-next-6 now" in str(screen.query_one("#onb-switch-now").label)
            assert "Keep deepseek" in str(screen.query_one("#onb-keep").label)
            assert calls.providers == ["anthropic"]
            saved = json.loads((tmp_path / "models.json").read_text())
            assert [m["id"] for m in saved["providers"]["anthropic"]["models"]] == ["claude-next-6"]
            assert "sk-ant-test-key" in secrets_path.read_text()

            await pilot.click("#onb-keep")
            await _wait_for(pilot, lambda: isinstance(app.screen, ModelPickerModal))
            assert eng.set_model_calls == []
            assert eng.session.model == "deepseek/deepseek-v4.1-flash-1017"

    asyncio.run(_run())


def test_add_model_switch_now_moves_the_session_and_chip(monkeypatch, tmp_path):
    """Switch now: the session moves to the new model, the chip follows, the picker lands on its row."""
    import json

    from textual.widgets import DataTable

    from hotfix_coder.neo_v7.kit import ModelPickerModal

    _isolate_home(monkeypatch, tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    _stub_verify(monkeypatch, {"ok": True, "message": "Anthropic key verified.", "models": ["claude-sonnet-5-5"]})
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            screen = await _add_anthropic_model(pilot, app, "claude-sonnet-5-5")
            assert screen._step == "switch"
            # One live model is registered at detection, so models.json is written.
            saved = json.loads((tmp_path / "models.json").read_text())
            assert [m["id"] for m in saved["providers"]["anthropic"]["models"]] == ["claude-sonnet-5-5"]
            await pilot.click("#onb-switch-now")
            # The screen becomes the picker before its table mounts, so wait for both.
            await _wait_for(pilot, lambda: isinstance(app.screen, ModelPickerModal) and bool(app.screen.query(DataTable)))
            assert eng.set_model_calls == [("anthropic", "claude-sonnet-5-5")]
            assert "claude-sonnet-5-5" in str(app.query_one("#neo-model-btn").label)
            table = app.screen.query_one(DataTable)
            keys = [str(key.value) for key in table.rows]
            assert keys[table.cursor_row] == "anthropic::claude-sonnet-5-5"

    asyncio.run(_run())


def test_failed_check_in_the_add_flow_saves_nothing(monkeypatch, tmp_path):
    """A rejected key keeps the person on the key step and writes neither models.json nor secrets."""
    secrets_path = _isolate_home(monkeypatch, tmp_path)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    _stub_verify(monkeypatch, {"ok": False, "message": "DeepSeek rejected that key (HTTP 401).", "auth_required": True})
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app.open_add_connection()
            await pilot.pause(0.1)
            screen = app.screen
            await pilot.click("#onb-choose-api")
            await pilot.pause(0.05)
            screen._choose_provider("deepseek")
            await pilot.pause(0.05)
            screen.query_one("#onb-api-key").value = "sk-bad"
            await pilot.click("#onb-connect")
            await _wait_for(pilot, lambda: "rejected" in _status_text(app))
            assert screen._step == "config"
            assert not secrets_path.exists()
            assert not (tmp_path / "models.json").exists()

    asyncio.run(_run())


def test_live_first_run_with_a_real_openrouter_key(monkeypatch, tmp_path):
    """Opt-in live run: the real engine, the real OpenRouter check, and a real first reply.

    Skipped unless ``HOTFIX_LIVE_ONBOARDING=1`` and ``OPENROUTER_API_KEY`` are set. The key
    is pasted into the setup box like a person would, saved into a throwaway HOTFIX_HOME,
    and then the first message must come back from the model using that saved key. The
    key is never printed: checks on it are reduced to booleans before asserting.
    """
    import os

    import pytest

    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if os.environ.get("HOTFIX_LIVE_ONBOARDING") != "1" or not key:
        pytest.skip("live run: set HOTFIX_LIVE_ONBOARDING=1 and OPENROUTER_API_KEY")

    from textual import events

    from hotfix_harness.config import load_config
    from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
    from hotfix_harness.session_factory import build_session

    secrets_path = _isolate_home(monkeypatch, tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = load_config(cwd=str(workspace), overrides=dict(INTERACTIVE_CONFIG))
    engine = SessionEngine(build_session(cwd=str(workspace), config=config), sessions_dir=str(tmp_path / "sessions"))
    app = NeoV7App(engine=engine, settings={"motion": "off"}, skip_onboarding=False, save_settings=lambda data: None)

    def assistant_reply():
        for msg in engine.visible_messages() or []:
            if msg.get("role") == "assistant" and str(msg.get("content") or "").strip():
                return str(msg["content"])
        return ""

    async def _run():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.5)
            screen = app.screen
            assert isinstance(screen, OnboardingScreen)
            assert screen._step == "welcome"
            await _click_to_connect_step(pilot)
            screen.query_one("#onb-api-key").post_message(events.Paste(key + "\n"))
            await pilot.pause(0.1)
            await pilot.click("#onb-connect")
            await _use_model(pilot, screen, timeout=20.0)
            await _wait_for(pilot, lambda: screen._step == "theme", timeout=20.0)
            saved = key in secrets_path.read_text()
            assert saved

            # Let the new step lay out before clicking it, as a person sees it before clicking.
            await pilot.pause(0.3)
            await pilot.click("#onb-done")
            await pilot.pause(0.2)
            composer = app.query_one("#neo-composer", NeoComposer)
            assert app.focused is composer
            composer.insert("Reply with exactly these three words: hello from hotfix")
            await pilot.press("enter")
            await _wait_for(pilot, lambda: bool(assistant_reply()) and not engine.is_running(), timeout=180.0)
            assert "hello" in assistant_reply().lower()

    asyncio.run(_run())


def test_setup_box_is_centered_and_fits_at_common_terminal_sizes(monkeypatch, tmp_path):
    """The box is centered (both axes) and inside the window on the splash, Connect, and last step."""
    _isolate_home(monkeypatch, tmp_path)
    _stub_verify(monkeypatch)

    def assert_centered_and_visible(app, size, must_see):
        width, height = size
        shell = app.screen.query_one("#onb-shell").region
        left = shell.x
        right = width - (shell.x + shell.width)
        top = shell.y
        bottom = height - (shell.y + shell.height)
        assert abs(left - right) <= 1, (size, shell)
        assert abs(top - bottom) <= 1, (size, shell)
        assert left >= 0 and right >= 0 and top >= 0 and bottom >= 0, (size, shell)
        # The main button is fully on screen and inside the box, not scrolled or clipped away.
        button = app.screen.query_one(must_see).region
        assert button.height == 3, (size, must_see, button)
        assert shell.contains_region(button), (size, must_see, button, shell)

    async def _run():
        for size in [(80, 24), (120, 40), (220, 60)]:
            app, _eng = _first_run_app()
            async with app.run_test(size=size) as pilot:
                await pilot.pause(0.1)
                assert_centered_and_visible(app, size, "#onb-get-started")
                await pilot.click("#onb-get-started")
                await pilot.pause(0.1)
                assert_centered_and_visible(app, size, "#onb-lang-continue")
                await pilot.click("#onb-lang-continue")
                await pilot.pause(0.05)
                await pilot.click("#onb-choose-api")
                await pilot.pause(0.05)
                assert_centered_and_visible(app, size, "#onb-provider-continue")
                await pilot.click("#onb-provider-continue")
                await pilot.pause(0.05)
                assert_centered_and_visible(app, size, "#onb-connect")
                app.screen.query_one("#onb-api-key").value = GOOD_KEY
                await pilot.click("#onb-connect")
                await _wait_for(pilot, lambda: app.screen._step == "models")
                await pilot.pause(0.05)
                assert_centered_and_visible(app, size, "#onb-use-model")
                await pilot.click("#onb-use-model")
                await _wait_for(pilot, lambda: app.screen._step == "theme")
                await pilot.pause(0.05)
                assert_centered_and_visible(app, size, "#onb-done")

    asyncio.run(_run())


def test_settings_theme_label_and_gradient_lerp():
    """Settings uses THEME label, lerp_hex interpolates smoothly, and header clock formats date ~ time."""
    from datetime import datetime
    from hotfix_coder.neo_v7.app import _format_header_clock

    assert lerp_hex("#000000", "#ffffff", 0.5) == "#808080"
    assert _format_header_clock(datetime(2026, 9, 3, 14, 23, 43)) == "Thu Sept 03 ~ 14:23:43"

    async def _run():
        app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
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
    """Neo V7 must never import the legacy ``hotfix_coder.interface`` module."""
    import sys

    had = "hotfix_coder.interface" in sys.modules
    import hotfix_coder.neo_v7  # noqa: F401

    if not had:
        assert "hotfix_coder.interface" not in sys.modules


def test_seven_modes_picker_chip_cycle_and_legacy_alias():
    """Mode picker shows all seven modes, chip shows badge for Thinker, cycle wraps, and agent->Coder."""
    from hotfix_coder.neo_v7.kit import TablePickerModal
    from hotfix_coder.neo_v7.tokens import MODES

    async def _run():
        eng = FakeEngine()
        app = NeoV7App(engine=eng, skip_onboarding=True)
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

            # Thinker chip is the mode name only; READ ONLY is no longer appended.
            app._set_mode("thinker")
            await pilot.pause(0.05)
            chip = str(app.query_one("#neo-mode-btn").label)
            assert "Thinker" in chip
            assert "READ ONLY" not in chip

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
    from hotfix_coder.neo_v7.tokens import short_model_name

    assert short_model_name("deepseek/deepseek-v4.1-flash-1017") == "deepseek-v4.1-flash-1017"
    assert short_model_name("qwen4-35b-a3b") == "qwen4-35b-a3b"
    assert short_model_name("") == ""

    async def _run():
        eng = FakeEngine()
        app = NeoV7App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            lbl = str(app.query_one("#neo-model-btn").label)
            assert "/" not in lbl
            assert "deepseek-v4.1-flash-1017" in lbl

    asyncio.run(_run())


def test_credit_fit_and_composer_right_border_alignment():
    """Credit renders full, short, or hidden without breaking composer right border alignment."""
    from hotfix_coder.neo_v7.tokens import GLYPHS

    allowed = {
        "Made with " + GLYPHS["heart"] + " by James Rolfsen",
        "Made with " + GLYPHS["heart"] + " by James",
        "",
    }

    async def _run():
        for w in (200, 120, 100, 80, 60):
            app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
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
        app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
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
    from hotfix_coder.neo_v7.transcript import ThoughtBlock

    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, skip_onboarding=True)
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
    from hotfix_coder.neo_v7.streamer import RevealQueue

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
    from hotfix_coder.neo_v7.tokens import STREAM_CHARS_PER_TICK, STREAM_TICK_SECONDS

    assert (STREAM_CHARS_PER_TICK, STREAM_TICK_SECONDS) == (10, 0.05)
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
        app = NeoV7App(engine=eng, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            eng.emit({"type": "hotfix_user_message", "text": "Order check", "local_time": "12:00:00"})
            eng.emit({"type": "message_update", "hop": 0, "channel": "text", "delta": "A" * 100})
            await pilot.pause(0.04)
            eng.emit({"type": "tool_execution_start", "toolCallId": "t1", "toolName": "read_file", "args": {"path": "a.py"}, "hop": 0})
            await pilot.pause(0.05)
            # The tool start never dumps the prose: it waits until the text is written.
            assert app._prose_pending()
            assert not list(app.query(ToolRow))
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "cost_usd": 0.0, "event_id": "1234567890abcdef", "reply": ""})
            await pilot.pause(1.0)
            prose = list(app.query(ProseBlock))
            assert prose and prose[0].plain_text() == "A" * 100
            assert len(list(app.query(ToolRow))) == 1
            assert len(list(app.query(TurnFooter))) == 1

    asyncio.run(_run())


def test_no_quote_buttons_and_four_char_trace_copy():
    """No Quote buttons exist; TurnFooter shows 4-char trace + '...' and copies full id."""
    from textual.widgets import Button

    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, skip_onboarding=True)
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
    from hotfix_coder.neo_v7.onboarding import ResumeSessionModal

    async def _run():
        app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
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
        app = NeoV7App(engine=FakeEngine(), skip_onboarding=True)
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
    from hotfix_coder.neo_v7.transcript import PipeFrame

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
        app = NeoV7App(settings={"density": density, "motion": "off", "rail": "hidden"}, skip_onboarding=True)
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


def test_one_wheel_event_moves_the_transcript_exactly_one_row():
    """The wheel steps one row per event (``WHEEL_LINES``), not Textual's default two."""
    from hotfix_coder.neo_v7.kit import WHEEL_LINES

    wheel = SimpleNamespace(ctrl=False, shift=False, stop=lambda: None)

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause(0.05)
            stage = app.query_one("#neo-stage")
            app._on_ui_event({"type": "user_message", "text": "Long", "stamp": "12:00:00.00"})
            for idx in range(60):
                app._on_ui_event({"type": "prose_delta", "delta": "Line %d of a long reply.\n\n" % idx})
            app._flush_stream_queues()
            await _settle(pilot, lambda: stage.max_scroll_y > 20 and stage.scroll_y == stage.max_scroll_y)
            before = stage.scroll_y
            stage._on_mouse_scroll_up(wheel)
            await pilot.pause(0.1)
            after_up = stage.scroll_y
            stage._on_mouse_scroll_down(wheel)
            await pilot.pause(0.1)
            return app.scroll_sensitivity_y, before, after_up, stage.scroll_y

    sensitivity, before, after_up, after_down = asyncio.run(_run())
    assert WHEEL_LINES == 1.0
    assert sensitivity == WHEEL_LINES
    assert before - after_up == 1
    assert after_down == before


def test_follow_scroll_user_intent_and_tail_pad():
    """Streaming keeps the view at the end; wheel-up releases; reaching the tail pad re-arms;
    submitting always resumes following."""
    wheel = SimpleNamespace(ctrl=False, shift=False, stop=lambda: None)
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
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
            jump = app.query_one("#neo-jump-latest")
            assert jump.has_class("shown")
            assert jump.display
            # The pill floats over the transcript's bottom-left, above the composer,
            # and stays a chip instead of stretching across the column.
            box = app.query_one("#neo-composer-box").region
            stage_region = stage.region
            pill = jump.region
            assert pill.width < 40
            assert pill.x <= stage_region.x + 8
            assert pill.y >= stage_region.y
            assert pill.bottom <= box.y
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
    """Top-left brand is the fire emoji; user card and Send use brass, and Send never turns into Stop."""
    from textual.widgets import Button

    from hotfix_coder.neo_v7.tokens import accent_roles

    async def _run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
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
            # The card draws its own gradient border; at rest the top-left corner is brass.
            assert card.border_color_at(0, 0) == accents["brass"]
            assert card.border_title in (None, "")
            assert card.border_subtitle in (None, "")
            assert len(card.query(".neo-who-user")) == 1
            assert [str(b.label) for b in card.query(Button)] == ["Undo", "Copy Msg"]
            # A run is in progress, yet the button still says Send in brass (it steers now).
            assert str(send.label) == "Send"
            assert send.styles.color.hex.lower() == accents["brass"]
            assert send.styles.background.hex.lower() != accents["ember_deep"]

    asyncio.run(_run())


def test_welcome_wordmark_and_mode_chips_fit_every_width():
    """HOTFIX CODER renders whole (never clipped) and every mode chip is fully visible."""
    from hotfix_coder.neo_v7.onboarding import pack_rows
    from hotfix_coder.neo_v7.tokens import MODES
    from hotfix_coder.neo_v7.wordmark import HOTFIX_CODER_LINE_5, WORDMARK_VARIANTS

    assert pack_rows([5, 5, 5], 11) == [[0, 1], [2]]
    assert len(HOTFIX_CODER_LINE_5) == 5

    async def _check(width):
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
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


def test_model_picker_rows_current_row_typed_commit_and_noop(monkeypatch):
    """The two-pane picker opens on the current route, focuses the filter, and probes a typed id."""
    from textual.widgets import DataTable, OptionList

    from hotfix_coder.neo_v7.kit import ModelPickerModal

    monkeypatch.setattr(
        "hotfix_harness.onboarding.probe_model",
        lambda provider_id, model_id, **kwargs: {"ok": True, "message": "%s answered." % model_id},
    )

    async def _run():
        eng = FakeEngine()
        eng.session.model = "z-ai/glm-5.3"
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(160, 42)) as pilot:
            await pilot.pause(0.05)
            app.open_model_modal()
            await pilot.pause(0.2)
            picker = app.screen
            assert isinstance(picker, ModelPickerModal)
            providers = picker.query_one("#mdl-providers", OptionList)
            labels = [str(providers.get_option_at_index(i).prompt) for i in range(providers.option_count)]
            assert labels[0].startswith("OpenRouter")
            assert "Anthropic" in "".join(labels)
            assert labels[-1] == "Add provider"
            table = picker.query_one("#mdl-models", DataTable)
            assert [str(c.label) for c in table.columns.values()] == ["Model", "ID", "$ in", "$ out", "Context"]
            keys = [str(key.value) for key in table.rows]
            assert keys[0] == "openrouter::z-ai/glm-5.3"
            assert table.cursor_row == 0
            assert picker.focused is picker.query_one("#mdl-filter")

            await pilot.press("enter")
            await pilot.pause(0.1)
            assert not isinstance(app.screen, ModelPickerModal)
            assert eng.set_model_calls == []

            app.open_model_modal()
            await pilot.pause(0.2)
            filter_input = app.screen.query_one("#mdl-filter")
            filter_input.value = "x-ai/grok-5"
            await pilot.pause(0.05)
            table = app.screen.query_one("#mdl-models", DataTable)
            first = table.get_row_at(0)
            assert "Use: OpenRouter, x-ai/grok-5" in str(first[0])
            await pilot.press("enter")
            await _wait_for(pilot, lambda: eng.set_model_calls == [("openrouter", "x-ai/grok-5")])
            assert "grok-5" in str(app.query_one("#neo-model-btn").label)

    asyncio.run(_run())


def test_model_picker_keyboard_filter_counts_and_live_local_rows():
    """Left/Right switch panes, filtering shows match counts, and live local rows arrive after open."""
    from textual.widgets import DataTable, OptionList

    from hotfix_coder.neo_v7.kit import ModelPickerModal

    async def _run():
        eng = FakeEngine()
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(160, 42)) as pilot:
            await pilot.pause(0.05)
            app.open_model_modal()
            await pilot.pause(0.2)
            picker = app.screen
            assert isinstance(picker, ModelPickerModal)
            await pilot.press("right")
            await pilot.pause(0.05)
            assert picker.focused is picker.query_one("#mdl-models", DataTable)
            await pilot.press("left")
            await pilot.pause(0.05)
            assert picker.focused is picker.query_one("#mdl-providers", OptionList)

            picker.query_one("#mdl-filter").value = "sonnet"
            await pilot.pause(0.05)
            providers = picker.query_one("#mdl-providers", OptionList)
            labels = [str(providers.get_option_at_index(i).prompt) for i in range(providers.option_count)]
            assert any(label.startswith("Anthropic") and "1" in label for label in labels)
            assert any(label.startswith("OpenRouter") and "1" in label for label in labels)

            picker.add_rows([{
                "id": "ollama::qwen4",
                "provider": "ollama",
                "model": "qwen4",
                "name": "qwen4",
                "price_in": "",
                "price_out": "",
                "context": "",
                "shortName": "Ollama",
            }])
            await pilot.pause(0.05)
            labels = [str(providers.get_option_at_index(i).prompt) for i in range(providers.option_count)]
            assert any("Ollama" in label for label in labels)

    asyncio.run(_run())


def test_picker_route_names_local_ports_and_openrouter_pins():
    """The Route column says where a turn is served: local port, provider, or the OpenRouter pin."""
    from hotfix_coder.neo_v7.app import _picker_route_label

    assert _picker_route_label({"is_local": True, "base_url": "http://localhost:8741/v1"}) == "Local :8741"
    assert _picker_route_label({"provider": "anthropic", "provider_name": "Anthropic"}) == "Anthropic"
    pinned = {"provider": "openrouter", "provider_name": "OpenRouter", "pinned_providers": ["z-ai/fp8"]}
    assert _picker_route_label(pinned) == "OpenRouter (z-ai/fp8)"


def test_model_chip_says_local_for_local_routes():
    """A ``model_changed`` event carrying a local ``current`` relabels the chip ``local - <name>``."""

    async def _run():
        eng = FakeEngine()
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            eng.set_model("ai-server-01", "qwen4-35b-a3b")
            await pilot.pause(0.1)
            label = str(app.query_one("#neo-model-btn").label)
            assert "local - qwen4-35b-a3b" in label
            assert app._state["is_local"] is True

    asyncio.run(_run())


def test_settings_left_right_switch_tabs():
    """Left/Right in Settings move between the five tabs and wrap around."""
    from textual.widgets import TabbedContent

    async def _run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.05)
            app.open_settings_modal()
            await pilot.pause(0.1)
            tabs = app.screen.query_one(TabbedContent)
            assert tabs.active == "tab-appearance"
            await pilot.press("right")
            await pilot.pause(0.05)
            assert tabs.active == "tab-model"
            await pilot.press("right")
            await pilot.press("right")
            await pilot.pause(0.05)
            assert tabs.active == "tab-env"
            await pilot.press("right")
            await pilot.pause(0.05)
            assert tabs.active == "tab-customize"
            await pilot.press("right")
            await pilot.pause(0.05)
            assert tabs.active == "tab-appearance"
            await pilot.press("left")
            await pilot.pause(0.05)
            assert tabs.active == "tab-customize"

    asyncio.run(_run())


def test_mode_picker_is_navigable_table():
    """Ctrl+M opens a Mode / Promise / Current table; arrows move rows and Enter switches mode."""
    from textual.widgets import DataTable

    from hotfix_coder.neo_v7.kit import TablePickerModal
    from hotfix_coder.neo_v7.tokens import MODES

    async def _run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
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
    from hotfix_coder.neo_v7.kit import copy_native_clipboard, native_clipboard_command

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
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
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
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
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
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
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
            assert str(app.query_one("#neo-primary-btn").label) == "Send"
            assert app.query_one(StopLink).stopping
            await pilot.pause(0.02)
            screen_text = "\n".join(s.text for s in app.screen._compositor.render_strips())
            assert "Stopping..." in screen_text

            # Late content from the aborting turn never renders.
            app._on_ui_event({"type": "tool_start", "id": "late", "name": "grep", "args": {"pattern": "x"}, "hop": 0})
            assert not list(app.query(ToolRow))

            await pilot.pause(0.5)
            footers = list(app.query(TurnFooter))
            assert len(footers) == 1
            assert not list(app.query(StopLink))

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
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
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


def _prose_text(app):
    """Return all agent prose currently written on screen, in order."""
    return "".join(pb.plain_text() for pb in app.query(ProseBlock))


def test_fast_stream_then_turn_end_still_paces_and_footer_waits():
    """A burst faster than the reveal rate is never dumped by the turn end that follows it."""

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            ev = app._on_ui_event
            ev({"type": "user_message", "text": "Explain", "stamp": "12:00:00.00"})
            burst = "word " * 600
            ev({"type": "prose_delta", "delta": burst})
            ev({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True, "reply": burst})
            await pilot.pause(0.1)
            assert 0 < len(_prose_text(app)) < len(burst)
            assert not list(app.query(TurnFooter))
            assert await _settle(pilot, lambda: list(app.query(TurnFooter)), timeout=20.0)
            assert _prose_text(app) == burst
            assert len(list(app.query(TurnFooter))) == 1

    asyncio.run(_run())


def test_reply_only_turn_end_reveals_progressively():
    """A turn whose text arrives only in the final result is still pseudo-streamed."""

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "Hi", "stamp": "12:00:00.00"})
            reply = "Here is the answer. " * 20
            app._on_ui_event({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True, "reply": reply})
            await pilot.pause(0.1)
            assert 0 < len(_prose_text(app)) < len(reply)
            assert not list(app.query(TurnFooter))
            assert await _settle(pilot, lambda: list(app.query(TurnFooter)), timeout=10.0)
            assert _prose_text(app) == reply

    asyncio.run(_run())


def test_unstreamed_final_reply_after_earlier_prose_is_shown_once():
    """Earlier hops streamed prose; the final reply (not streamed) appears, paced, exactly once."""

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            ev = app._on_ui_event
            ev({"type": "user_message", "text": "Go", "stamp": "12:00:00.00"})
            ev({"type": "prose_delta", "delta": "Let me check."})
            ev({"type": "prose_end"})
            ev({"type": "tool_start", "id": "t1", "name": "read_file", "detail": "a.py"})
            ev({"type": "tool_end", "id": "t1", "summary": "ok"})
            final = "All done: a.py is clean."
            ev({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True, "reply": final})
            assert await _settle(pilot, lambda: list(app.query(TurnFooter)), timeout=5.0)
            assert _prose_text(app) == "Let me check." + final
            # A reply that did stream is never repeated.
            ev({"type": "user_message", "text": "Again", "stamp": "12:00:01.00"})
            ev({"type": "prose_delta", "delta": "Same text."})
            ev({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True, "reply": "Same text."})
            assert await _settle(pilot, lambda: len(list(app.query(TurnFooter))) == 2, timeout=5.0)
            assert _prose_text(app).count("Same text.") == 1

    asyncio.run(_run())


def test_stop_fast_forwards_held_text_without_waiting():
    """Stop closes at once even when prose and a turn end are still waiting to be revealed."""

    async def _run():
        eng = FakeEngine()
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            eng.submit("Long answer please")
            await pilot.pause(0.05)
            app._on_ui_event({"type": "prose_delta", "delta": "x" * 3000})
            app._on_ui_event({"type": "tool_start", "id": "t1", "name": "grep", "detail": "x"})
            assert app._ui_backlog
            app.stop_run()
            assert not app._ui_backlog
            assert not app._prose_pending()
            assert not list(app.query(ToolRow))
            eng._running = False
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "aborted": True, "reply": ""})
            await pilot.pause(0.2)
            assert len(list(app.query(TurnFooter))) == 1

    asyncio.run(_run())


def _stage_rows(app):
    """Return the stage's visible rows as plain text, without the scrollbar gutter."""
    stage = app.query_one("#neo-stage")
    region = stage.content_region
    strips = app.screen._compositor.render_strips()
    rows = []
    for y in range(region.y, region.y + region.height):
        line = "".join(seg.text for seg in strips[y])
        rows.append(line[region.x:region.x + region.width - 2])
    return rows


def test_tail_pad_scrolls_away_when_reading_history():
    """Scrolled up, the bottom stage rows show transcript; only at the end are 7 rows blank."""

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            for n in range(4):
                app._on_ui_event({"type": "user_message", "text": "Question %d" % n, "stamp": "12:00:00.00"})
                lines = "\n\n".join("Line %d.%d of the answer." % (n, i) for i in range(25))
                app._on_ui_event({"type": "prose_delta", "delta": lines})
                app._on_ui_event({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True})
                app._flush_stream_queues()
            stage = app.query_one("#neo-stage")
            await _settle(pilot, lambda: stage.max_scroll_y > 40)
            stage.scroll_end(animate=False)
            await pilot.pause(0.3)
            assert all(not row.strip() for row in _stage_rows(app)[-7:])

            stage.scroll_to(y=stage.max_scroll_y // 2, animate=False)
            await pilot.pause(0.3)
            bottom = _stage_rows(app)[-7:]
            assert sum(1 for row in bottom if row.strip()) >= 3

    asyncio.run(_run())


def test_thinking_pulse_is_always_the_turns_last_line():
    """The live row (pulse slot plus Stop) stays below everything while the turn runs; one pulse at most.

    The row persists while prose streams (only the pulse leaves it), so Stop is always
    reachable in the turn; its link calls ``stop_run``, and the row is gone at turn end.
    """
    from hotfix_coder.neo_v7.kit import ThinkingPulse

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            ev = app._on_ui_event
            ev({"type": "user_message", "text": "Work", "stamp": "12:00:00.00"})
            await pilot.pause(0.05)
            ev({"type": "thinking_delta", "hop": 0, "role": "strategist", "delta": "Plan it."})
            ev({"type": "tool_start", "id": "t1", "name": "read_file", "detail": "a.py"})
            ev({"type": "tool_end", "id": "t1", "summary": "ok"})
            ev({"type": "lane_open", "id": "l1", "role": "scout", "label": "Scan", "parent": None})
            ev({"type": "lane_step", "id": "l1", "text": "grep x"})
            await pilot.pause(0.1)
            pulses = list(app.query(ThinkingPulse))
            assert len(pulses) == 1
            body = app.query_one(TurnPipe).pipe_body()
            row = app.query_one(TurnLiveRow)
            assert list(body.children)[-1] is row
            assert row in pulses[0].ancestors

            # Prose hides the pulse but the row (and its Stop link) stays last.
            ev({"type": "prose_delta", "delta": "Done."})
            await pilot.pause(0.05)
            assert not list(app.query(ThinkingPulse))
            assert list(body.children)[-1] is row
            assert len(list(app.query(StopLink))) == 1
            app._last_stream_ts -= 5
            app._check_stream_idle()
            await pilot.pause(0.05)
            pulses = list(app.query(ThinkingPulse))
            assert len(pulses) == 1
            assert list(body.children)[-1] is row

            stops = []
            app.stop_run = lambda: stops.append(1)
            await pilot.click(StopLink)
            assert stops == [1]

            ev({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True})
            await pilot.pause(0.1)
            assert not list(app.query(ThinkingPulse))
            assert not list(app.query(TurnLiveRow))

    asyncio.run(_run())


def _rgb_distance(first, second):
    """Return the summed per-channel distance between two ``#rrggbb`` colors."""
    total = 0
    for start in (1, 3, 5):
        total += abs(int(first[start:start + 2], 16) - int(second[start:start + 2], 16))
    return total


def test_streaming_prose_etches_its_newest_cells_and_settles_clean():
    """Mid-stream the newest cells sit near the start of the gradient (background) and
    older ones around the primary peak; after the reveal ends nothing is tinted. Motion
    off never etches."""
    from hotfix_coder.neo_v7.markdown import NeoMarkdown

    async def _tints(motion):
        app = NeoV7App(settings={"motion": motion}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "Hi", "stamp": "12:00:00.00"})
            app._on_ui_event({"type": "prose_delta", "delta": "The quick brown fox jumps over the lazy dog. " * 6})
            # Characters age by wall-clock time, so a loaded test machine can catch a
            # moment between reveal ticks; sample until the tail spans fresh and middle-aged cells.
            md = None
            live = {}
            for _ in range(20):
                await pilot.pause(0.05)
                md = app.query_one(NeoMarkdown)
                live = md._etch_blocks()[-1].etch_tints() if md._etch_blocks() else {}
                ages = [t for cells in live.values() for t in cells.values()]
                if len(ages) >= 20 and min(ages) < 0.2 and any(0.25 <= t <= 0.6 for t in ages):
                    break
            await pilot.pause(2.0)
            settled = [block.etch_tints() for block in md._etch_blocks()]
            return live, settled, md.etch_state

    live, settled, state = asyncio.run(_tints("full"))
    positions = [t for cells in live.values() for t in cells.values()]
    assert len(positions) >= 20
    assert min(positions) < 0.2
    assert any(0.25 <= t <= 0.6 for t in positions)
    assert state is None
    assert all(not tints for tints in settled)

    live_off, _settled, _state = asyncio.run(_tints("off"))
    assert live_off == {}


def test_etch_never_re_tints_settled_text_and_never_remounts_blocks():
    """Markdown syntax, bullets, and a table stream in without ever moving a cell's
    gradient position backwards (the white-to-red flash), and earlier blocks keep their
    identity because streaming appends instead of remounting the document."""
    from hotfix_coder.neo_v7.markdown import NeoMarkdown

    body = (
        "Intro with **bold** words and `code` spans that run on for a while.\n\n"
        "## A heading\n\n"
        "- first item in the list\n- second item in the list\n\n"
        "| col a | col b |\n|---|---|\n| 1 | 2 |\n\n"
        "Closing paragraph after the table with a few more words to etch."
    )

    async def _run():
        app = NeoV7App(settings={"motion": "full"}, skip_onboarding=True)
        records = []
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "Hi", "stamp": "12:00:00.00"})
            app._on_ui_event({"type": "prose_delta", "delta": "Opening line of the reply.\n\n"})
            await pilot.pause(0.6)
            md = app.query_one(NeoMarkdown)
            first = md._etch_blocks()[0]
            original_tick = md.etch_tick

            def recording_tick(colors, now=None):
                result = original_tick(colors, now)
                total = md.etch_total()
                records.append((total, [md.etch_position(index) for index in range(total)]))
                return result

            md.etch_tick = recording_tick
            app._on_ui_event({"type": "prose_delta", "delta": body})
            await pilot.pause(3.0)
            still_first = first.is_attached and md._etch_blocks()[0] is first
            return records, still_first, md.etch_state

    records, still_first, state = asyncio.run(_run())
    assert still_first
    assert state is None
    assert max(sum(1 for t in positions if t is not None) for _total, positions in records) >= 10
    for (prev_total, prev), (total, current) in zip(records, records[1:]):
        for index in range(min(prev_total, total)):
            before = 1.0 if prev[index] is None else prev[index]
            after = 1.0 if current[index] is None else current[index]
            assert after >= before - 1e-9, (index, before, after)


def test_thinking_pulse_is_a_calm_drifting_gradient_not_a_strobe():
    """Pulse colors glide through five or more theme colors, a new peak every 2.0 s, step
    gently between neighbouring cells and frames, and freeze when motion is off."""
    from hotfix_coder.neo_v7.kit import PULSE_CELLS, PULSE_PEAK_SECONDS, PULSE_TICK_SECONDS, ThinkingPulse, pulse_colors, pulse_stops

    for name in ("crimson", "arcade", "nordic", "emerald", "cobalt", "rosewood", "slate-neon"):
        stops = pulse_stops(name)
        assert len(set(stops)) >= 5
        frame = pulse_colors(PULSE_CELLS, 3.0, name)
        following = pulse_colors(PULSE_CELLS, 3.0 + PULSE_TICK_SECONDS["full"], name)
        for left, right in zip(frame, frame[1:]):
            assert _rgb_distance(left, right) < 90
        for now_color, next_color in zip(frame, following):
            assert _rgb_distance(now_color, next_color) < 40
        # One peak to the next takes PULSE_PEAK_SECONDS: the row shows stop k+1 where it showed stop k.
        peak = PULSE_PEAK_SECONDS["full"]
        assert peak == 2.0
        assert pulse_colors(PULSE_CELLS, 0.0, name)[0] == pulse_colors(PULSE_CELLS, peak * len(stops), name)[0]
    assert pulse_colors(PULSE_CELLS, 1.0, "crimson", motion="off") == pulse_colors(PULSE_CELLS, 9.0, "crimson", motion="off")

    async def _run(motion):
        app = NeoV7App(settings={"motion": motion}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            pulse = ThinkingPulse(palette_name="crimson", motion=motion)
            await app.query_one("#neo-stage").mount(pulse)
            await pilot.pause(0.05)
            early = str(pulse.render())
            await pilot.pause(0.6)
            late = str(pulse.render())
            return early, late

    early, late = asyncio.run(_run("full"))
    assert early  # birth timing is wall-clock, too load-sensitive to assert on the early frame
    assert " " not in late[:PULSE_CELLS]
    assert "Thinking" in late
    off_early, off_late = asyncio.run(_run("off"))
    assert off_late.startswith("Thinking...")


def test_running_processes_spin_and_finished_ones_show_a_check():
    """Running lanes, tool rows, and rail TEAM members show a turning one-cell spinner;
    finished ones a check (ok color) or a square (failed); the group counts what runs."""
    from hotfix_coder.neo_v7.bridge import LANE_FAILED_STATUSES
    from hotfix_coder.neo_v7.tokens import SPINNER_FRAMES, get_palette, status_glyph
    from hotfix_coder.neo_v7.transcript import DelegationGroup, LaneCard, ToolRow

    assert status_glyph("ok") == "\u2713"
    assert status_glyph("failed") == "\u25a0"
    assert status_glyph("running", now=0.0) != status_glyph("running", now=0.1)
    assert status_glyph("running", motion="off") not in SPINNER_FRAMES
    assert "failed" in LANE_FAILED_STATUSES and "done" not in LANE_FAILED_STATUSES

    def _head(lane):
        return str(lane.query_one(".neo-pipe-head").render())

    async def _run():
        app = NeoV7App(settings={"motion": "full"}, skip_onboarding=True)
        seen = {}
        async with app.run_test(size=(144, 42)) as pilot:
            ev = app._on_ui_event
            await pilot.pause(0.05)
            ev({"type": "user_message", "text": "Go", "stamp": "12:00:00.00"})
            ev({"type": "tool_start", "id": "t1", "name": "read_file", "detail": "a.py"})
            ev({"type": "delegation_open", "id": "d1", "concurrency": "parallel", "count": 2})
            ev({"type": "lane_open", "id": "l1", "role": "scout", "label": "Scan auth.py", "parent": None})
            ev({"type": "lane_open", "id": "l2", "role": "researcher", "label": "Check runner.py", "parent": None})
            await pilot.pause(0.1)
            lanes = list(app.query(LaneCard))
            seen["first"] = [_head(lane)[0] for lane in lanes]
            seen["tool"] = str(app.query_one(ToolRow).render())[0]
            seen["group_running"] = str(app.query_one(DelegationGroup).head_text())
            seen["rail_running"] = str(app.query_one("#rail-team-list").render())
            frames = set()
            for _ in range(6):
                await pilot.pause(0.08)
                frames.add(_head(lanes[0])[0])
            seen["frames"] = frames
            ev({"type": "tool_end", "id": "t1", "summary": "15 lines"})
            ev({"type": "lane_close", "id": "l1", "summary": "done", "duration": 1, "actions": 1, "ok": True})
            ev({"type": "lane_close", "id": "l2", "summary": "failed", "duration": 1, "actions": 1, "ok": False})
            await pilot.pause(0.1)
            seen["done"] = [lane.head_text() for lane in lanes]
            seen["tool_done"] = str(app.query_one(ToolRow).render())[0]
            seen["group_done"] = str(app.query_one(DelegationGroup).head_text())
            seen["rail_done"] = str(app.query_one("#rail-team-list").render())
        return seen

    seen = asyncio.run(_run())
    assert all(glyph in SPINNER_FRAMES for glyph in seen["first"])
    assert seen["tool"] in SPINNER_FRAMES
    assert "2 running" in seen["group_running"]
    rail_rows = seen["rail_running"].splitlines()
    assert len(rail_rows) == 2
    assert all(row[0] in SPINNER_FRAMES for row in rail_rows)
    assert len(seen["frames"]) >= 2
    ok_head, failed_head = seen["done"]
    assert ok_head.plain.startswith("\u2713 Scout")
    assert str(ok_head.spans[0].style) == get_palette("crimson")["ok"]
    assert failed_head.plain.startswith("\u25a0 Researcher")
    assert seen["tool_done"] == "\u2713"
    assert "all done" in seen["group_done"]
    assert [row[0] for row in seen["rail_done"].splitlines()] == ["\u2713", "\u25a0"]


def test_prose_headings_and_links_take_soft_theme_tints_while_body_stays_paper():
    """H1/H2 lean toward the primary hue, H3 and links toward ice, H2 loses its underline,
    links keep theirs, body text stays paper, and a heading's etch lands on its own tint."""
    from hotfix_coder.neo_v7.markdown import NeoMarkdown
    from hotfix_coder.neo_v7.tokens import get_palette, heading_colors

    essay = (
        "# The Title\n\nBody text of the essay.\n\n## Section\n\nMore body with a "
        "[link](https://example.com).\n\n### Detail\n\nClosing words."
    )

    def _fg(widget):
        return widget.rich_style.color.get_truecolor().hex.lower()

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "Essay", "stamp": "12:00:00.00"})
            app._on_ui_event({"type": "prose_delta", "delta": essay})
            app._flush_stream_queues()
            await pilot.pause(0.5)
            md = app.query_one(".neo-prose-md", NeoMarkdown)
            blocks = {type(block).__name__: block for block in md._etch_blocks()}
            found = {
                "h1": _fg(blocks["EtchMarkdownH1"]),
                "h2": _fg(blocks["EtchMarkdownH2"]),
                "h3": _fg(blocks["EtchMarkdownH3"]),
                "body": _fg(blocks["EtchMarkdownParagraph"]),
                "h2_underline": bool(blocks["EtchMarkdownH2"].rich_style.underline),
            }
            link_styles = []
            for block in md._etch_blocks():
                if "link" not in block._content.plain:
                    continue
                for segment in block.render_line(0):
                    if segment.text.strip() == "link" and segment.style is not None:
                        link_styles.append(segment.style)
            found["link_styles"] = link_styles
            heading = blocks["EtchMarkdownH1"]
            total = md.etch_total()
            pal = get_palette("crimson")
            md.etch_state = {
                "colors": (pal["stage"], pal["heat"][1], pal["paper"]),
                "bands": [[0, total, 0.999]],
                "young_from": 0,
                "watermark": total,
                "generation": 999,
            }
            found["etched"] = [
                segment.style.color.get_truecolor().hex.lower()
                for segment in heading.render_line(0)
                if segment.text.strip() and segment.style is not None and segment.style.color is not None
            ]
            md.etch_state = None
        return found

    found = asyncio.run(_run())
    expected = heading_colors("crimson")
    paper = get_palette("crimson")["paper"]
    assert found["h1"] == expected["h1"]
    assert found["h2"] == expected["h2"]
    assert found["h3"] == expected["h3"]
    assert found["body"] == paper
    assert expected["h1"] != paper and expected["h3"] != paper
    assert found["h2_underline"] is False
    assert found["link_styles"]
    assert all(style.underline for style in found["link_styles"])
    assert all(_rgb_distance(color, expected["h1"]) < 8 for color in found["etched"])


def test_prose_fence_has_top_right_copy_snip_that_copies_only_the_snippet():
    """A fenced block inside prose shows Copy Snip at its top right and copies its code."""
    from hotfix_coder.neo_v7.markdown import SnipFence

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        copied = []
        app.copy_text_with_toast = lambda text, message: copied.append(text)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "Hi", "stamp": "12:00:00.00"})
            app._on_ui_event({"type": "prose_delta", "delta": "Here:\n\n```python\nprint('hi')\n```\n\nDone."})
            await pilot.pause(1.0)
            fence = app.query_one(SnipFence)
            button = fence.query_one(".neo-snip-copy")
            assert str(button.label) == "Copy Snip"
            # First row inside the fence's rounded border, flush to its right padding.
            assert button.region.y == fence.region.y + 1
            assert fence.region.right - button.region.right <= 4
            await pilot.click(button)
            await pilot.pause(0.1)
            assert copied == ["print('hi')"]

    asyncio.run(_run())


def test_expanded_thought_renders_markdown_tables():
    """An expanded thought parses Markdown: a pipe table becomes a real table widget."""
    from textual.widgets._markdown import MarkdownTable
    from hotfix_coder.neo_v7.transcript import ThoughtBlock

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            ev = app._on_ui_event
            ev({"type": "user_message", "text": "Compare", "stamp": "12:00:00.00"})
            table = "Options:\n\n| Name | Cost |\n| --- | --- |\n| a | 1 |\n| b | 2 |\n"
            ev({"type": "thinking_delta", "hop": 0, "role": "strategist", "delta": table})
            await pilot.pause(0.4)
            thought = app.query_one(ThoughtBlock)
            assert not list(thought.query(MarkdownTable))
            thought.toggle()
            await pilot.pause(0.2)
            assert len(list(thought.query(MarkdownTable))) == 1

    asyncio.run(_run())


def test_user_card_border_gradient_travels_clockwise_and_rests_with_motion_off():
    """The card draws its own rounded border; the gradient shifts one cell clockwise per
    1/perimeter of phase, the timer advances it, and motion off keeps it at rest."""
    from hotfix_coder.neo_v7.transcript import UserMessage

    async def _run(motion):
        app = NeoV7App(settings={"motion": motion}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "Hello", "stamp": "12:00:00.00"})
            await pilot.pause(0.5)
            card = app.query_one(UserMessage)
            strips = app.screen._compositor.render_strips()
            top = strips[card.region.y].text[card.region.x:card.region.right]
            phase_after_wait = app.user_border_phase

            width = card.size.width
            height = card.size.height
            perimeter = 2 * (width - 1) + 2 * (height - 1)
            app.user_border_phase = 0.0
            corner = card.border_color_at(0, 0)
            app.user_border_phase = 1.0 / perimeter
            # The color that was at the top-left corner is now one cell to its right.
            moved = card.border_color_at(1, 0)
            # Going round the right edge is clockwise too.
            app.user_border_phase = 0.0
            before_right = card.border_color_at(width - 1, 0)
            app.user_border_phase = 1.0 / perimeter
            after_right = card.border_color_at(width - 1, 1)
            return top, phase_after_wait, corner, moved, before_right, after_right

    top, phase, corner, moved, before_right, after_right = asyncio.run(_run("full"))
    assert top.startswith("\u256d") and top.endswith("\u256e")
    assert phase > 0.0
    assert corner == moved
    assert before_right == after_right

    _top, phase_off, _c, _m, _b, _a = asyncio.run(_run("off"))
    assert phase_off == 0.0


def test_ctrl_t_cycles_themes_circularly_persists_and_opens_nothing():
    """Ctrl+T steps through every palette and wraps; each step is saved as neo_palette,
    the header flashes the theme name, no screen is pushed, and Ctrl+R opens Thinking."""

    async def _run():
        saved = []
        eng = FakeEngine()
        eng.session.config["neo_palette"] = "arcade"
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True, save_settings=saved.append)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            names = list(PALETTES)
            start = app._settings["palette"]
            assert start == "arcade"
            screens_before = len(app.screen_stack)
            seen = []
            for _ in range(len(names)):
                await pilot.press("ctrl+t")
                await pilot.pause(0.05)
                seen.append(app._settings["palette"])
            assert len(app.screen_stack) == screens_before
            assert seen[-1] == start
            assert sorted(seen) == sorted(names)
            assert saved[-1] == {"neo_palette": start}
            assert len(saved) == len(names)
            clock = str(app.query_one("#neo-header-clock").render())
            assert clock.startswith("Theme: ")

            await pilot.press("ctrl+r")
            await pilot.pause(0.1)
            assert len(app.screen_stack) == screens_before + 1

    asyncio.run(_run())


def test_rail_says_team_and_no_screen_says_crew():
    """The specialist list is headed TEAM; the word crew never appears on screen."""

    async def _run():
        app = NeoV7App(settings={"motion": "off", "rail": "visible"}, skip_onboarding=True)
        async with app.run_test(size=(160, 44)) as pilot:
            await pilot.pause(0.05)
            ev = app._on_ui_event
            ev({"type": "user_message", "text": "Scan", "stamp": "12:00:00.00"})
            ev({"type": "lane_open", "id": "l1", "role": "scout", "label": "Scan repo", "parent": None})
            app._flush_stream_queues()
            await pilot.pause(0.2)
            screen = "\n".join(strip.text for strip in app.screen._compositor.render_strips())
            assert "TEAM" in screen
            assert "crew" not in screen.lower()
            assert len(list(app.query("#rail-team-list"))) == 1

    asyncio.run(_run())


def test_terminal_window_commands_pick_the_current_terminal_then_fall_back():
    """macOS prefers the scriptable terminal in use, always offers Terminal.app, and
    Linux and Windows get their usual launchers; open_terminal_window tries each."""
    from hotfix_coder.neo_v7.kit import open_terminal_window, terminal_window_commands

    def every(name):
        return "/usr/bin/" + name

    argv = ["python", "-m", "hotfix_coder", "neo-v7", "--resume", "abc"]
    mac_iterm = terminal_window_commands(argv, "/repo", environ={"TERM_PROGRAM": "iTerm.app"}, platform="darwin", which=every)
    assert [label for label, _ in mac_iterm] == ["iTerm2", "Terminal"]
    terminal_script = " ".join(mac_iterm[-1][1])
    assert "cd /repo && python -m hotfix_coder neo-v7 --resume abc" in terminal_script

    mac_ghostty = terminal_window_commands(argv, "/repo", environ={"TERM_PROGRAM": "ghostty"}, platform="darwin", which=every)
    assert [label for label, _ in mac_ghostty] == ["Terminal"]

    linux = terminal_window_commands(argv, "/repo", environ={}, platform="linux", which=lambda name: name == "xterm")
    assert [label for label, _ in linux] == ["xterm"]

    windows = terminal_window_commands(argv, "C:\\repo", environ={}, platform="win32", which=every)
    assert windows[0][1][:3] == ["wt", "-d", "C:\\repo"]

    started = []

    def flaky(command):
        if command[0] == "osascript" and not started:
            started.append("failed")
            raise OSError("not allowed")
        started.append(command[0])

    ok, detail = open_terminal_window(argv, "/repo", environ={"TERM_PROGRAM": "iTerm.app"}, platform="darwin", which=every, run=flaky)
    assert ok and detail == "Terminal"
    assert open_terminal_window(argv, "/repo", platform="linux", environ={}, which=lambda name: None)[0] is False


class ForkingEngine(FakeEngine):
    """FakeEngine that records fork requests like ``SessionEngine.fork``."""

    def __init__(self):
        super().__init__()
        self.forked = []

    def fork(self, turn_index):
        self.forked.append(turn_index)
        return {"session_id": "fork-%d" % turn_index, "turns": turn_index, "title": "Fork: x"}


def test_footer_fork_icon_opens_the_fork_in_a_new_window_or_copies_its_command():
    """The fork icon forks through its own exchange and opens a window; with no
    terminal available the resume command is copied. Without fork support it is hidden."""
    from textual.widgets import Button

    async def _run(opener_ok):
        eng = ForkingEngine()
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        opened = []
        copied = []
        app._open_terminal = lambda argv, cwd: (opened.append((argv, cwd)) or (opener_ok, "Terminal" if opener_ok else "none"))
        app.copy_text_with_toast = lambda text, message: copied.append(text)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            ev = app._on_ui_event
            ev({"type": "user_message", "text": "Hi", "stamp": "12:00:00.00"})
            ev({"type": "prose_delta", "delta": "Hello."})
            ev({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True, "reply": "Hello."})
            app._flush_stream_queues()
            await pilot.pause(0.2)
            footer = app.query_one(TurnFooter)
            fork = footer.query_one(".neo-footer-fork", Button)
            assert fork.tooltip == "Fork chat from here"
            await pilot.click(fork)
            await pilot.pause(0.1)
            return eng.forked, opened, copied

    forked, opened, copied = asyncio.run(_run(True))
    assert forked == [1]
    assert opened[0][0][-3:] == ["neo-v7", "--resume", "fork-1"]
    assert opened[0][1] == "/tmp/scratch"
    assert copied == []

    _forked, _opened, copied = asyncio.run(_run(False))
    assert copied and copied[0].endswith("neo-v7 --resume fork-1")

    async def _no_fork():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            ev = app._on_ui_event
            ev({"type": "user_message", "text": "Hi", "stamp": "12:00:00.00"})
            ev({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True, "reply": "Hi."})
            app._flush_stream_queues()
            await pilot.pause(0.2)
            return list(app.query(".neo-footer-fork"))

    assert asyncio.run(_no_fork()) == []


def test_live_steer_card_tracks_delivery_side_reply_and_recall():
    """A mid-turn steer renders in the running turn and walks queued, received, reply, recall.

    Engine events are the real shapes: ``steering_queued`` (engine submit),
    ``steering_applied`` (strategist), ``message_update`` on the ``steer`` channel (the
    side reply), and ``hotfix_steer_reply`` (the reply and its decision). The side reply
    never leaks into the turn's main prose, and Send never becomes Stop.
    """
    from hotfix_coder.neo_v7.transcript import SteerCard

    async def _run():
        eng = FakeEngine()
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            eng.submit("Fix the retry test")
            eng.emit({
                "type": "hotfix_delegation_node", "phase": "started", "run_id": "r1",
                "role": "scout", "contract": {"objective": "Map retry paths"},
            })
            await pilot.pause(0.1)

            eng.emit({"type": "steering_queued", "text": "leave runner.py alone"})
            await pilot.pause(0.05)
            card = app.query_one(SteerCard)
            assert card.text == "leave runner.py alone"
            assert card.status == "Delivered when scout report back"
            pipe = app.query_one(TurnPipe)
            assert card in pipe.query(SteerCard)
            assert list(pipe.pipe_body().children)[-1] is app.query_one(TurnLiveRow)

            eng.emit({"type": "steering_applied", "text": "leave runner.py alone"})
            await pilot.pause(0.05)
            assert card.status == SteerCard.STATUS_RECEIVED

            eng.emit({"type": "message_update", "hop": 0, "role": "strategist", "channel": "steer",
                      "delta": "Understood, recalling the scout."})
            await pilot.pause(0.1)
            eng.emit({"type": "hotfix_steer_reply", "text": "Understood, recalling the scout.", "decision": "recall"})
            await pilot.pause(0.1)
            app._flush_stream_queues()
            await pilot.pause(0.05)
            assert card.reply_block().plain_text() == "Understood, recalling the scout."
            assert card.status == SteerCard.STATUS_RECALLED
            # The side reply lives in the card, not in the turn's main prose.
            main_prose = [b for b in app.query(ProseBlock) if card not in b.ancestors]
            assert not main_prose
            assert str(app.query_one("#neo-primary-btn").label) == "Send"

    asyncio.run(_run())


def test_steer_reply_streamed_in_the_same_tick_as_the_card_is_kept():
    """A side-reply delta can land before its SteerCard mounts; the text must survive.

    The fixture ``steer`` scenario and a fast engine both deliver ``steer_open`` and the
    first ``steer_delta`` back to back, so the reply block is created on an unmounted card.
    """
    from hotfix_coder.neo_v7.transcript import SteerCard

    async def _run():
        app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "Make saves crash-safe.", "stamp": "12:00:00.00"})
            app._on_ui_event({"type": "steer_open", "text": "keep JSON"})
            app._on_ui_event({"type": "steer_delta", "delta": "Understood, JSON stays."})
            app._on_ui_event({"type": "steer_reply_end", "decision": "continue", "text": ""})
            app._flush_stream_queues()
            await pilot.pause(0.1)
            card = app.query_one(SteerCard)
            assert card.reply_block().plain_text() == "Understood, JSON stays."
            assert card.status == SteerCard.STATUS_RECEIVED

    asyncio.run(_run())


def test_welcome_modes_show_one_line_or_four_plus_three_never_free_wrap():
    """The seven welcome mode chips use exactly two shapes: one line, or 4 on top and 3 below.

    In-between widths that free wrapping would split 5 + 2 or 6 + 1 snap to 4 + 3.
    """
    from hotfix_coder.neo_v7.onboarding import mode_rows

    assert mode_rows([8] * 7, 200) == [[0, 1, 2, 3, 4, 5, 6]]
    assert mode_rows([8] * 7, 60) == [[0, 1, 2, 3], [4, 5, 6]]

    def chip_counts(size):
        async def _run():
            app = NeoV7App(settings={"motion": "off"}, skip_onboarding=True)
            async with app.run_test(size=size) as pilot:
                await pilot.pause(0.2)
                rows = app.query(".welcome-mode-row")
                return [len(row.query(".welcome-mode-btn")) for row in rows]

        return asyncio.run(_run())

    assert chip_counts((144, 42)) == [7]
    assert chip_counts((80, 28)) == [4, 3]


def test_harness_picker_pins_through_the_engine(monkeypatch):
    """Bare ``/harness`` opens a Harness table; Enter pins the row through ``engine.switch_harness``.

    The listing and the pin are stubbed so the test does not depend on which
    generation folders exist on this machine. Picking the running harness only
    moves the pin, so the app stays open and says what the next launch runs.
    """
    from textual.widgets import DataTable

    import hotfix_harness.config as harness_config
    import hotfix_harness.generations as harness_generations
    from hotfix_coder.neo_v7.kit import TablePickerModal

    builds = [
        {"id": "hfx-v7a", "generation": "HFX-V7A", "status": "default", "version": "0.15.0", "active": True},
        {"id": "hfx-v7b", "generation": "HFX-V7B", "status": "experimental", "version": "0.15.0", "active": False},
    ]
    monkeypatch.setattr(harness_config, "list_tfc_harnesses", lambda home_dir=None: builds)
    monkeypatch.setattr(harness_generations, "current_pin", lambda home_dir=None: "hfx-v7b")

    engine = FakeEngine()
    picks = []

    def _switch_harness(name):
        picks.append(name)
        return {"id": name, "switched": False}

    engine.switch_harness = _switch_harness

    async def _run():
        app = NeoV7App(engine=engine, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            app._submit_prompt("/harness")
            await pilot.pause(0.2)
            assert isinstance(app.screen, TablePickerModal)
            table = app.screen.query_one(DataTable)
            assert [str(c.label) for c in table.columns.values()] == ["Harness", "Status", "Version", "Current"]
            assert table.row_count == 2
            # The cursor starts on the pin, which is what Enter would keep.
            assert table.cursor_row == 1
            await pilot.press("up")
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert not isinstance(app.screen, TablePickerModal)
        assert engine.slash_calls == []

    asyncio.run(_run())
    assert picks == ["hfx-v7a"]


def test_think_chip_shows_resolved_level_and_picker_lists_model_levels():
    """The Think chip reads the resolved level, and the picker lists only that model's levels."""
    from hotfix_coder.neo_v7.kit import OptionPickerModal

    async def _run():
        eng = FakeEngine()
        eng.session.config["thinking_effective"] = "medium"
        eng.session.config["thinking_levels"] = ["low", "medium", "high"]
        eng.session.config["default_thinking_level"] = "off"
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            chip = app.query_one("#neo-think-btn")
            assert "medium" in str(chip.label)
            assert "cannot be off" in str(chip.label)
            assert "off" not in str(chip.label).split("cannot")[0]
            app.open_think_modal()
            await pilot.pause(0.1)
            picker = app.screen
            assert isinstance(picker, OptionPickerModal)
            ids = [item["id"] for item in picker._items]
            assert ids == ["low", "medium", "high"]

    asyncio.run(_run())


def test_unknown_cost_omits_dollar_text_in_footer_composer_and_rail():
    """An unpriced turn shows no dollar text and no $0.0000 in the three cost places."""

    async def _run():
        eng = FakeEngine()
        app = NeoV7App(engine=eng, settings={"motion": "off", "rail": "shown"}, skip_onboarding=True)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            app._state["session_cost_known"] = False
            app._sync_chips()
            app._sync_rail()
            await pilot.pause(0.05)
            cost = app.query_one("#neo-session-cost")
            assert cost.display is False
            assert "$" not in str(cost.render())
            rail = app.query_one("#rail-cost-section")
            assert rail.display is False
            app._on_ui_event({"type": "user_message", "text": "hello", "stamp": "12:00:00.00"})
            app._on_ui_event({
                "type": "turn_end",
                "status": "Done",
                "duration": 2,
                "turn_cost": 0.0,
                "turn_cost_known": False,
                "session_cost_known": False,
                "trace_id": "",
                "ok": True,
            })
            await pilot.pause(0.1)
            footer = app.query_one(TurnFooter)
            meta = str(footer.query_one(".neo-footer-meta").render())
            assert "$" not in meta
            assert "$0.0000" not in meta

    asyncio.run(_run())


def test_priced_turn_still_shows_dollar_cost():
    """A priced model still prints turn and session dollars."""

    async def _run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "hello", "stamp": "12:00:00.00"})
            app._on_ui_event({
                "type": "turn_end",
                "status": "Done",
                "duration": 2,
                "turn_cost": 0.0012,
                "turn_cost_known": True,
                "session_cost_known": True,
                "trace_id": "",
                "ok": True,
            })
            await pilot.pause(0.1)
            footer = app.query_one(TurnFooter)
            meta = str(footer.query_one(".neo-footer-meta").render())
            assert "$0.0012" in meta
            assert "Session $" in meta

    asyncio.run(_run())


def test_local_zero_price_still_shows_cost():
    """A local model with a stated price of zero still shows $0.0000."""

    async def _run():
        eng = FakeEngine()
        eng.session.provider = "ai-server-01"
        eng.session.model = "default"
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            app._state["session_cost_known"] = True
            app._state["cost_total"] = 0.0
            app._sync_chips()
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "hello", "stamp": "12:00:00.00"})
            app._on_ui_event({
                "type": "turn_end",
                "status": "Done",
                "duration": 1,
                "turn_cost": 0.0,
                "turn_cost_known": True,
                "session_cost_known": True,
                "trace_id": "",
                "ok": True,
            })
            await pilot.pause(0.1)
            footer = app.query_one(TurnFooter)
            meta = str(footer.query_one(".neo-footer-meta").render())
            assert "$0.0000" in meta

    asyncio.run(_run())


def test_german_plan_approval_click_sends_the_build_id(monkeypatch, tmp_path):
    """A German plan card still approves by click, because the click sends the choice id."""
    from hotfix_coder.neo_v7 import i18n

    _isolate_home(monkeypatch, tmp_path)
    i18n.set_language("de")
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            eng.emit({"type": "hotfix_user_message", "text": "Plan", "local_time": "14:00:00.00"})
            eng.emit({
                "type": "extension_ui_request",
                "id": "plan-1",
                "title": "Plan fertig. Bauen?",
                "kind": "plan_approval",
                "options": ["Diesen Plan bauen", "Weiterplanen"],
                "choices": [
                    {"id": "build", "label": "Diesen Plan bauen"},
                    {"id": "revise", "label": "Weiterplanen"},
                ],
            })
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "reply": "Plan fertig.", "suspended": True})
            eng._running = False
            await pilot.pause(0.2)
            assert app.query_one(QuestionCard)
            await pilot.press("1")
            await pilot.pause(0.05)
            assert eng.answered == [("build", "plan-1")]

    try:
        asyncio.run(_run())
    finally:
        i18n.set_language("en")


def test_mode_switch_card_enter_switches_and_escape_stays(monkeypatch, tmp_path):
    """ModeSwitchCard has two buttons, no text field; Esc stays."""
    _isolate_home(monkeypatch, tmp_path)
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            eng.emit({"type": "hotfix_user_message", "text": "Edit now", "local_time": "14:00:00.00"})
            eng.emit({
                "type": "extension_ui_request",
                "id": "mode-1",
                "title": "Switch to Coder so I can edit?",
                "kind": "mode_switch",
                "options": ["Switch to Coder", "Stay in Thinker"],
                "choices": [
                    {"id": "switch", "label": "Switch to Coder"},
                    {"id": "stay", "label": "Stay in Thinker"},
                ],
            })
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "reply": "Need a switch.", "suspended": True})
            eng._running = False
            await pilot.pause(0.2)
            card = app.query_one(ModeSwitchCard)
            assert not list(card.query("Input"))
            await pilot.press("escape")
            await pilot.pause(0.05)
            assert eng.answered == [("stay", "mode-1")]

    asyncio.run(_run())


def test_next_step_chip_with_mode_switches_then_sends(monkeypatch, tmp_path):
    """A next-step chip that names a mode switches to it, then sends the label."""
    _isolate_home(monkeypatch, tmp_path)
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.insert("What next?")
            await pilot.press("enter")
            await pilot.pause(0.05)
            eng.emit({
                "type": "hotfix_next_steps",
                "steps": [{"label": "Plan the rewrite", "mode": "planner"}, "Run the tests"],
            })
            eng.emit({"type": "hotfix_turn_result", "elapsed_s": 1, "reply": "Done."})
            eng._running = False
            await pilot.pause(0.15)
            chips = app.query_one(NextStepChips)
            chips.query(".neo-next-step").first().press()
            await pilot.pause(0.1)
            assert eng.session.mode == "planner"
            assert eng.submitted[-1] == "Plan the rewrite"

    asyncio.run(_run())


def test_header_rename_and_long_name_keeps_buttons(monkeypatch, tmp_path):
    """Clicking the header date renames the session; a 60-character name keeps the four buttons."""
    _isolate_home(monkeypatch, tmp_path)
    eng = FakeEngine()

    async def _run():
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause(0.05)
            await pilot.click("#neo-header-name")
            await pilot.pause(0.05)
            field = app.query_one("#neo-header-rename")
            assert field.display
            field.value = "A" * 60
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert eng.session_name == "A" * 60
            label = str(app.query_one("#neo-header-name").label)
            assert label.endswith("...")
            assert len(label) >= 8
            for bid in ("#neo-shortcuts-btn", "#neo-copy-chat-btn", "#neo-logs-btn", "#neo-settings-btn"):
                button = app.query_one(bid)
                assert button.display
                assert str(button.label).strip()
            await pilot.click("#neo-header-name")
            await pilot.pause(0.05)
            field = app.query_one("#neo-header-rename")
            field.value = ""
            await pilot.press("enter")
            await pilot.pause(0.05)
            assert eng.session_name == ""
            assert str(app.query_one("#neo-header-name").label)

    asyncio.run(_run())


def test_think_chip_says_none_when_the_model_does_not_think():
    """A model with no thinking levels shows Think: none."""

    async def _run():
        eng = FakeEngine()
        eng.session.config["thinking_effective"] = "none"
        eng.session.config["thinking_levels"] = []
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            chip = app.query_one("#neo-think-btn")
            assert "none" in str(chip.label).lower()

    asyncio.run(_run())


def test_self_and_customize_and_unknown_slash_fallthrough():
    """`/self` reports identity, `/customize` opens the tab, unknown slash reaches the Strategist."""
    from textual.widgets import TabbedContent

    class FallthroughEngine(FakeEngine):
        def handle_slash(self, text):
            self.slash_calls.append(text)
            return None

    engine = FallthroughEngine()

    async def _run():
        app = NeoV7App(engine=engine, settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 42)) as pilot:
            await pilot.pause(0.05)
            app._submit_prompt("/self")
            await pilot.pause(0.1)
            notices = [str(n.render()) for n in app.query(NoticeLine)]
            joined = "\n".join(notices)
            assert "Harness " in joined
            assert "/customize" in joined
            assert engine.submitted == []

            app._submit_prompt("/customize")
            await pilot.pause(0.2)
            assert isinstance(app.screen, SettingsModal)
            tabs = app.screen.query_one(TabbedContent)
            assert tabs.active == "tab-customize"
            await pilot.press("escape")
            await pilot.pause(0.1)

            app._submit_prompt("/review")
            await pilot.pause(0.1)
            assert engine.slash_calls == ["/review"]
            assert engine.submitted == ["/review"]

    asyncio.run(_run())
