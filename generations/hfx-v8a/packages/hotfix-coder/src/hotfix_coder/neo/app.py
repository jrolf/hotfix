"""Neo Demo application shell, CLI entrypoint, and event wiring."""

import argparse
import os
import sys

from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.geometry import Region
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from hotfix_coder.neo.kit import DesignLabPopover, HeatLine, NeoComposer, NeoPopover, StatusShimmer, flash_press
from hotfix_coder.neo.onboarding import EmptyState, OnboardingScreen
from hotfix_coder.neo.rail import NeoRail
from hotfix_coder.neo.script import SCENARIO_RETRY, SCENARIOS, ScriptReplayer
from hotfix_coder.neo.tokens import (
    DEFAULT_VARIANT,
    GLYPHS,
    PALETTES,
    build_textual_theme,
    get_palette,
    palette_css_variables,
)
from hotfix_coder.neo.transcript import (
    CodeBlockCard,
    CrewFoldStrip,
    DiffCard,
    LaneCard,
    ProseBlock,
    QuestionCard,
    TurnReceipt,
    UserMessage,
)


CANNED_MODELS = [
    {"id": "deepseek-v4.1-flash", "label": "DeepSeek V4.1 Flash", "hint": "$0.14/M  128k"},
    {"id": "qwen4-35b-a3b", "label": "Qwen 4 35B-A3B", "hint": "$0.12/M  128k"},
    {"id": "claude-sonnet-5.5", "label": "Claude Sonnet 5.5", "hint": "$3.00/M  200k"},
    {"id": "gpt-6.3-astra", "label": "GPT-6.3 Astra", "hint": "$2.50/M  256k"},
    {"id": "local-mlx", "label": "Local MLX (qwen4-35b)", "hint": "$0.00/M   64k"},
]

MODES = [
    {"id": "agent", "label": "Agent", "hint": "edits & tools"},
    {"id": "plan", "label": "Plan", "hint": "read-only"},
    {"id": "auto", "label": "Auto", "hint": "low-friction"},
    {"id": "ask", "label": "Ask", "hint": "confirm edits"},
]

THINK_LEVELS = [
    {"id": "off", "label": "off", "hint": "fastest"},
    {"id": "low", "label": "low", "hint": "light"},
    {"id": "medium", "label": "medium", "hint": "balanced"},
    {"id": "high", "label": "high", "hint": "deep"},
]


