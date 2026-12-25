"""Main Textual application and launcher for the live, shippable ``hotfix neo-v5`` interface."""

import argparse
from datetime import datetime
from pathlib import Path
import time

from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from hotfix_harness.conversation.modes import canonical_mode, get_mode_spec
from hotfix_coder.neo_v5.bridge import EngineBridge
from hotfix_coder.neo_v5.kit import (
    HeatLine,
    LogsModal,
    NeoComposer,
    OptionPickerModal,
    SettingsModal,
    ShortcutsModal,
    TablePickerModal,
    TerminalInputGuard,
    flash_press,
)
from hotfix_coder.neo_v5.onboarding import EmptyState, OnboardingScreen, ReviewModal
from hotfix_coder.neo_v5.rail import NeoRail
from hotfix_coder.neo_v5.script import SCENARIO_QUESTION, SCENARIO_RETRY, ScriptReplayer
from hotfix_coder.neo_v5.tokens import (
    DEFAULT_SETTINGS,
    GLYPHS,
    HOTFIX_URL,
    LINKEDIN_URL,
    MODES,
    PALETTES,
    THINK_LEVELS,
    build_textual_theme,
    get_palette,
    palette_css_variables,
)
from hotfix_coder.neo_v5.transcript import (
    CodeBlockCard,
    CrewFoldStrip,
    DiffCard,
    LaneCard,
    NoticeLine,
    ParallelHeader,
    ProseBlock,
    QuestionCard,
    RecoveryCard,
    ToolRow,
    TurnFooter,
    UserMessage,
    local_hhmmss_cc,
)


def _format_header_clock(dt=None):
    """Format local date and time as ``Mon Sept 03 ~ 14:23:43``."""
    now = dt or datetime.now()
    text = now.strftime("%a %b %d ~ %H:%M:%S")
    return text.replace(" Sep ", " Sept ")


class _BrandLink(Static):
    """Clickable flame brand that opens ``https://hotfixcoder.com`` in a new tab."""

    def on_click(self):
        """Open Hotfix Coder website."""
        self.app.open_url(HOTFIX_URL)


class _CreditLink(Static):
    """Clickable composer footer credit linking to James Rolfsen's LinkedIn."""

    def on_click(self):
        """Open James Rolfsen's LinkedIn profile."""
        self.app.open_url(LINKEDIN_URL)


