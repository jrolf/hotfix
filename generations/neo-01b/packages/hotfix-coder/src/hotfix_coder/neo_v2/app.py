"""Main Textual application and CLI entrypoint for ``hotfix neo-v2``."""

import argparse
from pathlib import Path

from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from hotfix_coder.neo_v2.kit import (
    HeatLine,
    LogsModal,
    NeoComposer,
    PickerModal,
    SettingsModal,
    flash_press,
)
from hotfix_coder.neo_v2.onboarding import EmptyState, OnboardingScreen, ReviewModal
from hotfix_coder.neo_v2.rail import NeoRail
from hotfix_coder.neo_v2.script import SCENARIO_QUESTION, SCENARIO_RETRY, ScriptReplayer
from hotfix_coder.neo_v2.tokens import (
    DEFAULT_SETTINGS,
    GLYPHS,
    MODELS,
    MODES,
    PALETTES,
    THINK_LEVELS,
    build_textual_theme,
    get_palette,
    palette_css_variables,
)
from hotfix_coder.neo_v2.transcript import (
    CodeBlockCard,
    CrewFoldStrip,
    DiffCard,
    LaneCard,
    ProseBlock,
    QuestionCard,
    TurnFooter,
    UserMessage,
    local_hhmmss_cc,
)


class NeoV2App(App):
    """Clickable Neo V2 prototype: soft charcoal, crimson red-orange, left rail, rounded cards."""

    CSS_PATH = "neo.tcss"

    BINDINGS = [
        Binding("ctrl+p", "open_model_modal", "Models", priority=True),
        Binding("ctrl+b", "toggle_rail", "Panel", priority=True),
        Binding("ctrl+q", "quit", "Quit", priority=True),
        Binding("escape", "handle_escape", "Stop / Close", priority=True),
    ]

    def __init__(self, settings=None, skip_onboarding=False, speed=1.0, start_scenario=None):
        self._settings = dict(DEFAULT_SETTINGS)
        if settings:
            self._settings.update(settings)
        super().__init__()
        self._skip_onboarding = bool(skip_onboarding)
        self._speed = float(speed)
        self._start_scenario = start_scenario
        self._replayer = ScriptReplayer(self, speed=self._speed)
        self._turn_counter = 0
        self._active_turn_id = 0
        self._active_prose = None
        self._active_lanes = {}
        self._turn_diffs = []
        self._turn_widgets = {}
        self._turn_replies = {}
        self._undo_stack = []
        self._pinned = True
        self._logs = [
            local_hhmmss_cc() + "  Session initialized (hotfix_coder.neo_v2)",
            local_hhmmss_cc() + "  Palette: " + self._settings["palette"] + "  Rail: " + self._settings["rail"],
        ]
        self._state = {
            "workspace": "hotfix",
            "branch": "main",
            "session_title": "retry-backoff",
            "model": "qwen/qwen4-35b-a3b",
            "mode": "Execute",
            "thinking": "medium",
            "tokens_used": 4200,
            "tokens_limit": 128000,
            "cost_total": 0.0,
            "cost_history": [0.004, 0.008, 0.012],
            "elapsed_total": 0,
            "crew": [],
            "files": [],
        }

    def get_css_variables(self):
        """Provide palette CSS variables before ``neo.tcss`` is parsed."""
        variables = super().get_css_variables()
        variables.update(palette_css_variables(self._settings["palette"]))
        return variables

    def compose(self):
        """Compose top bar, heat line, left rail + stage, and lean composer dock."""
        with Horizontal(id="neo-header"):
            yield Button(GLYPHS["panel"], id="neo-rail-btn")
            yield Static("", id="neo-mark")
            yield Button("hotfix (" + self._state["branch"] + ")", id="neo-workspace")
            yield Static("/", id="neo-sep")
            yield Button(self._state["session_title"] + " " + GLYPHS["caret"], id="neo-session-btn")
            yield Button(GLYPHS["gear"] + " Settings", id="neo-settings-btn", classes="neo-hdr-btn")
            yield Button(GLYPHS["logs"] + " View Logs", id="neo-logs-btn", classes="neo-hdr-btn")
            yield Button(GLYPHS["copy"] + " Copy Chat", id="neo-copy-chat-btn", classes="neo-hdr-btn")
        yield HeatLine(id="neo-heatline")
        with Horizontal(id="neo-body"):
            yield NeoRail(id="neo-rail")
            with Vertical(id="neo-stage-wrap"):
                with VerticalScroll(id="neo-stage"):
                    yield EmptyState(self._run_starter, self._load_recent)
                yield Button("Jump to latest " + GLYPHS["arrow_down"], id="neo-jump-latest")
        with Vertical(id="neo-dock"):
            with Vertical(id="neo-composer-box"):
                with Horizontal(id="neo-composer-main"):
                    yield NeoComposer(
                        "",
                        placeholder="Ask anything, / for commands, Enter to send...",
                        id="neo-composer",
                    )
                    yield Button("Send", id="neo-primary-btn")
                with Horizontal(id="neo-controls-inside"):
                    yield Button(self._state["mode"] + " " + GLYPHS["caret"], id="neo-mode-btn", classes="neo-chip-btn")
                    yield Button(self._state["model"] + " " + GLYPHS["caret"], id="neo-model-btn", classes="neo-chip-btn")
                    yield Button("Think: " + self._state["thinking"] + " " + GLYPHS["caret"], id="neo-think-btn", classes="neo-chip-btn")

    def on_mount(self):
        """Register themes, apply settings, sync rail, and launch onboarding or scenario."""
        for name in PALETTES:
            self.register_theme(build_textual_theme(name))
        self._apply_settings()
        self._sync_rail()
        self._sync_responsive()
        self.set_interval(0.25, self._check_scroll_pin)
        self.query_one("#neo-composer", NeoComposer).focus()

        if self._start_scenario:
            self._run_starter(self._start_scenario)
        elif not self._skip_onboarding:
            self.push_screen(OnboardingScreen(self._settings, self._preview_palette), self._on_onboarding_done)

    def _on_onboarding_done(self, result):
        """Apply chosen palette from onboarding and focus the composer."""
        if isinstance(result, dict) and result.get("palette"):
            self._settings["palette"] = result["palette"]
            self._apply_settings()
            self._log("Onboarding completed (" + result.get("route", "demo") + ")")
        self.query_one("#neo-composer", NeoComposer).focus()

    def _preview_palette(self, name):
        """Live-preview a palette during onboarding."""
        self._settings["palette"] = name
        self._apply_settings()

    def _log(self, msg):
        """Append a timestamped entry to the in-memory log list."""
        self._logs.append(local_hhmmss_cc() + "  " + msg)

    def _apply_settings(self):
        """Apply palette, rail visibility, density, and motion across all widgets."""
        pal_name = self._settings["palette"]
        pal = get_palette(pal_name)
        motion = self._settings["motion"]
        self.theme = "neov2-" + pal_name

        mark = Text()
        mark.append(GLYPHS["brand"] + " ", style="bold " + pal["heat"][0])
        mark.append("HOTFIX", style="bold " + pal["paper"])
        self.query_one("#neo-mark", Static).update(mark)

        self.query_one("#neo-heatline", HeatLine).configure(pal_name, motion)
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

    def _sync_chips(self):
        """Refresh mode, model, and thinking labels inside the composer."""
        for btn in self.query("#neo-mode-btn"):
            btn.label = self._state["mode"] + " " + GLYPHS["caret"]
        for btn in self.query("#neo-model-btn"):
            btn.label = self._state["model"] + " " + GLYPHS["caret"]
        for btn in self.query("#neo-think-btn"):
            btn.label = "Think: " + self._state["thinking"] + " " + GLYPHS["caret"]
        for btn in self.query("#neo-session-btn"):
            btn.label = self._state["session_title"] + " " + GLYPHS["caret"]

    def _sync_rail(self):
        """Refresh the left rail from ``self._state``."""
        for rail in self.query(NeoRail):
            rail.refresh_from_state(
                self._state, self._settings["palette"], self._settings["motion"]
            )

    def _sync_responsive(self):
        """Auto-hide the left rail below 120 columns."""
        if int(self.size.width or 120) < 120:
            self.screen.add_class("narrow")
        else:
            self.screen.remove_class("narrow")
            self.screen.remove_class("rail-slideover")

    def on_resize(self):
        """Update responsive rail layout when terminal width changes."""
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
            self.query_one("#neo-stage", VerticalScroll).scroll_end(animate=False)

    def _clear_empty_state(self):
        """Remove the empty-state card before mounting the first turn."""
        for empty in self.query("#neo-empty"):
            empty.remove()

    def _mount_to_stage(self, widget, turn_id=None):
        """Mount ``widget`` into ``#neo-stage`` and track it for undo if ``turn_id`` is set."""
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

    def _run_starter(self, key):
        """Run one of the scripted scenarios by key."""
        prompts = {
            "retry": "Fix the retry ceiling test and keep cancel polling responsive.",
            "question": "Wire the unknown-flag rule in config_loader.py.",
        }
        if key not in prompts:
            return
        self._begin_turn(prompts[key], scenario_key=key)

    def _load_recent(self, label):
        """Acknowledge selecting a canned recent session."""
        self._state["session_title"] = label.split()[0]
        self._sync_chips()
        self._sync_rail()
        self.notify("Loaded demo session: " + self._state["session_title"])
        self._log("Loaded session " + self._state["session_title"])

    def _begin_turn(self, prompt, scenario_key=None):
        """Mount a user message card and start replaying a scripted turn."""
        text = str(prompt or "").strip()
        if not text:
            return
        if self._replayer.running:
            self._mount_to_stage(UserMessage("[Steer] " + text, turn_id=self._active_turn_id), turn_id=self._active_turn_id)
            self._log("Steered active turn: " + text[:48])
            self.notify("Steered active run")
            return

        self._turn_counter += 1
        tid = self._turn_counter
        self._active_turn_id = tid
        self._active_prose = None
        self._active_lanes = {}
        self._turn_diffs = []
        self._turn_replies[tid] = ""
        self._state["crew"] = []

        self._mount_to_stage(UserMessage(text, turn_id=tid), turn_id=tid)
        self._set_running(True)
        self._log("Turn %d started: %s" % (tid, text[:48]))

        if scenario_key is None:
            lower = text.lower()
            scenario_key = "question" if ("auth" in lower or "middleware" in lower or "question" in lower or "config" in lower) else "retry"
        events = SCENARIO_QUESTION if scenario_key == "question" else SCENARIO_RETRY
        self._replayer.start(events, self._on_script_event, self._on_script_finish)

    def _on_script_finish(self, cancelled):
        """Ensure running state clears if replay finishes or is cancelled."""
        if cancelled:
            self._set_running(False)

    def _on_script_event(self, ev):
        """Handle one scripted event emitted by ``ScriptReplayer``."""
        kind = ev["type"]
        tid = self._active_turn_id
        pal = self._settings["palette"]
        den = self._settings["density"]
        mot = self._settings["motion"]

        if kind == "lane_open":
            lane = LaneCard(ev["id"], ev["role"], ev["label"], palette_name=pal, density=den, motion=mot, turn_id=tid)
            self._active_lanes[ev["id"]] = lane
            self._mount_to_stage(lane, turn_id=tid)
            self._state["crew"].append({"id": ev["id"], "role": ev["role"], "status": ev["label"], "done": False})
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
        elif kind == "fold_lanes":
            lanes = [self._active_lanes[lid] for lid in ev["ids"] if lid in self._active_lanes]
            if lanes and den != "expanded":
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
        elif kind == "code_block":
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            self._mount_to_stage(CodeBlockCard(ev["lang"], ev["code"], turn_id=tid), turn_id=tid)
        elif kind == "diff":
            diff_item = {"path": ev["path"], "added": ev["added"], "removed": ev["removed"], "hunks": ev["hunks"]}
            self._turn_diffs.append(diff_item)
            self._mount_to_stage(
                DiffCard(ev["path"], ev["added"], ev["removed"], ev["hunks"], palette_name=pal, turn_id=tid),
                turn_id=tid,
            )
        elif kind == "file_changed":
            existing = next((f for f in self._state["files"] if f["path"] == ev["path"]), None)
            if existing is None:
                self._state["files"].append(
                    {"path": ev["path"], "added": ev["added"], "removed": ev["removed"], "hunks": []}
                )
            else:
                existing["added"] = ev["added"]
                existing["removed"] = ev["removed"]
            self._sync_rail()
        elif kind == "usage":
            self._state["tokens_used"] = int(ev.get("context_used", self._state["tokens_used"]))
            self._state["cost_total"] = float(ev.get("session_cost", self._state["cost_total"]))
            self._state["cost_history"].append(float(ev.get("turn_cost", 0.0)))
            self._sync_rail()
        elif kind == "question":
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            self._mount_to_stage(
                QuestionCard(ev["prompt"], ev["options"], self._on_question_answered, turn_id=tid),
                turn_id=tid,
            )
        elif kind == "turn_end":
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            self._state["elapsed_total"] += int(ev.get("duration", 0))
            self._undo_stack.append({"turn_id": tid, "files": list(self._turn_diffs)})
            self._set_running(False)
            for heat in self.query("#neo-heatline"):
                heat.finish_run(ok=True)
            added = sum(f["added"] for f in self._state["files"])
            removed = sum(f["removed"] for f in self._state["files"])
            self._mount_to_stage(
                TurnFooter(
                    status=ev["status"],
                    duration=ev["duration"],
                    turn_cost=self._state["cost_history"][-1] if self._state["cost_history"] else 0.0,
                    session_cost=self._state["cost_total"],
                    trace_id=ev["trace_id"],
                    files_count=len(self._state["files"]),
                    added=added,
                    removed=removed,
                    tests_line=ev["tests_line"],
                    ok=True,
                    palette_name=pal,
                    turn_id=tid,
                ),
                turn_id=tid,
            )
            self._sync_rail()
            self._log("Turn %d finished (%s)" % (tid, ev["status"]))

    def _on_question_answered(self, answer):
        """Resume the question scenario after the user chooses an option."""
        self._mount_to_stage(UserMessage("Selected: " + answer, turn_id=self._active_turn_id), turn_id=self._active_turn_id)
        self._log("Question answered: " + answer)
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
        """Copy the full visible conversation transcript to the clipboard."""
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
        """Remove a turn's widgets and revert its simulated file changes."""
        widgets = self._turn_widgets.pop(turn_id, [])
        for w in widgets:
            w.remove()
        self._state["files"] = []
        self._sync_rail()
        self.notify("Reverted turn %d (demo)" % turn_id)
        self._log("Undid turn %d" % turn_id)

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
        """Open a centered left-aligned mode picker."""
        items = [
            {
                "id": m["id"],
                "label": m["label"],
                "hint": m["hint"],
                "active": self._state["mode"] == m["id"],
                "on_select": lambda item: self._set_state_field("mode", item["id"]),
            }
            for m in MODES
        ]
        self.push_screen(PickerModal("Select Mode", items, motion=self._settings["motion"]))

    def open_model_modal(self):
        """Open a centered filterable model picker."""
        items = [
            {
                "id": m["id"],
                "label": m["id"],
                "hint": m["tag"] + "  " + m["cost"],
                "active": self._state["model"] == m["id"],
                "on_select": lambda item: self._set_state_field("model", item["id"]),
            }
            for m in MODELS
        ]
        self.push_screen(PickerModal("Select Model", items, filterable=True, wide=True, motion=self._settings["motion"]))

    def open_think_modal(self):
        """Open a centered thinking-depth picker."""
        items = [
            {
                "id": lvl,
                "label": lvl.capitalize(),
                "active": self._state["thinking"] == lvl,
                "on_select": lambda item: self._set_state_field("thinking", item["id"]),
            }
            for lvl in THINK_LEVELS
        ]
        self.push_screen(PickerModal("Thinking Depth", items, motion=self._settings["motion"]))

    def open_settings_modal(self):
        """Open the unified tabbed Settings modal."""
        def _on_update(key, value):
            self._settings[key] = value
            self._apply_settings()
            self._log("Updated %s -> %s" % (key, value))

        def _after_settings(action):
            if action == "open_model":
                self.open_model_modal()
            elif action == "open_mode":
                self.open_mode_modal()
            elif action == "replay_onboarding":
                self.push_screen(OnboardingScreen(self._settings, self._preview_palette), self._on_onboarding_done)

        self.push_screen(SettingsModal(self._state, self._settings, _on_update), _after_settings)

    def open_logs_modal(self):
        """Open the centered View Logs modal."""
        self.push_screen(LogsModal(self._logs, motion=self._settings["motion"]))

    def _set_state_field(self, key, value):
        """Update ``self._state[key]`` and refresh chips and rail."""
        self._state[key] = value
        self._sync_chips()
        self._sync_rail()
        self._log("Set %s = %s" % (key, value))

    def action_open_model_modal(self):
        """Ctrl+P shortcut to open the model picker."""
        self.open_model_modal()

    def action_toggle_rail(self):
        """Toggle the left control rail (or slide-over when narrow)."""
        if self.screen.has_class("narrow"):
            self.screen.toggle_class("rail-slideover")
        else:
            self._settings["rail"] = "hidden" if self._settings["rail"] == "left" else "left"
            self._apply_settings()

    def action_handle_escape(self):
        """Dismiss an open modal, or stop an active run."""
        if isinstance(self.screen, ModalScreen):
            self.screen.dismiss(None)
            return
        if self._replayer.running:
            self._replayer.stop()
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            self._set_running(False)
            self.query_one("#neo-heatline", HeatLine).finish_run(ok=False)
            self._mount_to_stage(
                TurnFooter(
                    status="Stopped",
                    duration=1,
                    turn_cost=0.004,
                    session_cost=self._state["cost_total"],
                    trace_id="stopped-demo",
                    files_count=0,
                    added=0,
                    removed=0,
                    tests_line="cancelled by user",
                    ok=False,
                    palette_name=self._settings["palette"],
                    turn_id=self._active_turn_id,
                ),
                turn_id=self._active_turn_id,
            )
            self._log("Turn %d stopped by user" % self._active_turn_id)

    def on_neo_composer_submitted(self, event):
        """Send prompt when Enter is pressed in the composer."""
        comp = self.query_one("#neo-composer", NeoComposer)
        text = event.text.strip()
        if not text:
            return
        comp.clear()
        self._begin_turn(text)

    def on_button_pressed(self, event):
        """Route header, composer, and jump-to-latest clicks."""
        bid = event.button.id or ""
        mot = self._settings["motion"]
        if bid in ("neo-settings-btn", "neo-logs-btn", "neo-copy-chat-btn", "neo-primary-btn"):
            flash_press(event.button, mot)

        if bid == "neo-rail-btn":
            self.action_toggle_rail()
        elif bid == "neo-settings-btn":
            self.open_settings_modal()
        elif bid == "neo-logs-btn":
            self.open_logs_modal()
        elif bid == "neo-copy-chat-btn":
            self.copy_full_chat()
        elif bid == "neo-mode-btn":
            self.open_mode_modal()
        elif bid == "neo-model-btn":
            self.open_model_modal()
        elif bid == "neo-think-btn":
            self.open_think_modal()
        elif bid == "neo-primary-btn":
            if self._replayer.running:
                self.action_handle_escape()
            else:
                comp = self.query_one("#neo-composer", NeoComposer)
                text = comp.text.strip()
                if text:
                    comp.clear()
                    self._begin_turn(text)
        elif bid == "neo-jump-latest":
            self._pinned = True
            self.query_one("#neo-stage", VerticalScroll).scroll_end(animate=False)
        elif bid == "neo-session-btn":
            self.open_settings_modal()
        elif bid == "neo-workspace":
            self.notify("Workspace: " + self._state["workspace"] + " (" + self._state["branch"] + ")")