class NeoDemoApp(App):
    """Standalone clickable prototype of the Hotfix Coder Neo interface."""

    CSS_PATH = "neo.tcss"
    ENABLE_COMMAND_PALETTE = False

    BINDINGS = [
        Binding("escape", "handle_escape", "Stop / Close", priority=True),
        Binding("ctrl+p", "open_model_menu", "Model", priority=True),
        Binding("shift+tab", "open_mode_menu", "Mode", priority=True),
        Binding("ctrl+b", "toggle_rail", "Toggle Rail", priority=True),
        Binding("f1", "open_menu", "Menu", priority=True),
        Binding("f2", "open_lab", "Design Lab", priority=True),
        Binding("ctrl+q", "quit", "Quit", priority=True),
    ]

    def __init__(self, skip_onboarding=False, palette="ember", speed=1.0, variants=None):
        self._variant = dict(DEFAULT_VARIANT)
        if palette in PALETTES:
            self._variant["palette"] = palette
        if isinstance(variants, dict):
            for k, v in variants.items():
                if v is not None and k in self._variant:
                    self._variant[k] = v
        super().__init__()
        self._skip_onboarding = bool(skip_onboarding)
        self._speed = max(float(speed or 1.0), 0.1)
        self._replayer = ScriptReplayer(self, speed=self._speed)
        self._follow = True
        self._turn_id = 0
        self._scenario_idx = 0
        self._active_prose = None
        self._lanes = {}
        self._turn_lanes = []
        self._turn_snapshots = {}
        self._demo = {
            "workspace": "hotfix-harness",
            "branch": "main",
            "session_title": "New session",
            "model": "DeepSeek V4.1 Flash",
            "mode": "agent",
            "thinking": "medium",
            "context_used": 0,
            "context_limit": 128000,
            "turn_cost": 0.0,
            "session_cost": 0.0,
            "cost_history": [0.0],
            "crew": [],
            "changes": [],
            "hunks": {
                "test_retry.py": [
                    ("41", "+", "def test_cancel_polls_promptly():"),
                    ("42", "+", "    ev = threading.Event()"),
                    ("43", "+", "    assert wait_with_cancel(ev) < 1.0"),
                ],
                "config_loader.py": [
                    ("18", "-", "    warn_unknown(flag)"),
                    ("18", "+", "    raise ConfigError('unknown flag: %s' % flag)"),
                ],
            },
            "running": False,
            "focus_mode": False,
        }

    def get_css_variables(self):
        """Inject the active palette's ``$neo-*`` variables before CSS parses."""
        variables = super().get_css_variables()
        variables.update(palette_css_variables(self._variant["palette"]))
        return variables

    def compose(self):
        """Compose the four-zone layout: header, heat line, stage + rail, and dock."""
        with Horizontal(id="neo-header"):
            yield Static("", id="neo-mark")
            yield Button(self._demo["workspace"], id="neo-workspace")
            yield Static(" " + GLYPHS["chevron"] + " ", id="neo-sep")
            yield Button(self._demo["session_title"], id="neo-session-btn")
            with Horizontal(id="neo-nav-bar"):
                for name in ("Session", "Model", "View", "Tools", "Help"):
                    yield Button(name, id="neo-nav-" + name.lower(), classes="neo-nav-item")
            yield Static("DEMO", id="neo-demo-badge")
            yield Button(GLYPHS["menu"] + " Menu", id="neo-menu-btn", classes="neo-hdr-btn")
            yield Button("Lab", id="neo-lab-btn", classes="neo-hdr-btn")
            yield Button(GLYPHS["rail_toggle"], id="neo-rail-btn", classes="neo-hdr-btn")
        yield HeatLine(id="neo-heatline")
        with Horizontal(id="neo-body"):
            with Vertical(id="neo-stage-wrap"):
                yield VerticalScroll(id="neo-stage")
                yield Button(GLYPHS["down"] + " Jump to latest", id="neo-jump-latest")
            with VerticalScroll(id="neo-rail"):
                yield NeoRail(id="neo-rail-inner")
        with Vertical(id="neo-dock"):
            with Vertical(id="neo-composer-box"):
                with Horizontal(id="neo-composer-main"):
                    yield NeoComposer(id="neo-composer")
                    yield Button("Send", id="neo-primary-btn")
                with Horizontal(id="neo-controls-inside"):
                    yield Button("Agent " + GLYPHS["caret"], id="neo-mode-btn", classes="neo-chip-btn")
                    yield Button("Think: med " + GLYPHS["caret"], id="neo-think-btn", classes="neo-chip-btn")
                    yield Button("+", id="neo-attach-btn", classes="neo-chip-btn")
            with Horizontal(id="neo-controls-strip"):
                yield Button("Agent " + GLYPHS["caret"], id="neo-mode-strip", classes="neo-chip-btn")
                yield Button("Think: med " + GLYPHS["caret"], id="neo-think-strip", classes="neo-chip-btn")
                yield Button("+", id="neo-attach-strip", classes="neo-chip-btn")
            yield StatusShimmer("Ready - type a prompt and press Enter or click Send.", id="neo-status-line")

    def on_mount(self):
        """Register themes, apply the starting variant, mount empty state, and run onboarding."""
        for name in PALETTES:
            self.register_theme(build_textual_theme(name))
        self._apply_variant()
        self._apply_responsive_rail()
        self.query_one("#neo-stage", VerticalScroll).mount(EmptyState(id="neo-empty"))
        composer = self.query_one("#neo-composer", NeoComposer)
        composer.placeholder = "Describe what to build, fix, or understand..."
        composer.focus()
        if not self._skip_onboarding:
            self.open_onboarding()

    def on_resize(self):
        """Auto-hide the rail below 120 columns."""
        self._apply_responsive_rail()

    def _apply_responsive_rail(self):
        """Toggle the ``narrow`` screen class when terminal width is under 120."""
        width = int(self.size.width or 120)
        if width < 120:
            self.screen.add_class("narrow")
        else:
            self.screen.remove_class("narrow")
            self.screen.remove("rail-slideover") if False else self.screen.remove_class("rail-slideover")

    def _apply_variant(self):
        """Sync theme, screen classes, mark, and heat line from ``self._variant``."""
        pal_name = self._variant["palette"]
        self.theme = "neo-" + pal_name
        scr = self.screen
        for cls in ("nav-bar", "rail-left", "rail-hidden", "controls-strip", "focus-mode"):
            scr.remove_class(cls)
        if self._variant["nav"] == "bar":
            scr.add_class("nav-bar")
        body = self.query_one("#neo-body", Horizontal)
        stage_wrap = self.query_one("#neo-stage-wrap", Vertical)
        rail = self.query_one("#neo-rail", VerticalScroll)
        if self._variant["rail"] == "left":
            scr.add_class("rail-left")
            body.move_child(rail, before=stage_wrap)
        else:
            body.move_child(stage_wrap, before=rail)
            if self._variant["rail"] == "hidden":
                scr.add_class("rail-hidden")
        if self._variant["controls"] == "strip":
            scr.add_class("controls-strip")
        if self._demo["focus_mode"]:
            scr.add_class("focus-mode")
        self._paint_mark()
        self.query_one("#neo-heatline", HeatLine).configure(pal_name, self._variant["motion"])
        self._restyle_transcript()
        self._refresh_rail()
        self._set_tooltips()

    def _restyle_transcript(self):
        """Refresh Rich-rendered transcript items when palette or density changes."""
        pal_name = self._variant["palette"]
        density = self._variant["density"]
        for lane in self.query(LaneCard):
            lane.set_density(density, pal_name)
        for card in self.query(DiffCard):
            card.restyle(pal_name)
        for rec in self.query(TurnReceipt):
            rec.restyle(pal_name)

    def _paint_mark(self):
        """Render the drawn flame or emoji mark into ``#neo-mark``."""
        pal = get_palette(self._variant["palette"])
        mark = Text(no_wrap=True)
        if self._variant["mark"] == "emoji":
            mark.append(GLYPHS["mark_emoji"] + " ", style="bold")
        else:
            mark.append(GLYPHS["mark_top"] + " ", style="bold " + pal["heat"][0])
        mark.append("HOTFIX", style="bold " + pal["paper"])
        self.query_one("#neo-mark", Static).update(mark)

    def _set_tooltips(self):
        """Attach shortcut-teaching tooltips to interactive header and dock controls."""
        tips = {
            "#neo-menu-btn": "Main menu (F1)",
            "#neo-lab-btn": "Design Lab variants (F2)",
            "#neo-rail-btn": "Toggle side rail (Ctrl+B)",
            "#neo-primary-btn": "Send prompt (Enter) or Stop (Esc)",
            "#neo-mode-btn": "Switch agent mode (Shift+Tab)",
            "#neo-think-btn": "Switch thinking level",
            "#neo-attach-btn": "Attach context (demo)",
        }
        for sel, text in tips.items():
            try:
                self.query_one(sel).tooltip = text
            except Exception:
                pass

    # ------------------------------------------------------------------ turns & replay

    def _scroll_to_tail(self):
        """Scroll the stage to the bottom when follow-the-tail is active."""
        if not self._follow:
            return
        stage = self.query_one("#neo-stage", VerticalScroll)
        stage.scroll_end(animate=False)

    def on_neo_composer_submitted(self, event):
        """Handle Enter in the composer."""
        self.submit_prompt(event.text)

    def submit_prompt(self, raw_text):
        """Start a new canned turn or steer the active turn."""
        text = str(raw_text or "").strip()
        if not text:
            if not self._demo["running"]:
                text = "Fix the flaky retry test"
            else:
                return
        composer = self.query_one("#neo-composer", NeoComposer)
        composer.text = ""
        stage = self.query_one("#neo-stage", VerticalScroll)
        for empty in self.query("#neo-empty"):
            empty.remove()
        if self._demo["running"]:
            stage.mount(UserMessage(text, turn_id=self._turn_id))
            self._scroll_to_tail()
            self.notify("Steering the current turn", timeout=2.0)
            return
        self._turn_id += 1
        self._turn_snapshots[self._turn_id] = {
            "changes": list(self._demo["changes"]),
            "session_cost": self._demo["session_cost"],
            "context_used": self._demo["context_used"],
            "cost_history": list(self._demo["cost_history"]),
        }
        self._demo["running"] = True
        self._demo["turn_cost"] = 0.0
        self._demo["crew"] = []
        if self._demo["session_title"] == "New session":
            self._demo["session_title"] = text[:36]
            self.query_one("#neo-session-btn", Button).label = self._demo["session_title"]
        self._lanes = {}
        self._turn_lanes = []
        self._active_prose = None
        self._follow = True
        self.query_one("#neo-jump-latest", Button).remove_class("shown")
        stage.mount(UserMessage(text, turn_id=self._turn_id))
        self._scroll_to_tail()
        self._set_running_chrome(True)
        scenario = SCENARIOS[self._scenario_idx % len(SCENARIOS)]
        self._scenario_idx += 1
        self._replayer.start(scenario, self._on_replay_event, self._on_replay_finish)

    def _set_running_chrome(self, running):
        """Switch composer border, primary button, and heat line between idle and running."""
        box = self.query_one("#neo-composer-box", Vertical)
        btn = self.query_one("#neo-primary-btn", Button)
        heat = self.query_one("#neo-heatline", HeatLine)
        if running:
            box.add_class("running")
            btn.label = GLYPHS["stop"] + " Stop"
            btn.add_class("stop")
            heat.start_run()
            self.query_one("#neo-status-line", StatusShimmer).set_status(
                "Working - type to steer or press Esc to stop.",
                running=True,
                motion=self._variant["motion"],
                palette_name=self._variant["palette"],
            )
        else:
            box.remove_class("running")
            btn.label = "Send"
            btn.remove_class("stop")
            self.query_one("#neo-status-line", StatusShimmer).set_status(
                "Ready - type a prompt and press Enter or click Send.",
                running=False,
                motion=self._variant["motion"],
                palette_name=self._variant["palette"],
            )

    def _on_replay_event(self, ev):
        """Apply one canned event to the transcript and demo state."""
        etype = ev.get("type")
        stage = self.query_one("#neo-stage", VerticalScroll)
        pal_name = self._variant["palette"]
        density = self._variant["density"]
        motion = self._variant["motion"]
        if etype == "lane_open":
            self._finish_active_prose()
            lane = LaneCard(
                ev["id"],
                ev["role"],
                ev["label"],
                palette_name=pal_name,
                density=density,
                motion=motion,
                turn_id=self._turn_id,
            )
            self._lanes[ev["id"]] = lane
            self._turn_lanes.append(lane)
            stage.mount(lane)
            self._demo["crew"].append({"id": ev["id"], "role": ev["role"], "status": "live", "duration": 0})
            self.query_one("#neo-status-line", StatusShimmer).set_status(
                "%s is %s" % (ev["role"].capitalize(), ev["label"].lower()),
                running=True,
                motion=self._variant["motion"],
                palette_name=self._variant["palette"],
            )
        elif etype == "lane_step":
            lane = self._lanes.get(ev["id"])
            if lane is not None:
                lane.add_step(ev["text"])
        elif etype == "lane_close":
            lane = self._lanes.get(ev["id"])
            if lane is not None:
                lane.close(summary=ev.get("summary"), duration=ev.get("duration"), actions=ev.get("actions"))
            for row in self._demo["crew"]:
                if row["id"] == ev["id"]:
                    row["status"] = "done"
                    row["duration"] = int(ev.get("duration") or 0)
        elif etype == "prose_delta":
            if self._active_prose is None:
                self._active_prose = ProseBlock(turn_id=self._turn_id)
                stage.mount(self._active_prose)
            self._active_prose.append_delta(ev.get("delta") or "")
        elif etype == "diff":
            self._finish_active_prose()
            self._demo["hunks"][ev["path"]] = ev["hunks"]
            stage.mount(
                DiffCard(
                    ev["path"],
                    ev["added"],
                    ev["removed"],
                    ev["hunks"],
                    palette_name=pal_name,
                    turn_id=self._turn_id,
                )
            )
        elif etype == "code_block":
            self._finish_active_prose()
            stage.mount(CodeBlockCard(ev.get("lang") or "text", ev.get("code") or "", turn_id=self._turn_id))
        elif etype == "file_changed":
            self._record_file_change(ev["path"], ev["added"], ev["removed"])
        elif etype == "usage":
            self._demo["turn_cost"] = float(ev.get("turn_cost") or 0.0)
            self._demo["session_cost"] = float(ev.get("session_cost") or 0.0)
            self._demo["context_used"] = int(ev.get("context_used") or 0)
        elif etype == "question":
            self._finish_active_prose()
            card = QuestionCard(
                ev["prompt"],
                ev["options"],
                on_answer=self._on_question_answered,
                turn_id=self._turn_id,
            )
            stage.mount(card)
            self.query_one("#neo-status-line", StatusShimmer).set_status(
                "Waiting for your choice...",
                running=False,
                motion=self._variant["motion"],
                palette_name=self._variant["palette"],
            )
        elif etype == "turn_end":
            self._emit_receipt(ev, stopped=False)
        self._refresh_rail()
        self._scroll_to_tail()

    def _on_question_answered(self, answer):
        """Record the user's answer and resume the paused scenario."""
        stage = self.query_one("#neo-stage", VerticalScroll)
        stage.mount(UserMessage(answer, turn_id=self._turn_id))
        self._scroll_to_tail()
        self._replayer.resume()

    def _finish_active_prose(self):
        """Close the streaming prose block if one is open."""
        if self._active_prose is not None:
            self._active_prose.finish()
            self._active_prose = None

    def _record_file_change(self, path, added, removed):
        """Update the changed-files list in demo state."""
        for item in self._demo["changes"]:
            if item["path"] == path:
                item["added"] += int(added)
                item["removed"] += int(removed)
                return
        self._demo["changes"].append({"path": path, "added": int(added), "removed": int(removed)})

    def _emit_receipt(self, ev, stopped=False):
        """Fold finished lanes when appropriate and mount the turn receipt."""
        self._finish_active_prose()
        if self._variant["density"] == "live" and len(self._turn_lanes) >= 2:
            if all(lane.closed for lane in self._turn_lanes):
                stage = self.query_one("#neo-stage", VerticalScroll)
                strip = CrewFoldStrip(self._turn_lanes, turn_id=self._turn_id)
                for lane in self._turn_lanes:
                    lane.display = False
                stage.mount(strip, after=self._turn_lanes[-1])
        total_add = sum(item["added"] for item in self._demo["changes"])
        total_del = sum(item["removed"] for item in self._demo["changes"])
        receipt = TurnReceipt(
            status="Stopped" if stopped else (ev.get("status") or "Done"),
            duration=int(ev.get("duration") or 0),
            cost=self._demo["turn_cost"],
            trace_id=ev.get("trace_id") or "9xM4k2Lp0aQ7",
            files_count=len(self._demo["changes"]),
            added=total_add,
            removed=total_del,
            tests_line=ev.get("tests_line") or "partial work preserved",
            ok=not stopped,
            palette_name=self._variant["palette"],
            turn_id=self._turn_id,
        )
        self.query_one("#neo-stage", VerticalScroll).mount(receipt)

    def _on_replay_finish(self, stopped):
        """Finalize running state and flash the heat line."""
        self._demo["running"] = False
        self._set_running_chrome(False)
        self.query_one("#neo-heatline", HeatLine).finish_run(ok=not stopped)
        if stopped:
            for lane in self._turn_lanes:
                if not lane.closed:
                    lane.close(summary=lane.label + " (stopped)", duration=max(lane.elapsed, 1))
            self._emit_receipt({"duration": 2, "tests_line": "stopped by user"}, stopped=True)
        self._demo["cost_history"].append(self._demo["turn_cost"])
        self._refresh_rail()
        self._scroll_to_tail()

    def _refresh_rail(self):
        """Sync the six HUD sections from current demo state."""
        for rail in self.query(NeoRail):
            rail.refresh_from_state(self._demo, self._variant)

    # ------------------------------------------------------------------ actions

    def copy_text_with_toast(self, text, message):
        """Copy ``text`` via Textual's clipboard and show a short toast."""
        self.copy_to_clipboard(str(text or ""))
        self.notify(message, timeout=2.0)

    def quote_into_composer(self, text):
        """Quote ``text`` into the composer and focus it."""
        quoted = "> " + str(text or "").strip().replace("\n", "\n> ") + "\n\n"
        composer = self.query_one("#neo-composer", NeoComposer)
        composer.text = quoted + composer.text
        composer.focus()

    def copy_turn_reply(self, turn_id):
        """Copy all agent prose from ``turn_id``."""
        parts = [
            block.plain_text()
            for block in self.query(ProseBlock)
            if block.turn_id == turn_id and block.plain_text().strip()
        ]
        self.copy_text_with_toast("\n\n".join(parts) or "(no prose)", "Reply copied")

    def undo_turn(self, turn_id):
        """Remove widgets from ``turn_id`` and restore the pre-turn snapshot."""
        if self._demo["running"]:
            self.notify("Stop the active turn before undoing.", timeout=2.0)
            return
        for widget in list(self.query_one("#neo-stage", VerticalScroll).children):
            if getattr(widget, "turn_id", None) == turn_id:
                widget.remove()
        snap = self._turn_snapshots.pop(turn_id, None)
        if snap is not None:
            self._demo["changes"] = list(snap["changes"])
            self._demo["session_cost"] = snap["session_cost"]
            self._demo["context_used"] = snap["context_used"]
            self._demo["cost_history"] = list(snap["cost_history"])
        self._refresh_rail()
        self.notify("Turn undone", timeout=2.0)

    def open_review_screen(self, path=None):
        """Open the full-height diff review screen for changed files."""
        self.push_screen(
            ReviewScreen(
                changes=self._demo["changes"],
                hunks=self._demo["hunks"],
                palette_name=self._variant["palette"],
                initial_path=path,
            )
        )

    def action_toggle_rail(self):
        """Toggle the side rail, or open it as a slide-over on narrow terminals."""
        if self.screen.has_class("narrow"):
            self.screen.toggle_class("rail-slideover")
            return
        self._variant["rail"] = "hidden" if self._variant["rail"] != "hidden" else "right"
        self._apply_variant()

    def action_handle_escape(self):
        """Close the top modal/popover, or stop an active replay."""
        if isinstance(self.screen, ModalScreen):
            self.screen.dismiss(None)
            return
        if self._demo["running"]:
            self._replayer.stop()

    def action_open_menu(self, group_filter=None):
        """Open the grouped, searchable Main Menu popover."""
        anchor = self.query_one("#neo-menu-btn").region if self._variant["nav"] == "menu" else None
        if group_filter:
            try:
                anchor = self.query_one("#neo-nav-" + group_filter).region
            except Exception:
                pass
        motion = self._variant["motion"]
        not_wired = lambda _item: self.notify("Not wired in the demo", timeout=2.0)

        def _set_palette(item):
            order = list(PALETTES.keys())
            cur = self._variant["palette"]
            nxt = order[(order.index(cur) + 1) % len(order)]
            self._variant["palette"] = nxt
            self._apply_variant()
            self.notify("Palette: %s" % PALETTES[nxt]["label"], timeout=2.0)

        def _set_density(_item):
            order = ("live", "folded", "expanded")
            cur = self._variant["density"]
            nxt = order[(order.index(cur) + 1) % len(order)]
            self._variant["density"] = nxt
            self._apply_variant()
            self.notify("Density: %s" % nxt, timeout=2.0)

        def _toggle_focus(_item):
            self._demo["focus_mode"] = not self._demo["focus_mode"]
            self._apply_variant()

        all_items = [
            {"group": "Session"},
            {"id": "new", "label": "New session", "hint": "", "on_select": lambda _i: self.reset_session()},
            {"id": "resume", "label": "Resume session", "hint": "", "on_select": not_wired},
            {"id": "export", "label": "Export chat", "hint": "", "on_select": not_wired},
            {"group": "Model"},
            {"id": "model", "label": "Switch model", "hint": "Ctrl+P", "on_select": lambda _i: self.action_open_model_menu()},
            {"id": "mode", "label": "Switch mode", "hint": "Shift+Tab", "on_select": lambda _i: self.action_open_mode_menu()},
            {"group": "View"},
            {"id": "theme", "label": "Cycle palette (%s)" % self._variant["palette"], "hint": "", "on_select": _set_palette},
            {"id": "rail", "label": "Toggle side rail", "hint": "Ctrl+B", "on_select": lambda _i: self.action_toggle_rail()},
            {"id": "focus", "label": "Focus view", "hint": "", "active": self._demo["focus_mode"], "on_select": _toggle_focus},
            {"id": "density", "label": "Cycle density (%s)" % self._variant["density"], "hint": "", "on_select": _set_density},
            {"group": "Tools"},
            {"id": "logs", "label": "View logs", "hint": "", "on_select": not_wired},
            {"id": "copychat", "label": "Copy chat", "hint": "", "on_select": not_wired},
            {"group": "Setup"},
            {"id": "keys", "label": "Manage API keys", "hint": "", "on_select": not_wired},
            {"id": "onboard", "label": "Replay onboarding", "hint": "", "on_select": lambda _i: self.open_onboarding()},
            {"group": "Help"},
            {"id": "shortcuts", "label": "Keyboard shortcuts", "hint": "", "on_select": lambda _i: self.open_shortcuts_menu()},
            {"id": "lab", "label": "Design Lab", "hint": "F2", "on_select": lambda _i: self.action_open_lab()},
            {"id": "quit", "label": "Quit", "hint": "Ctrl+Q", "on_select": lambda _i: self.exit()},
        ]
        if group_filter:
            filtered = []
            keep = False
            for row in all_items:
                if "group" in row:
                    keep = row["group"].lower() == group_filter.lower()
                elif keep:
                    filtered.append(row)
            items = filtered
            filterable = False
        else:
            items = all_items
            filterable = True
        self.push_screen(NeoPopover(items, anchor_region=anchor, filterable=filterable, width=42, motion=motion))

    def action_open_model_menu(self, anchor=None):
        """Open the filterable model picker popover."""
        if anchor is None:
            try:
                anchor = self.query_one("#rail-model-btn").region
            except Exception:
                anchor = None

        def _pick(item):
            self._demo["model"] = item["label"]
            self._refresh_rail()
            self.notify("Model: %s" % item["label"], timeout=2.0)

        items = [
            {
                "id": m["id"],
                "label": m["label"],
                "hint": m["hint"],
                "active": m["label"] == self._demo["model"],
                "on_select": _pick,
            }
            for m in CANNED_MODELS
        ]
        self.push_screen(NeoPopover(items, anchor_region=anchor, filterable=True, title="Model", width=46, motion=self._variant["motion"]))

    def action_open_mode_menu(self, anchor=None):
        """Open the anchored mode selector popover."""
        if anchor is None:
            sel = "#neo-mode-strip" if self._variant["controls"] == "strip" else "#neo-mode-btn"
            try:
                anchor = self.query_one(sel).region
            except Exception:
                anchor = None

        def _pick(item):
            self._demo["mode"] = item["id"]
            label = "%s %s" % (item["label"], GLYPHS["caret"])
            for btn_id in ("#neo-mode-btn", "#neo-mode-strip"):
                self.query_one(btn_id, Button).label = label
            self.notify("Mode: %s" % item["label"], timeout=2.0)

        items = [
            {
                "id": m["id"],
                "label": m["label"],
                "hint": m["hint"],
                "active": m["id"] == self._demo["mode"],
                "on_select": _pick,
            }
            for m in MODES
        ]
        self.push_screen(NeoPopover(items, anchor_region=anchor, width=32, motion=self._variant["motion"]))

    def open_think_menu(self, anchor=None):
        """Open the anchored thinking-level popover."""
        def _pick(item):
            self._demo["thinking"] = item["id"]
            short = "med" if item["id"] == "medium" else item["id"]
            label = "Think: %s %s" % (short, GLYPHS["caret"])
            for btn_id in ("#neo-think-btn", "#neo-think-strip"):
                self.query_one(btn_id, Button).label = label
            self._refresh_rail()
            self.notify("Thinking: %s" % item["id"], timeout=2.0)

        items = [
            {
                "id": t["id"],
                "label": t["label"],
                "hint": t["hint"],
                "active": t["id"] == self._demo["thinking"],
                "on_select": _pick,
            }
            for t in THINK_LEVELS
        ]
        self.push_screen(NeoPopover(items, anchor_region=anchor, width=30, motion=self._variant["motion"]))

    def open_shortcuts_menu(self):
        """Show the keyboard shortcuts reference popover."""
        noop = lambda _i: None
        items = [
            {"group": "Navigation & Actions"},
            {"id": "s1", "label": "Send prompt", "hint": "Enter", "on_select": noop},
            {"id": "s2", "label": "Insert newline", "hint": "Shift+Enter", "on_select": noop},
            {"id": "s3", "label": "Stop / Close popover", "hint": "Esc", "on_select": noop},
            {"id": "s4", "label": "Switch model", "hint": "Ctrl+P", "on_select": noop},
            {"id": "s5", "label": "Switch mode", "hint": "Shift+Tab", "on_select": noop},
            {"id": "s6", "label": "Toggle side rail", "hint": "Ctrl+B", "on_select": noop},
            {"id": "s7", "label": "Main menu", "hint": "F1", "on_select": noop},
            {"id": "s8", "label": "Design Lab", "hint": "F2", "on_select": noop},
            {"id": "s9", "label": "Quit", "hint": "Ctrl+Q", "on_select": noop},
        ]
        self.push_screen(NeoPopover(items, width=42, motion=self._variant["motion"]))

    def open_message_context_menu(self, text, x, y):
        """Open a right-click context menu at screen coordinates ``(x, y)``."""
        items = [
            {"id": "copy", "label": "Copy", "hint": "", "on_select": lambda _i: self.copy_text_with_toast(text, "Copied")},
            {"id": "quote", "label": "Quote and Reply", "hint": "", "on_select": lambda _i: self.quote_into_composer(text)},
            {"id": "rewind", "label": "Rewind to here", "hint": "", "on_select": lambda _i: self.notify("Rewind is not wired in the demo", timeout=2.0)},
        ]
        self.push_screen(NeoPopover(items, anchor_region=Region(x, y, 1, 1), width=30, motion=self._variant["motion"]))

    def reset_session(self):
        """Clear the transcript and restore the empty state."""
        if self._demo["running"]:
            self._replayer.stop()
        stage = self.query_one("#neo-stage", VerticalScroll)
        stage.remove_children()
        stage.mount(EmptyState(id="neo-empty"))
        self._demo["session_title"] = "New session"
        self._demo["crew"] = []
        self._demo["changes"] = []
        self._demo["turn_cost"] = 0.0
        self._demo["session_cost"] = 0.0
        self._demo["context_used"] = 0
        self._demo["cost_history"] = [0.0]
        self.query_one("#neo-session-btn", Button).label = "New session"
        self._refresh_rail()
        self.notify("Started new session", timeout=2.0)

    def fill_composer(self, text):
        """Load ``text`` into the composer without sending."""
        composer = self.query_one("#neo-composer", NeoComposer)
        composer.text = text
        composer.focus()

    def load_canned_recent(self):
        """Load scenario 1 instantly as a completed session."""
        self.reset_session()
        for empty in self.query("#neo-empty"):
            empty.remove()
        self._turn_id += 1
        self._demo["session_title"] = "Fix the flaky retry test"
        self.query_one("#neo-session-btn", Button).label = self._demo["session_title"]
        self._lanes = {}
        self._turn_lanes = []
        self._active_prose = None
        self.query_one("#neo-stage", VerticalScroll).mount(UserMessage("Fix the flaky retry test", turn_id=self._turn_id))
        for ev in SCENARIO_RETRY:
            if ev.get("type") != "question":
                self._on_replay_event(ev)
        self._demo["cost_history"].append(self._demo["turn_cost"])
        self._refresh_rail()

    def open_onboarding(self):
        """Launch the simulated four-beat onboarding sequence."""
        def _on_palette(name):
            self._variant["palette"] = name
            self._apply_variant()

        def _on_complete(provider_label):
            if provider_label:
                self._demo["model"] = provider_label
                self._refresh_rail()
            self.query_one("#neo-composer", NeoComposer).focus()

        screen = OnboardingScreen(
            palette_name=self._variant["palette"],
            motion=self._variant["motion"],
            speed=self._speed,
            on_palette=_on_palette,
            on_complete=_on_complete,
        )
        self.push_screen(screen)
        return screen

    def action_open_lab(self):
        """Open the Design Lab live variant switcher."""
        try:
            anchor = self.query_one("#neo-lab-btn").region
        except Exception:
            anchor = None

        def _on_change(key, val):
            self._variant[key] = val
            self._apply_variant()

        self.push_screen(DesignLabPopover(self._variant, _on_change, anchor_region=anchor))

    def on_button_pressed(self, event):
        """Handle header, rail, and dock button clicks."""
        bid = event.button.id or ""
        flash_press(event.button, self._variant["motion"])
        if bid == "neo-rail-btn":
            self.action_toggle_rail()
        elif bid == "neo-menu-btn":
            self.action_open_menu()
        elif bid.startswith("neo-nav-"):
            self.action_open_menu(group_filter=bid[len("neo-nav-"):])
        elif bid == "neo-lab-btn":
            self.action_open_lab()
        elif bid in ("neo-mode-btn", "neo-mode-strip"):
            self.action_open_mode_menu(anchor=event.button.region)
        elif bid in ("neo-think-btn", "neo-think-strip", "rail-think-btn"):
            self.open_think_menu(anchor=event.button.region)
        elif bid == "rail-model-btn":
            self.action_open_model_menu(anchor=event.button.region)
        elif bid in ("neo-attach-btn", "neo-attach-strip"):
            self.notify("Attach context is not wired in the demo", timeout=2.0)
        elif bid in ("neo-workspace", "neo-session-btn", "rail-session-btn"):
            self.notify("Not wired in the demo", timeout=2.0)
        elif bid == "neo-primary-btn":
            if self._demo["running"]:
                self._replayer.stop()
            else:
                composer = self.query_one("#neo-composer", NeoComposer)
                self.submit_prompt(composer.text)
        elif bid == "neo-jump-latest":
            self._follow = True
            event.button.remove_class("shown")
            self._scroll_to_tail()
        elif bid == "rail-review-all":
            self.open_review_screen()
        elif bid == "rail-undo-turn" and self._turn_id:
            self.undo_turn(self._turn_id)
        elif bid == "rail-context-btn":
            used = int(self._demo["context_used"]) // 1000
            limit = int(self._demo["context_limit"]) // 1000
            self.notify("Context: %dk of %dk tokens (demo)" % (used, limit), timeout=2.0)
        elif event.button.has_class("rail-crew-row"):
            lane = self._lanes.get(getattr(event.button, "_lane_id", ""))
            if lane is not None:
                lane.set_folded(False)
                lane.display = True
                self.query_one("#neo-stage", VerticalScroll).scroll_to_widget(lane, animate=False)
        elif event.button.has_class("rail-file-row"):
            self.open_review_screen(getattr(event.button, "_file_path", None))