class NeoV5App(App):
    """Live Neo V5 interface bound to ``SessionEngine`` (with fixture mode for tests/shots)."""

    CSS_PATH = "neo.tcss"
    ENABLE_COMMAND_PALETTE = False

    BINDINGS = [
        Binding("ctrl+p", "open_model_modal", "Models", priority=True),
        Binding("ctrl+m", "open_mode_modal", "Mode", priority=True),
        Binding("shift+tab", "cycle_mode", "Cycle Mode", priority=True),
        Binding("ctrl+t", "open_think_modal", "Thinking", priority=True),
        Binding("ctrl+b", "toggle_rail", "Panel", priority=True),
        Binding("ctrl+k", "open_shortcuts_modal", "Shortcuts", priority=True),
        Binding("ctrl+l", "open_logs_modal", "Logs", priority=True),
        Binding("ctrl+s", "open_settings_modal", "Settings", priority=True),
        Binding("ctrl+y", "copy_full_chat", "Copy Chat", priority=True),
        Binding("ctrl+g", "quote_selection", "Quote Selection", priority=True),
        Binding("end", "jump_latest", "Jump to latest"),
        Binding("ctrl+q", "quit_app", "Quit", priority=True),
        Binding("escape", "handle_escape", "Stop / Close", priority=True),
    ]

    def __init__(self, engine=None, settings=None, skip_onboarding=False, speed=1.0, start_scenario=None):
        self._engine = engine
        self._settings = dict(DEFAULT_SETTINGS)
        if engine is not None and getattr(engine, "session", None) is not None:
            cfg = getattr(engine.session, "config", None) or {}
            theme = str(cfg.get("theme") or "").strip().lower()
            if theme in PALETTES:
                self._settings["palette"] = theme
        if settings:
            self._settings.update(settings)
        super().__init__()
        self._skip_onboarding = bool(skip_onboarding)
        self._speed = float(speed)
        self._start_scenario = start_scenario
        self._boot_ts = time.monotonic()
        self._bridge = EngineBridge(engine, self) if engine is not None else None
        self._replayer = ScriptReplayer(self, speed=self._speed)
        self._turn_counter = 0
        self._active_turn_id = 0
        self._active_prose = None
        self._active_lanes = {}
        self._active_groups = {}
        self._active_codes = {}
        self._active_diffs = {}
        self._active_tools = {}
        self._turn_diffs = []
        self._turn_widgets = {}
        self._turn_replies = {}
        self._turn_prompts = {}
        self._undo_stack = []
        self._pinned = True
        self._selected_text = ""
        self._last_prompt = ""
        self._logs = [
            {"time": local_hhmmss_cc(), "kind": "boot", "message": "Session initialized (hotfix_coder.neo_v5)"},
        ]
        self._state = self._initial_state()

    def _initial_state(self):
        """Build initial state dict from ``self._engine`` when present."""
        if self._engine is not None and getattr(self._engine, "session", None) is not None:
            sess = self._engine.session
            cfg = getattr(sess, "config", None) or {}
            return {
                "provider": str(getattr(sess, "provider", None) or cfg.get("default_provider") or "openrouter"),
                "model": str(getattr(sess, "model", None) or cfg.get("default_model") or "deepseek/deepseek-v4.1-flash-1017"),
                "mode": canonical_mode(getattr(sess, "mode", None) or "coder"),
                "thinking": str(cfg.get("default_thinking_level") or "medium"),
                "cwd": str(getattr(sess, "cwd", None) or "."),
                "session_id": str(getattr(sess, "session_id", None) or ""),
                "tokens_used": 0,
                "tokens_limit": 128000,
                "cost_total": 0.0,
                "cost_history": [],
                "turns": 0,
                "session_elapsed": "00:00",
                "running": False,
                "crew": [],
                "files": [],
            }
        return {
            "provider": "openrouter",
            "model": "deepseek/deepseek-v4.1-flash-1017",
            "mode": "coder",
            "thinking": "medium",
            "cwd": ".",
            "session_id": "fixture",
            "tokens_used": 0,
            "tokens_limit": 128000,
            "cost_total": 0.0,
            "cost_history": [],
            "turns": 0,
            "session_elapsed": "00:00",
            "running": False,
            "crew": [],
            "files": [],
        }

    def get_css_variables(self):
        """Provide palette CSS variables before ``neo.tcss`` is parsed."""
        variables = super().get_css_variables()
        variables.update(palette_css_variables(self._settings["palette"]))
        return variables

    def _recent_sessions(self):
        """Read real recent sessions from ``self._engine`` when available."""
        if self._engine is not None and hasattr(self._engine, "list_sessions"):
            try:
                return list(self._engine.list_sessions() or [])
            except Exception:
                return []
        return []

    def compose(self):
        """Compose top bar with centered clock, heat line, left rail, stage, and aligned dock."""
        with Horizontal(id="neo-header"):
            yield Button(GLYPHS["panel"], id="neo-rail-btn")
            yield _BrandLink("", id="neo-brand")
            yield Static(_format_header_clock(), id="neo-header-clock")
            yield Button(GLYPHS["bolt"] + " Shortcuts", id="neo-shortcuts-btn", classes="neo-hdr-btn")
            yield Button(GLYPHS["copy"] + " Copy Chat", id="neo-copy-chat-btn", classes="neo-hdr-btn")
            yield Button(GLYPHS["logs"] + " View Logs", id="neo-logs-btn", classes="neo-hdr-btn")
            yield Button(GLYPHS["gear"] + " Settings", id="neo-settings-btn", classes="neo-hdr-btn")
        yield HeatLine(id="neo-heatline")
        with Horizontal(id="neo-body"):
            yield NeoRail(id="neo-rail")
            with Vertical(id="neo-stage-wrap"):
                with VerticalScroll(id="neo-stage"):
                    yield EmptyState(self._run_starter, self._load_session, recent_sessions=self._recent_sessions())
                yield Button("Jump to latest " + GLYPHS["arrow_down"], id="neo-jump-latest")
                with Vertical(id="neo-selection-wrap"):
                    with Horizontal(id="neo-selection-bar"):
                        yield Static("", id="neo-selection-text")
                        yield Button("Copy text", id="neo-sel-copy", classes="neo-sel-btn")
                        yield Button("Quote text", id="neo-sel-quote", classes="neo-sel-btn")
                        yield Button("Clear", id="neo-sel-clear", classes="neo-sel-btn")
                with Vertical(id="neo-dock"):
                    with Vertical(id="neo-composer-box"):
                        with Horizontal(id="neo-composer-main"):
                            yield NeoComposer(
                                "",
                                placeholder="Ask anything, / for commands  |  Enter send  |  Shift+Enter newline",
                                id="neo-composer",
                            )
                            yield Button("Send", id="neo-primary-btn")
                        with Horizontal(id="neo-controls-inside"):
                            yield Button("", id="neo-mode-btn", classes="neo-chip-btn")
                            yield Button("", id="neo-model-btn", classes="neo-chip-btn")
                            yield Button("", id="neo-think-btn", classes="neo-chip-btn")
                            yield Static("", id="neo-controls-spacer")
                            yield Static("Session: $0.0000", id="neo-session-cost")
                            yield _CreditLink("", id="neo-credit-link")

    def on_mount(self):
        """Register themes, attach bridge, rebuild history, and check readiness."""
        for name in PALETTES:
            self.register_theme(build_textual_theme(name))
        self._apply_settings()
        self._sync_rail()
        self._sync_responsive()
        self._tick_clock()
        self.set_interval(1.0, self._tick_clock)
        self.set_interval(0.25, self._check_scroll_pin)

        if self._bridge is not None:
            self._bridge.attach()
            self.set_interval(0.03, self._bridge.drain)
            self._rebuild_history()

        self.query_one("#neo-composer", NeoComposer).focus()

        if self._start_scenario:
            self._run_starter(self._start_scenario)
        elif not self._skip_onboarding:
            need_onboard = self._needs_onboarding()
            if need_onboard:
                self.push_screen(
                    OnboardingScreen(self._settings, self._preview_palette, engine=self._engine),
                    self._on_onboarding_done,
                )

    def on_unmount(self):
        """Detach engine listener cleanly."""
        if self._bridge is not None:
            self._bridge.detach()

    def _needs_onboarding(self):
        """Return True when the live session has no ready model connection."""
        if self._engine is None:
            return True
        try:
            from hotfix_harness.onboarding import check_model_readiness, uses_runtime_llm_builder

            if not uses_runtime_llm_builder(self._engine):
                return False
            return not bool(check_model_readiness(self._engine, probe_local=True).get("ready", True))
        except Exception:
            return False

    def _rebuild_history(self):
        """Render existing ``engine.visible_messages()`` when resuming a session."""
        if self._engine is None or not hasattr(self._engine, "visible_messages"):
            return
        try:
            messages = list(self._engine.visible_messages() or [])
        except Exception:
            return
        if not messages:
            return
        stage = self.query_one("#neo-stage", VerticalScroll)
        self._clear_empty_state()
        for child in list(stage.children):
            child.remove()
        for idx, msg in enumerate(messages, start=1):
            role = str(msg.get("role") or "")
            content = str(msg.get("content") or "")
            if role == "user":
                stage.mount(UserMessage(content, turn_id=idx))
            elif role == "assistant" and content:
                pb = ProseBlock(turn_id=idx)
                stage.mount(pb)
                pb.append_delta(content)
                pb.finish()
        self.call_after_refresh(self._scroll_bottom)

    def _tick_clock(self):
        """Update the centered live date/time clock and session elapsed timer."""
        if not self.is_running or not getattr(self, "_screen_stack", None):
            return
        now = _format_header_clock()
        for clk in self.query("#neo-header-clock"):
            clk.update(now)
        secs = max(int(time.monotonic() - self._boot_ts), 0)
        self._state["session_elapsed"] = "%02d:%02d" % (secs // 60, secs % 60)

    def _on_onboarding_done(self, result):
        """Apply chosen theme and model from onboarding and focus the composer."""
        if isinstance(result, dict):
            if result.get("palette"):
                self._settings["palette"] = result["palette"]
                if self._engine is not None and hasattr(self._engine, "set_theme"):
                    try:
                        self._engine.set_theme(result["palette"], persist=True)
                    except Exception:
                        pass
            if result.get("model"):
                self._state["model"] = result["model"]
            if result.get("provider"):
                self._state["provider"] = result["provider"]
            self._refresh_from_engine()
            self._apply_settings()
            self._log("onboard", "Completed (%s)" % result.get("model", ""))
        self.query_one("#neo-composer", NeoComposer).focus()

    def _preview_palette(self, name):
        """Live-preview a theme during onboarding."""
        self._settings["palette"] = name
        self._apply_settings()

    def _log(self, kind, msg):
        """Append a structured log entry."""
        self._logs.append({"time": local_hhmmss_cc(), "kind": kind, "message": msg})

    def _refresh_from_engine(self):
        """Sync ``self._state`` fields from ``self._engine.session``."""
        if self._engine is None or getattr(self._engine, "session", None) is None:
            return
        sess = self._engine.session
        cfg = getattr(sess, "config", None) or {}
        self._state["provider"] = str(getattr(sess, "provider", None) or self._state.get("provider") or "openrouter")
        self._state["model"] = str(getattr(sess, "model", None) or self._state.get("model") or "")
        self._state["mode"] = canonical_mode(getattr(sess, "mode", None) or self._state.get("mode") or "coder")
        self._state["thinking"] = str(cfg.get("default_thinking_level") or self._state.get("thinking") or "medium")
        self._state["cwd"] = str(getattr(sess, "cwd", None) or ".")
        self._state["session_id"] = str(getattr(sess, "session_id", None) or "")

    def _apply_settings(self):
        """Apply theme, rail visibility, density, and motion across all widgets."""
        pal_name = self._settings["palette"]
        pal = get_palette(pal_name)
        motion = self._settings["motion"]
        self.theme = "neov5-" + pal_name

        brand = Text()
        brand.append(GLYPHS["flame"] + " ", style="bold " + pal["heat"][1])
        brand.append("Hotfix Coder", style="bold " + pal["paper"])
        for b in self.query("#neo-brand"):
            b.update(brand)

        credit = Text()
        # Use two spaces after the heart glyph because terminal fonts render U+2764+FE0F as 2 cells wide.
        credit.append("Made with " + GLYPHS["heart"] + "  by ", style=pal["faint"])
        credit.append("James Rolfsen", style="underline " + pal["muted"])
        for c in self.query("#neo-credit-link"):
            c.update(credit)

        for heat in self.query("#neo-heatline"):
            heat.configure(pal_name, motion)
        if self._settings["rail"] == "hidden":
            self.screen.add_class("rail-hidden")
        else:
            self.screen.remove_class("rail-hidden")

        for lane in self.query(LaneCard):
            lane.set_density(self._settings["density"], pal_name)
        for card in self.query(DiffCard):
            card.restyle(pal_name)
        for foot in self.query(TurnFooter):
            foot.restyle(pal_name)
        self._sync_chips()
        self._sync_rail()

    def _mode_label(self, mode_id):
        """Return display label (plus badge when guarded) for a mode ID."""
        cid = canonical_mode(mode_id)
        for m in MODES:
            if m["id"] == cid:
                if m.get("badge"):
                    return "%s  %s" % (m["label"], m["badge"])
                return m["label"]
        return cid.capitalize()

    def _sync_chips(self):
        """Refresh mode, model, thinking, and inline session cost labels inside the composer."""
        for btn in self.query("#neo-mode-btn"):
            btn.label = self._mode_label(self._state["mode"]) + " " + GLYPHS["caret"]
        for btn in self.query("#neo-model-btn"):
            btn.label = self._state["model"] + " " + GLYPHS["caret"]
        for btn in self.query("#neo-think-btn"):
            btn.label = "Think: " + self._state["thinking"] + " " + GLYPHS["caret"]
        for sc in self.query("#neo-session-cost"):
            sc.update("Session: $%.4f" % float(self._state["cost_total"]))

    def _sync_rail(self):
        """Refresh the left rail from ``self._state``."""
        for rail in self.query(NeoRail):
            rail.refresh_from_state(
                self._state, self._settings["palette"], self._settings["motion"]
            )

    def _sync_responsive(self):
        """Auto-hide the left rail below 120 columns and credit below 110 columns."""
        width = int(self.size.width or 120)
        if width < 120:
            self.screen.add_class("narrow")
        else:
            self.screen.remove_class("narrow")
            self.screen.remove_class("rail-slideover")
        if width < 110:
            self.screen.add_class("hide-credit")
        else:
            self.screen.remove_class("hide-credit")

    def on_resize(self):
        """Update responsive rail and credit layout when terminal width changes."""
        self._sync_responsive()

    def _check_scroll_pin(self):
        """Show Jump-to-latest pill when the user scrolls away from the bottom."""
        if not self.is_running or not getattr(self, "_screen_stack", None):
            return
        if isinstance(self.screen, ModalScreen):
            return
        stages = list(self.query("#neo-stage"))
        btns = list(self.query("#neo-jump-latest"))
        if not stages or not btns:
            return
        stage = stages[0]
        btn = btns[0]
        if stage.max_scroll_y - stage.scroll_y > 2.0:
            self._pinned = False
            btn.add_class("shown")
        else:
            self._pinned = True
            btn.remove_class("shown")

    def _scroll_bottom(self):
        """Keep the transcript pinned to the bottom when ``_pinned`` is True."""
        if self._pinned:
            for stage in self.query("#neo-stage"):
                stage.scroll_end(animate=False)

    def _clear_empty_state(self):
        """Remove the empty-state card before mounting the first turn."""
        for empty in self.query("#neo-empty"):
            empty.remove()

    def _mount_to_stage(self, widget, turn_id=None):
        """Mount ``widget`` into ``#neo-stage`` and track it for undo/retract if ``turn_id`` is set."""
        stages = list(self.query("#neo-stage"))
        if not stages:
            return widget
        self._clear_empty_state()
        stages[0].mount(widget)
        if turn_id:
            self._turn_widgets.setdefault(turn_id, []).append(widget)
        self.call_after_refresh(self._scroll_bottom)
        return widget

    def _set_running(self, running):
        """Toggle primary button between Send and Stop, plus HeatLine state."""
        self._state["running"] = bool(running)
        btns = list(self.query("#neo-primary-btn"))
        boxes = list(self.query("#neo-composer-box"))
        heats = list(self.query("#neo-heatline"))
        if not btns or not boxes or not heats:
            return
        btn, box, heat = btns[0], boxes[0], heats[0]
        if running:
            btn.label = "Stop"
            btn.add_class("stop")
            box.add_class("running")
            heat.start_run()
        else:
            btn.label = "Send"
            btn.remove_class("stop")
            box.remove_class("running")
        self._sync_rail()

    def _run_starter(self, key):
        """Run one of the fixture scenarios by key (``--shots`` / tests)."""
        prompts = {
            "retry": "Fix the retry ceiling test and keep cancel polling responsive.",
            "question": "Wire the unknown-flag rule in config_loader.py.",
        }
        if key not in prompts:
            return
        self._begin_fixture_turn(prompts[key], scenario_key=key)

    def _load_session(self, session_id):
        """Load a real session by ID through ``self._engine``."""
        if self._engine is not None and hasattr(self._engine, "load_session"):
            try:
                self._engine.load_session(session_id)
                self._refresh_from_engine()
                self._rebuild_history()
                self._sync_chips()
                self._sync_rail()
                self.notify("Loaded session " + session_id[:12])
            except Exception as exc:
                self.notify(str(exc), severity="error")

    def _submit_prompt(self, prompt):
        """Handle slash commands or submit a real prompt to ``SessionEngine``."""
        text = str(prompt or "").strip()
        if not text:
            return
        self._last_prompt = text

        if text.startswith("/") and self._engine is not None and hasattr(self._engine, "handle_slash"):
            try:
                res = self._engine.handle_slash(text)
                msg = res.get("message") if isinstance(res, dict) else str(res or "")
                if msg:
                    self._mount_to_stage(NoticeLine(msg))
                self._refresh_from_engine()
                self._sync_chips()
                self._sync_rail()
            except Exception as exc:
                self._mount_to_stage(NoticeLine("Slash error: %s" % exc))
            return

        if self._engine is None:
            self._begin_fixture_turn(text)
            return

        try:
            from hotfix_harness.onboarding import check_model_readiness, uses_runtime_llm_builder

            if uses_runtime_llm_builder(self._engine):
                readiness = check_model_readiness(self._engine, probe_local=False)
                if not readiness.get("ready", True):
                    self._mount_to_stage(RecoveryCard(readiness))
                    return
        except Exception:
            pass

        result = self._engine.submit(text)
        if isinstance(result, dict):
            if result.get("steered"):
                self._mount_to_stage(UserMessage("[Steer] " + text, turn_id=self._active_turn_id), turn_id=self._active_turn_id)
                self.notify("Steered active run")
            elif result.get("queued"):
                self._mount_to_stage(NoticeLine("Queued: " + text[:80]))
                self.notify("Queued behind active run")

    def retry_last_prompt(self):
        """Retry the most recent user prompt after connecting a model."""
        if self._last_prompt:
            self._submit_prompt(self._last_prompt)

    def retract_turn(self, turn_id):
        """Abort the active turn (if running), remove its widgets, and restore text to composer."""
        prompt_text = self._turn_prompts.get(turn_id, "")
        if self._engine is not None and self._engine.is_running():
            self._engine.abort()
        if self._replayer.running:
            self._replayer.stop()
        self._set_running(False)
        for w in self._turn_widgets.pop(turn_id, []):
            w.remove()
        if prompt_text:
            comp = self.query_one("#neo-composer", NeoComposer)
            comp.load_text(prompt_text)
            comp.move_cursor(comp.document.end)
            comp.focus()
            self.notify("Message retracted into composer")

    def _begin_fixture_turn(self, prompt, scenario_key=None):
        """Replay a deterministic fixture turn when running without a live engine."""
        text = str(prompt or "").strip()
        if not text:
            return
        if self._replayer.running:
            self._mount_to_stage(UserMessage("[Steer] " + text, turn_id=self._active_turn_id), turn_id=self._active_turn_id)
            return
        self._on_ui_event({"type": "user_message", "text": text, "stamp": local_hhmmss_cc()})
        if scenario_key is None:
            lower = text.lower()
            scenario_key = "question" if ("auth" in lower or "question" in lower or "config" in lower) else "retry"
        events = SCENARIO_QUESTION if scenario_key == "question" else SCENARIO_RETRY
        self._replayer.start(events, self._on_ui_event, self._on_script_finish)

    def _on_script_finish(self, cancelled):
        """Clear running state if fixture replay finishes or is cancelled."""
        if cancelled:
            self._set_running(False)

    def _on_ui_event(self, ev):
        """Render one normalized UI event dict from ``EngineBridge`` or fixture."""
        kind = ev["type"]
        pal = self._settings["palette"]
        den = self._settings["density"]
        mot = self._settings["motion"]

        if kind == "user_message":
            self._turn_counter += 1
            tid = self._turn_counter
            self._state["turns"] = tid
            self._active_turn_id = tid
            self._active_prose = None
            self._active_lanes = {}
            self._active_groups = {}
            self._active_codes = {}
            self._active_diffs = {}
            self._active_tools = {}
            self._turn_diffs = []
            self._turn_replies[tid] = ""
            self._turn_prompts[tid] = str(ev.get("text") or "")
            self._state["crew"] = []
            self._mount_to_stage(
                UserMessage(ev.get("text") or "", turn_id=tid, stamp=ev.get("stamp") or "", allow_retract=True),
                turn_id=tid,
            )
            self._set_running(True)
            self._log("turn", "Turn %d started" % tid)
            return

        tid = self._active_turn_id

        if kind == "tool_start":
            row = ToolRow(ev["id"], ev["name"], ev.get("detail") or "", palette_name=pal)
            self._active_tools[ev["id"]] = row
            self._mount_to_stage(row, turn_id=tid)
        elif kind == "tool_end":
            row = self._active_tools.pop(ev.get("id"), None)
            if row is not None:
                row.finish(ev.get("summary") or "", ok=True)
        elif kind == "tool_error":
            self._mount_to_stage(
                ToolRow(ev.get("name") or "tool", ev.get("name") or "tool", ev.get("error") or "failed", palette_name=pal),
                turn_id=tid,
            )
            for row in list(self._active_tools.values())[-1:]:
                row.finish(ev.get("error") or "failed", ok=False)
        elif kind == "parallel_open":
            hdr = ParallelHeader(ev["label"], palette_name=pal)
            self._active_groups[ev["group"]] = hdr
            self._mount_to_stage(hdr, turn_id=tid)
        elif kind == "lane_open":
            parent_id = ev.get("parent")
            parent_lane = self._active_lanes.get(parent_id) if parent_id else None
            depth = (parent_lane.depth + 1) if parent_lane is not None else 0
            lane = LaneCard(
                ev["id"],
                ev["role"],
                ev["label"],
                depth=depth,
                palette_name=pal,
                density=den,
                motion=mot,
                turn_id=tid,
            )
            self._active_lanes[ev["id"]] = lane
            self._mount_to_stage(lane, turn_id=tid)
            self._state["crew"].append(
                {"id": ev["id"], "role": ev["role"], "status": ev["label"], "done": False, "depth": depth}
            )
            self._sync_rail()
        elif kind == "lane_step":
            lane = self._active_lanes.get(ev["id"])
            if lane is not None:
                lane.add_step(ev["text"])
                self._scroll_bottom()
        elif kind == "lane_close":
            lane = self._active_lanes.get(ev["id"])
            if lane is not None:
                lane.close(summary=ev["summary"], duration=ev["duration"], actions=ev["actions"])
            for member in self._state["crew"]:
                if member["id"] == ev["id"]:
                    member["status"] = ev["summary"]
                    member["done"] = True
            self._sync_rail()
        elif kind == "parallel_fold":
            lanes = [self._active_lanes[lid] for lid in ev["ids"] if lid in self._active_lanes]
            hdr = self._active_groups.get(ev.get("group"))
            if lanes and den != "expanded":
                if hdr is not None:
                    hdr.display = False
                for lane in lanes:
                    lane.display = False
                self._mount_to_stage(CrewFoldStrip(lanes, turn_id=tid), turn_id=tid)
        elif kind == "prose_delta":
            chunk = ev.get("delta") or ev.get("text") or ""
            if self._active_prose is None:
                self._active_prose = ProseBlock(turn_id=tid)
                self._mount_to_stage(self._active_prose, turn_id=tid)
            self._active_prose.append_delta(chunk)
            self._turn_replies[tid] = self._turn_replies.get(tid, "") + chunk
            self._scroll_bottom()
        elif kind == "prose_end":
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
        elif kind == "code_open":
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            card = CodeBlockCard(ev["lang"], "", turn_id=tid)
            self._active_codes[ev["id"]] = card
            self._mount_to_stage(card, turn_id=tid)
        elif kind == "code_delta":
            card = self._active_codes.get(ev["id"])
            if card is not None:
                card.append_delta(ev["delta"])
                self._scroll_bottom()
        elif kind == "code_end":
            card = self._active_codes.get(ev["id"])
            if card is not None:
                card.finish()
        elif kind == "diff_open":
            diff_item = {"path": ev["path"], "added": ev["added"], "removed": ev["removed"], "hunks": []}
            self._turn_diffs.append(diff_item)
            card = DiffCard(ev["path"], ev["added"], ev["removed"], [], palette_name=pal, turn_id=tid)
            self._active_diffs[ev["id"]] = (card, diff_item)
            self._mount_to_stage(card, turn_id=tid)
        elif kind == "diff_line":
            pair = self._active_diffs.get(ev["id"])
            if pair is not None:
                card, diff_item = pair
                card.append_line(ev["line"])
                diff_item["hunks"].append(ev["line"])
                self._scroll_bottom()
        elif kind == "diff_end":
            pair = self._active_diffs.get(ev["id"])
            if pair is not None:
                pair[0].finish()
        elif kind == "file_changed":
            existing = next((f for f in self._state["files"] if f["path"] == ev["path"]), None)
            if existing is None:
                hunks = next((d["hunks"] for d in self._turn_diffs if d["path"] == ev["path"]), [])
                self._state["files"].append(
                    {"path": ev["path"], "added": ev["added"], "removed": ev["removed"], "hunks": list(hunks)}
                )
            else:
                existing["added"] = ev["added"]
                existing["removed"] = ev["removed"]
            self._sync_rail()
        elif kind == "usage":
            self._state["tokens_used"] = int(ev.get("context_used", self._state["tokens_used"]))
            if ev.get("context_limit"):
                self._state["tokens_limit"] = int(ev["context_limit"])
            turn_cost = float(ev.get("turn_cost", 0.0))
            if "session_cost" in ev:
                self._state["cost_total"] = float(ev["session_cost"])
            else:
                base = sum(self._state["cost_history"][:-1]) if self._state["cost_history"] else 0.0
                if len(self._state["cost_history"]) < tid:
                    self._state["cost_history"].append(turn_cost)
                elif self._state["cost_history"]:
                    self._state["cost_history"][-1] = turn_cost
                self._state["cost_total"] = base + turn_cost
            self._sync_chips()
            self._sync_rail()
        elif kind == "question":
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            req_id = ev.get("request_id")
            self._mount_to_stage(
                QuestionCard(
                    ev["prompt"],
                    ev["options"],
                    lambda ans, rid=req_id: self._on_question_answered(ans, rid),
                    turn_id=tid,
                ),
                turn_id=tid,
            )
        elif kind == "turn_end":
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            elif ev.get("reply") and not self._turn_replies.get(tid):
                pb = ProseBlock(turn_id=tid)
                self._mount_to_stage(pb, turn_id=tid)
                pb.append_delta(ev["reply"])
                pb.finish()
                self._turn_replies[tid] = ev["reply"]
            if ev.get("error"):
                self._mount_to_stage(NoticeLine("Error: " + str(ev["error"])), turn_id=tid)
            turn_cost = float(ev.get("turn_cost", 0.0))
            if turn_cost and (len(self._state["cost_history"]) < tid):
                self._state["cost_history"].append(turn_cost)
                self._state["cost_total"] = sum(self._state["cost_history"])
            self._undo_stack.append({"turn_id": tid, "files": list(self._turn_diffs)})
            self._set_running(False)
            for heat in self.query("#neo-heatline"):
                heat.finish_run(ok=bool(ev.get("ok", True)))
            self._mount_to_stage(
                TurnFooter(
                    status=ev["status"],
                    duration=ev["duration"],
                    turn_cost=turn_cost or (self._state["cost_history"][-1] if self._state["cost_history"] else 0.0),
                    session_cost=self._state["cost_total"],
                    trace_id=ev.get("trace_id") or "",
                    ok=bool(ev.get("ok", True)),
                    palette_name=pal,
                    turn_id=tid,
                ),
                turn_id=tid,
            )
            self._sync_chips()
            self._sync_rail()
            self._log("turn", "Turn %d finished (%s)" % (tid, ev["status"]))
        elif kind == "mode_changed":
            self._refresh_from_engine()
            self._sync_chips()
            self._sync_rail()
            spec = get_mode_spec(ev.get("mode") or self._state["mode"])
            self._mount_to_stage(NoticeLine("Mode: %s - %s" % (spec["label"], spec["summary"])))
        elif kind in ("model_changed", "thinking_level_changed", "workspace_changed"):
            self._refresh_from_engine()
            self._sync_chips()
            self._sync_rail()
        elif kind == "theme_changed":
            tname = str(ev.get("theme") or "").strip().lower()
            if tname in PALETTES:
                self._settings["palette"] = tname
                self._apply_settings()
        elif kind == "session_changed":
            self._refresh_from_engine()
            self._rebuild_history()
            self._sync_chips()
            self._sync_rail()
        elif kind == "harness_switch":
            self.exit()

    def _on_question_answered(self, answer, request_id=None):
        """Forward question/approval answer to ``SessionEngine`` or fixture."""
        self._mount_to_stage(UserMessage("Selected: " + answer, turn_id=self._active_turn_id), turn_id=self._active_turn_id)
        self._log("question", "Answered: " + answer)
        if self._engine is not None and hasattr(self._engine, "answer"):
            self._engine.answer(answer, request_id=request_id)
        else:
            self._replayer.resume()

    def copy_text_with_toast(self, text, toast_msg):
        """Copy ``text`` to clipboard and show a short confirmation toast."""
        self.copy_to_clipboard(str(text))
        self.notify(toast_msg)

    def copy_turn_reply(self, turn_id):
        """Copy the agent prose for ``turn_id``."""
        reply = self._turn_replies.get(turn_id, "").strip()
        if reply:
            self.copy_text_with_toast(reply, "Reply copied")
        else:
            self.notify("Nothing to copy for this turn")

    def copy_full_chat(self):
        """Copy the full conversation transcript (from ``engine.transcript_markdown()`` when live)."""
        if self._engine is not None and hasattr(self._engine, "transcript_markdown"):
            try:
                md = str(self._engine.transcript_markdown() or "").strip()
                if md:
                    self.copy_text_with_toast(md, "Full chat copied")
                    return
            except Exception:
                pass
        chunks = []
        for widget in self.query_one("#neo-stage", VerticalScroll).children:
            if isinstance(widget, UserMessage):
                chunks.append("YOU (%s):\n%s" % (widget._stamp, widget._text))
            elif isinstance(widget, ProseBlock):
                text = widget.plain_text().strip()
                if text:
                    chunks.append("AGENT:\n" + text)
        if not chunks:
            self.notify("Chat is empty")
            return
        self.copy_text_with_toast("\n\n".join(chunks), "Full chat copied")

    def quote_into_composer(self, text):
        """Insert a markdown blockquote of ``text`` into the composer."""
        lines = ["> " + line for line in str(text).splitlines()[:4]]
        comp = self.query_one("#neo-composer", NeoComposer)
        comp.insert("\n".join(lines) + "\n\n")
        comp.focus()

    def undo_turn(self, turn_id):
        """Remove a turn's widgets from the view."""
        for w in self._turn_widgets.pop(turn_id, []):
            w.remove()
        self.notify("Cleared turn %d from view" % turn_id)

    def undo_last_turn(self):
        """Undo the most recent turn from the rail button."""
        if self._undo_stack:
            last = self._undo_stack.pop()
            self.undo_turn(last["turn_id"])
        else:
            self.notify("Nothing to undo")

    def open_review_modal(self, initial_path=None):
        """Open the centered Review Changes modal."""
        self.push_screen(
            ReviewModal(
                self._state["files"],
                initial_path=initial_path,
                palette_name=self._settings["palette"],
                motion=self._settings["motion"],
            )
        )

    def open_mode_modal(self):
        """Open the keyboard-navigable Mode picker."""
        items = [
            {
                "id": m["id"],
                "label": ("%s  %s" % (m["label"], m["badge"])) if m.get("badge") else m["label"],
                "hint": m["hint"],
                "on_select": lambda item: self._set_mode(item["id"]),
            }
            for m in MODES
        ]
        self.push_screen(
            OptionPickerModal(
                "Select Mode",
                items,
                active_id=canonical_mode(self._state["mode"]),
                motion=self._settings["motion"],
            )
        )

    def action_cycle_mode(self):
        """Shift+Tab shortcut to cycle to the next interaction mode."""
        ids = [m["id"] for m in MODES]
        cur = canonical_mode(self._state["mode"])
        idx = ids.index(cur) if cur in ids else 0
        nxt = ids[(idx + 1) % len(ids)]
        self._set_mode(nxt)

    def open_model_modal(self):
        """Open the keyboard-navigable ``DataTable`` Model picker backed by ``engine.list_models()``."""
        catalog = []
        if self._engine is not None and hasattr(self._engine, "list_models"):
            try:
                catalog = list(self._engine.list_models() or [])
            except Exception:
                catalog = []
        rows = []
        for m in catalog:
            mid = str(m.get("id") or "")
            prov = str(m.get("provider") or "openrouter")
            cost = m.get("cost") or {}
            price = ("$%.2f" % float(cost["input"])) if cost.get("input") is not None else "-"
            ctx = ("%dk" % (int(m["contextWindow"]) // 1000)) if m.get("contextWindow") else "-"
            rows.append({"id": mid, "provider": prov, "cells": [mid, prov, price, ctx]})
        self.push_screen(
            TablePickerModal(
                "Select Model",
                ["Model", "Provider", "Input / M", "Context"],
                rows,
                active_id=self._state["model"],
                on_select=lambda row: self._set_model(row.get("provider") or "openrouter", row["id"]),
                add_label="+ Add New Model Connection",
                on_add=self.open_add_connection,
                motion=self._settings["motion"],
            )
        )

    def open_add_connection(self):
        """Launch the DeepSeek-first ModelChooser / Onboarding modal to add a connection."""
        self.push_screen(
            OnboardingScreen(
                self._settings,
                self._preview_palette,
                engine=self._engine,
                start_step="config",
                single_purpose=True,
            ),
            self._on_onboarding_done,
        )

    def open_think_modal(self):
        """Open the keyboard-navigable Thinking depth picker."""
        items = [
            {
                "id": t["id"],
                "label": t["label"],
                "hint": t["hint"],
                "on_select": lambda item: self._set_thinking(item["id"]),
            }
            for t in THINK_LEVELS
        ]
        self.push_screen(OptionPickerModal("Thinking Depth", items, active_id=self._state["thinking"], motion=self._settings["motion"]))

    def open_shortcuts_modal(self):
        """Open the static Shortcuts guide modal."""
        self.push_screen(ShortcutsModal(motion=self._settings["motion"]))

    def open_settings_modal(self):
        """Open the unified tabbed Settings modal."""
        def _on_update(key, value):
            self._settings[key] = value
            if key == "palette" and self._engine is not None and hasattr(self._engine, "set_theme"):
                try:
                    self._engine.set_theme(value, persist=True)
                except Exception:
                    pass
            self._apply_settings()
            self._log("settings", "Updated %s -> %s" % (key, value))

        def _after_settings(action):
            if action == "open_model":
                self.open_model_modal()
            elif action == "open_mode":
                self.open_mode_modal()
            elif action == "open_think":
                self.open_think_modal()
            elif action == "replay_onboarding":
                self.push_screen(
                    OnboardingScreen(self._settings, self._preview_palette, engine=self._engine),
                    self._on_onboarding_done,
                )

        self.push_screen(SettingsModal(self._state, self._settings, _on_update), _after_settings)

    def open_logs_modal(self):
        """Open the View Logs modal backed by ``engine.log_events()`` when live."""
        entries = list(self._logs)
        if self._engine is not None and hasattr(self._engine, "log_events"):
            try:
                for ev in self._engine.log_events(limit=150) or []:
                    entries.append(
                        {
                            "time": str(ev.get("local_time") or ev.get("timestamp") or ""),
                            "kind": str(ev.get("type") or "event"),
                            "message": str(ev.get("text") or ev.get("toolName") or ev.get("status") or "")[:140],
                        }
                    )
            except Exception:
                pass
        self.push_screen(LogsModal(entries, motion=self._settings["motion"]))

    def _set_mode(self, mode_id):
        """Persist mode change through ``self._engine`` when live."""
        if self._engine is not None and hasattr(self._engine, "set_mode"):
            self._state["mode"] = self._engine.set_mode(mode_id)
        else:
            self._state["mode"] = mode_id
        self._sync_chips()
        self._sync_rail()

    def _set_model(self, provider, model_id):
        """Persist model change through ``self._engine`` when live."""
        if self._engine is not None and hasattr(self._engine, "set_model"):
            try:
                self._engine.set_model(provider, model_id)
                self._refresh_from_engine()
            except Exception as exc:
                self.notify(str(exc), severity="error")
                return
        else:
            self._state["provider"] = provider
            self._state["model"] = model_id
        self._sync_chips()
        self._sync_rail()

    def _set_thinking(self, level):
        """Persist thinking level through ``self._engine`` when live."""
        if self._engine is not None and hasattr(self._engine, "set_thinking_level"):
            self._state["thinking"] = self._engine.set_thinking_level(level)
        else:
            self._state["thinking"] = level
        self._sync_chips()
        self._sync_rail()

    def action_open_model_modal(self):
        """Ctrl+P shortcut to open the model picker."""
        self.open_model_modal()

    def action_open_mode_modal(self):
        """Ctrl+M shortcut to open the mode picker."""
        self.open_mode_modal()

    def action_open_think_modal(self):
        """Ctrl+T shortcut to open the thinking picker."""
        self.open_think_modal()

    def action_open_shortcuts_modal(self):
        """Ctrl+K shortcut to open the shortcuts guide."""
        self.open_shortcuts_modal()

    def action_open_logs_modal(self):
        """Ctrl+L shortcut to open logs."""
        self.open_logs_modal()

    def action_open_settings_modal(self):
        """Ctrl+S shortcut to open settings."""
        self.open_settings_modal()

    def action_copy_full_chat(self):
        """Ctrl+Y shortcut to copy full chat."""
        self.copy_full_chat()

    def on_mouse_up(self, _event):
        """Check for highlighted text after mouse release and show the floating selection bar."""
        self.call_after_refresh(self._refresh_selection_bar)

    def _refresh_selection_bar(self):
        """Inspect Textual screen/composer selection and toggle ``#neo-selection-wrap``."""
        if not self.is_running or not getattr(self, "_screen_stack", None):
            return
        if isinstance(self.screen, ModalScreen):
            return
        selected = ""
        getter = getattr(self.screen, "get_selected_text", None)
        if callable(getter):
            selected = str(getter() or "")
        if not selected:
            for comp in self.query("#neo-composer"):
                selected = str(getattr(comp, "selected_text", "") or "")
                break
        if selected.strip():
            self.show_selection_bar(selected)

    def show_selection_bar(self, text):
        """Display the elevated selection action bar for ``text``."""
        clean = str(text or "")
        if not clean.strip():
            self.clear_selection()
            return
        self._selected_text = clean
        for lbl in self.query("#neo-selection-text"):
            lbl.update("Selected %d chars  %s  Ctrl+G quote" % (len(clean), GLYPHS["dot"]))
        for wrap in self.query("#neo-selection-wrap"):
            wrap.add_class("shown")

    def clear_selection(self):
        """Hide the selection bar and clear any active screen selection."""
        self._selected_text = ""
        for wrap in self.query("#neo-selection-wrap"):
            wrap.remove_class("shown")
        clearer = getattr(self.screen, "clear_selection", None)
        if callable(clearer):
            clearer()

    def action_quote_selection(self):
        """Ctrl+G shortcut to quote highlighted text into the composer."""
        if self._selected_text:
            self.quote_into_composer(self._selected_text)
            self.clear_selection()

    def action_jump_latest(self):
        """End shortcut to jump to the bottom of the transcript."""
        self._pinned = True
        for stage in self.query("#neo-stage"):
            stage.scroll_end(animate=False)

    def action_toggle_rail(self):
        """Toggle the left control rail (or slide-over when narrow)."""
        if self.screen.has_class("narrow"):
            self.screen.toggle_class("rail-slideover")
        else:
            self._settings["rail"] = "hidden" if self._settings["rail"] == "left" else "left"
            self._apply_settings()

    def action_quit_app(self):
        """Abort any active run and exit."""
        if self._engine is not None and self._engine.is_running():
            self._engine.abort()
        self.exit()

    def action_handle_escape(self):
        """Dismiss an open modal, or stop an active run."""
        if isinstance(self.screen, ModalScreen):
            self.screen.dismiss(None)
            return
        if self._engine is not None and self._engine.is_running():
            self._engine.abort()
            self._set_running(False)
            for heat in self.query("#neo-heatline"):
                heat.finish_run(ok=False)
            return
        if self._replayer.running:
            self._replayer.stop()
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            self._set_running(False)
            for heat in self.query("#neo-heatline"):
                heat.finish_run(ok=False)
            self._mount_to_stage(
                TurnFooter(
                    status="Stopped",
                    duration=1,
                    turn_cost=0.004,
                    session_cost=self._state["cost_total"],
                    trace_id="stopped-demo",
                    ok=False,
                    palette_name=self._settings["palette"],
                    turn_id=self._active_turn_id,
                ),
                turn_id=self._active_turn_id,
            )

    def on_neo_composer_submitted(self, event):
        """Send prompt when Enter is pressed in the composer."""
        comp = self.query_one("#neo-composer", NeoComposer)
        text = event.text.strip()
        if not text:
            return
        comp.record_sent(text)
        comp.clear()
        self._submit_prompt(text)

    def on_button_pressed(self, event):
        """Route header, selection bar, composer, and jump-to-latest clicks."""
        bid = event.button.id or ""
        mot = self._settings["motion"]
        if bid in ("neo-copy-chat-btn", "neo-logs-btn", "neo-shortcuts-btn", "neo-settings-btn", "neo-primary-btn"):
            flash_press(event.button, mot)

        if bid == "neo-rail-btn":
            self.action_toggle_rail()
        elif bid == "neo-copy-chat-btn":
            self.copy_full_chat()
        elif bid == "neo-logs-btn":
            self.open_logs_modal()
        elif bid == "neo-shortcuts-btn":
            self.open_shortcuts_modal()
        elif bid == "neo-settings-btn":
            self.open_settings_modal()
        elif bid == "neo-sel-copy":
            if self._selected_text:
                self.copy_text_with_toast(self._selected_text, "Selection copied")
                self.clear_selection()
        elif bid == "neo-sel-quote":
            self.action_quote_selection()
        elif bid == "neo-sel-clear":
            self.clear_selection()
        elif bid == "neo-mode-btn":
            self.open_mode_modal()
        elif bid == "neo-model-btn":
            self.open_model_modal()
        elif bid == "neo-think-btn":
            self.open_think_modal()
        elif bid == "neo-primary-btn":
            if (self._engine is not None and self._engine.is_running()) or self._replayer.running:
                self.action_handle_escape()
            else:
                comp = self.query_one("#neo-composer", NeoComposer)
                text = comp.text.strip()
                if text:
                    comp.record_sent(text)
                    comp.clear()
                    self._submit_prompt(text)
        elif bid == "neo-jump-latest":
            self.action_jump_latest()


def launch_neo_v5(engine):
    """Run the live Neo V5 interface bound to ``engine`` with ``TerminalInputGuard``."""
    with TerminalInputGuard():
        NeoV5App(engine=engine).run()


def _parse_args(argv):
    """Parse CLI flags for ``hotfix neo-v5 --shots``."""
    parser = argparse.ArgumentParser(prog="hotfix neo-v5", description="Live Neo V5 interface")
    parser.add_argument("--skip-onboarding", action="store_true")
    parser.add_argument("--palette", choices=list(PALETTES.keys()), default="crimson")
    parser.add_argument("--rail", choices=["left", "hidden"], default="left")
    parser.add_argument("--density", choices=["live", "folded", "expanded"], default="live")
    parser.add_argument("--motion", choices=["full", "subtle", "off"], default="full")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--scenario", choices=["retry", "question"], default=None)
    parser.add_argument("--shots", default=None, help="Render verification SVGs into directory and exit")
    return parser.parse_args(argv)


def _capture_shots(out_dir, settings):
    """Run headless SVG captures of key Neo V5 states into ``out_dir``."""
    import asyncio

    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)

    async def _run():
        app = NeoV5App(settings=settings, skip_onboarding=True, speed=8.0, start_scenario="retry")
        async with app.run_test(size=(144, 42)) as pilot:
            for _ in range(40):
                await pilot.pause(0.1)
                if list(app.query(TurnFooter)):
                    break
            app.save_screenshot(str(target / "01_desktop_transcript.svg"))
            app.open_settings_modal()
            await pilot.pause(0.2)
            app.save_screenshot(str(target / "02_settings_modal.svg"))
            app.action_handle_escape()
            await pilot.pause(0.1)

        app_onb = NeoV5App(settings=settings, skip_onboarding=False)
        async with app_onb.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.2)
            app_onb.save_screenshot(str(target / "03_onboarding_route.svg"))
            await pilot.click("#onb-choose-api")
            await pilot.pause(0.2)
            app_onb.save_screenshot(str(target / "04_model_chooser.svg"))
            app_onb.screen._step = "theme"
            app_onb.screen._render_step()
            await pilot.pause(0.2)
            app_onb.save_screenshot(str(target / "05_theme_page.svg"))

    asyncio.run(_run())


def main(argv=None):
    """CLI entrypoint for ``hotfix neo-v5 --shots`` or fixture mode."""
    args = _parse_args(argv or [])
    settings = {
        "palette": args.palette,
        "rail": args.rail,
        "density": args.density,
        "motion": args.motion,
    }
    if args.shots:
        _capture_shots(args.shots, settings)
        return 0
    with TerminalInputGuard():
        NeoV5App(
            settings=settings,
            skip_onboarding=args.skip_onboarding,
            speed=args.speed,
            start_scenario=args.scenario,
        ).run()
    return 0