def _parse_args(argv):
    """Parse CLI flags for ``hotfix neo-v2``."""
    parser = argparse.ArgumentParser(prog="hotfix neo-v2", description="Clickable Neo V2 UI/UX prototype")
    parser.add_argument("--skip-onboarding", action="store_true", help="Jump straight to the workspace")
    parser.add_argument("--palette", choices=list(PALETTES.keys()), default="crimson")
    parser.add_argument("--rail", choices=["left", "hidden"], default="left")
    parser.add_argument("--density", choices=["live", "folded", "expanded"], default="live")
    parser.add_argument("--motion", choices=["full", "subtle", "off"], default="full")
    parser.add_argument("--speed", type=float, default=1.0, help="Replay speed multiplier")
    parser.add_argument("--scenario", choices=["retry", "question"], default=None, help="Auto-start a scenario")
    parser.add_argument("--shots", default=None, help="Render verification SVGs into directory and exit")
    return parser.parse_args(argv)


def _capture_shots(out_dir, settings):
    """Run headless SVG captures of key Neo V2 states into ``out_dir``."""
    import asyncio

    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)

    async def _run():
        app = NeoV2App(settings=settings, skip_onboarding=True, speed=8.0, start_scenario="retry")
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(1.8)
            app.save_screenshot(str(target / "01_desktop_transcript.svg"))
            app.open_settings_modal()
            await pilot.pause(0.2)
            app.save_screenshot(str(target / "02_settings_modal.svg"))
            app.action_handle_escape()
            await pilot.pause(0.1)
            app.open_model_modal()
            await pilot.pause(0.2)
            app.save_screenshot(str(target / "03_model_modal.svg"))
            app.action_handle_escape()
            await pilot.pause(0.1)

        app_onb = NeoV2App(settings=settings, skip_onboarding=False)
        async with app_onb.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.2)
            app_onb.save_screenshot(str(target / "04_onboarding.svg"))

    asyncio.run(_run())


def main(argv=None):
    """CLI entrypoint for ``hotfix neo-v2``."""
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
    app = NeoV2App(
        settings=settings,
        skip_onboarding=args.skip_onboarding,
        speed=args.speed,
        start_scenario=args.scenario,
    )
    app.run()
    return 0