class ReviewScreen(ModalScreen):
    """Full-height diff review screen with file list on the left and diff on the right."""

    BINDINGS = [
        Binding("escape", "close_review", "Back", priority=True),
    ]

    def __init__(self, changes, hunks, palette_name="ember", initial_path=None):
        super().__init__()
        self._changes = list(changes)
        self._hunks = dict(hunks)
        self._palette_name = palette_name
        self._selected = initial_path or (self._changes[0]["path"] if self._changes else "")
        self._file_btns = {}

    def compose(self):
        """Compose the review header, file sidebar, and diff pane."""
        with Horizontal(id="rev-header"):
            yield Static("Review changes", id="rev-title")
            yield Button("Back", id="rev-back")
        with Horizontal(id="rev-body"):
            with VerticalScroll(id="rev-files"):
                if not self._changes:
                    yield Static("No changed files yet.", classes="rail-muted")
                else:
                    for idx, ch in enumerate(self._changes):
                        bid = "rev-file-%d" % idx
                        self._file_btns[bid] = ch["path"]
                        label = "%s  +%d -%d" % (ch["path"], ch["added"], ch["removed"])
                        yield Button(label, id=bid, classes="rail-btn")
            yield VerticalScroll(id="rev-diff-pane")

    def on_mount(self):
        """Render the initially selected file diff."""
        self._show_file(self._selected)

    def _show_file(self, path):
        """Mount a ``DiffCard`` for ``path`` inside ``#rev-diff-pane``."""
        pane = self.query_one("#rev-diff-pane", VerticalScroll)
        pane.remove_children()
        if not path:
            pane.mount(Static("No file selected.", classes="rail-muted"))
            return
        match = next((c for c in self._changes if c["path"] == path), {"path": path, "added": 0, "removed": 0})
        hunks = self._hunks.get(path) or [("1", "+", "// canned diff preview for " + path)]
        pane.mount(DiffCard(path, match["added"], match["removed"], hunks, palette_name=self._palette_name))

    def on_button_pressed(self, event):
        """Switch files or close the review screen."""
        bid = event.button.id or ""
        if bid == "rev-back":
            self.action_close_review()
        elif bid in self._file_btns:
            self._selected = self._file_btns[bid]
            self._show_file(self._selected)

    def action_close_review(self):
        """Return to the workspace."""
        self.dismiss(None)


def build_arg_parser():
    """Return the argument parser for ``hotfix neo-demo``."""
    parser = argparse.ArgumentParser(prog="hotfix neo-demo", description="Interactive Neo UI prototype")
    parser.add_argument("--skip-onboarding", action="store_true", help="Jump straight to the workspace")
    parser.add_argument("--palette", choices=sorted(PALETTES.keys()), default="ember")
    parser.add_argument("--mark", choices=["drawn", "emoji"], default=None)
    parser.add_argument("--nav", choices=["menu", "bar"], default=None)
    parser.add_argument("--rail", choices=["right", "left", "hidden"], default=None)
    parser.add_argument("--density", choices=["live", "folded", "expanded"], default=None)
    parser.add_argument("--motion", choices=["full", "subtle", "off"], default=None)
    parser.add_argument("--controls", choices=["inside", "strip"], default=None)
    parser.add_argument("--speed", type=float, default=1.0, help="Replay speed multiplier")
    parser.add_argument("--shots", default="", help="Directory to write headless SVG screenshots and exit")
    return parser


def main(argv=None):
    """Launch the Neo Demo TUI or render headless screenshots."""
    raw = list(sys.argv[1:] if argv is None else argv)
    args = build_arg_parser().parse_args(raw)
    variants = {
        "mark": args.mark,
        "nav": args.nav,
        "rail": args.rail,
        "density": args.density,
        "motion": args.motion,
        "controls": args.controls,
    }
    if args.shots:
        return _capture_shots(args.shots, palette=args.palette, variants=variants)
    app = NeoDemoApp(skip_onboarding=args.skip_onboarding, palette=args.palette, speed=args.speed, variants=variants)
    app.run()
    return 0


def _capture_shots(out_dir, palette="ember", variants=None):
    """Render SVG screenshots for all key Neo Demo scenes into ``out_dir``."""
    import asyncio

    os.makedirs(out_dir, exist_ok=True)
    written = []

    async def _run():
        base_vars = dict(variants or {})
        base_vars["motion"] = "off"

        # Onboarding scenes
        app_onb = NeoDemoApp(skip_onboarding=False, palette=palette, speed=50.0, variants=base_vars)
        async with app_onb.run_test(size=(150, 44)) as pilot:
            await pilot.pause(0.1)
            p = os.path.join(out_dir, "onboarding-connect.svg")
            app_onb.save_screenshot(p)
            written.append(p)
            await pilot.click("#onb-or-signin")
            for _ in range(20):
                await pilot.pause(0.05)
                if not app_onb.screen.query_one("#onb-continue", Button).disabled:
                    break
            p = os.path.join(out_dir, "onboarding-proof.svg")
            app_onb.save_screenshot(p)
            written.append(p)

        # Workspace scenes
        app = NeoDemoApp(skip_onboarding=True, palette=palette, speed=20.0, variants=base_vars)
        async with app.run_test(size=(150, 44)) as pilot:
            await pilot.pause(0.1)
            p = os.path.join(out_dir, "empty-state.svg")
            app.save_screenshot(p)
            written.append(p)

            await pilot.click("#neo-primary-btn")
            await pilot.pause(0.12)
            p = os.path.join(out_dir, "turn-running.svg")
            app.save_screenshot(p)
            written.append(p)

            for _ in range(80):
                await pilot.pause(0.05)
                if not app._demo["running"]:
                    break
            p = os.path.join(out_dir, "turn-finished.svg")
            app.save_screenshot(p)
            written.append(p)

            for alt in ("slate-neon", "arcade"):
                app._variant["palette"] = alt
                app._apply_variant()
                await pilot.pause(0.08)
                p = os.path.join(out_dir, "turn-finished-%s.svg" % alt)
                app.save_screenshot(p)
                written.append(p)
            app._variant["palette"] = palette
            app._apply_variant()
            await pilot.pause(0.05)

            await pilot.click("#rail-model-btn")
            await pilot.pause(0.1)
            p = os.path.join(out_dir, "model-menu.svg")
            app.save_screenshot(p)
            written.append(p)
            await pilot.press("escape")
            await pilot.pause(0.05)

            await pilot.click("#neo-menu-btn")
            await pilot.pause(0.1)
            p = os.path.join(out_dir, "main-menu.svg")
            app.save_screenshot(p)
            written.append(p)
            await pilot.press("escape")
            await pilot.pause(0.05)

            await pilot.click("#neo-lab-btn")
            await pilot.pause(0.1)
            p = os.path.join(out_dir, "design-lab.svg")
            app.save_screenshot(p)
            written.append(p)
            await pilot.press("escape")
            await pilot.pause(0.05)

            app.open_review_screen()
            await pilot.pause(0.1)
            p = os.path.join(out_dir, "review.svg")
            app.save_screenshot(p)
            written.append(p)
            await pilot.press("escape")

        app_narrow = NeoDemoApp(skip_onboarding=True, palette=palette, speed=50.0, variants=base_vars)
        async with app_narrow.run_test(size=(90, 34)) as pilot:
            await pilot.click("#neo-primary-btn")
            for _ in range(60):
                await pilot.pause(0.05)
                if not app_narrow._demo["running"]:
                    break
            p = os.path.join(out_dir, "turn-finished-90col.svg")
            app_narrow.save_screenshot(p)
            written.append(p)

    asyncio.run(_run())
    for p in written:
        print(p)
    return 0
