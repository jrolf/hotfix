"""Reusable UI primitives and consistent centered modals for Neo V2."""

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static, TextArea

from hotfix_coder.neo_v2.tokens import EASE, GLYPHS, PALETTES, SETTLE, SNAP, get_palette


def flash_press(widget, motion="full"):
    """Briefly darken ``widget`` to acknowledge a click before its action runs."""
    if motion == "off":
        return
    widget.add_class("pressed")
    widget.set_timer(SNAP, lambda: widget.remove_class("pressed"))


class HeatLine(Static):
    """One-row energy bar beneath the header: blank at rest, sweeping gradient while running."""

    def __init__(self, **kwargs):
        super().__init__("", **kwargs)
        self._state = "idle"
        self._phase = 0.0
        self._timer = None
        self._motion = "full"
        self._palette_name = "crimson"

    def configure(self, palette_name, motion):
        """Update palette and motion level without resetting active state."""
        self._palette_name = palette_name
        self._motion = motion
        if self._state == "running":
            if motion == "full" and self._timer is None:
                self._timer = self.set_interval(1.0 / 15.0, self._advance)
            elif motion != "full" and self._timer is not None:
                self._timer.stop()
                self._timer = None
        self._paint()

    def start_run(self):
        """Enter the active running state and start the sweep timer in ``full`` motion."""
        self._state = "running"
        self._phase = 0.0
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        if self._motion == "full":
            self._timer = self.set_interval(1.0 / 15.0, self._advance)
        self._paint()

    def finish_run(self, ok=True):
        """Flash once in ``ok`` or ``error`` and drain back to idle over ``SETTLE``."""
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        if self._motion == "off":
            self._state = "idle"
            self._paint()
            return
        self._state = "flash_ok" if ok else "flash_err"
        self._paint()
        self.set_timer(SETTLE, self._end_flash)

    def _end_flash(self):
        """Return to idle after the completion flash if no new run started."""
        if self._state in ("flash_ok", "flash_err"):
            self._state = "idle"
            self._paint()

    def _advance(self):
        """Advance the gradient sweep phase by one frame."""
        if self._state != "running":
            return
        self._phase = (self._phase + 0.08) % 1.0
        self._paint()

    def on_resize(self):
        """Repaint to match the new terminal width."""
        self._paint()

    def _paint(self):
        """Render the current heat line into a Rich ``Text`` object."""
        width = max(int(self.size.width or 80), 10)
        pal = get_palette(self._palette_name)
        heat = pal["heat"]
        if self._state == "idle":
            self.update("")
            return
        if self._state == "flash_ok":
            self.update(Text(GLYPHS["heat_full"] * width, style=pal["ok"], no_wrap=True))
            return
        if self._state == "flash_err":
            self.update(Text(GLYPHS["heat_full"] * width, style=pal["error"], no_wrap=True))
            return
        if self._motion == "off":
            self.update(Text(GLYPHS["heat_full"] * width, style=heat[0], no_wrap=True))
            return
        if self._motion == "subtle":
            bar = Text(no_wrap=True)
            bar.append(GLYPHS["heat_full"] * (width // 2), style=heat[0])
            bar.append(GLYPHS["heat_full"] * (width - width // 2), style=heat[2])
            self.update(bar)
            return
        bar = Text(no_wrap=True)
        head = int(self._phase * width)
        span = max(width // 4, 8)
        for col in range(width):
            dist = (head - col) % width
            if dist < span:
                idx = min(len(heat) - 1, int((1.0 - dist / float(span)) * len(heat)))
                bar.append(GLYPHS["heat_full"], style=heat[idx])
            else:
                bar.append(GLYPHS["heat_full"], style=pal["line"])
        self.update(bar)


class NeoGauge(Static):
    """One-row context usage bar that warms as it fills."""

    def __init__(self, **kwargs):
        super().__init__("", **kwargs)
        self._used = 0
        self._limit = 128000
        self._palette_name = "crimson"

    def set_usage(self, used, limit, palette_name="crimson"):
        """Update token counts and redraw the gauge."""
        self._used = max(int(used), 0)
        self._limit = max(int(limit), 1)
        self._palette_name = palette_name
        self._paint()

    def _paint(self):
        """Draw the bar and percentage readout."""
        pal = get_palette(self._palette_name)
        ratio = min(self._used / float(self._limit), 1.0)
        bar_width = 16
        filled = int(round(ratio * bar_width))
        if ratio >= 0.8:
            color = pal["heat"][0]
        elif ratio >= 0.5:
            color = pal["warn"]
        else:
            color = pal["muted"]
        line = Text(no_wrap=True)
        line.append(GLYPHS["block_full"] * filled, style=color)
        line.append(GLYPHS["block_light"] * (bar_width - filled), style=pal["line"])
        line.append("  %d%%" % int(round(ratio * 100)), style=pal["paper"])
        self.update(line)


class CountingNumber(Static):
    """Numeric label that counts smoothly to its target over ``SETTLE``."""

    def __init__(self, fmt, initial=0.0, **kwargs):
        super().__init__(fmt(initial), **kwargs)
        self._fmt = fmt
        self._current = float(initial)
        self._target = float(initial)
        self._start = float(initial)
        self._step = 0
        self._steps = 6
        self._timer = None

    def set_value(self, value, motion="full"):
        """Animate toward ``value`` in ``full`` motion, or jump immediately otherwise."""
        self._target = float(value)
        if motion != "full":
            if self._timer is not None:
                self._timer.stop()
                self._timer = None
            self._current = self._target
            self.update(self._fmt(self._current))
            return
        self._start = self._current
        self._step = 0
        if self._timer is None:
            self._timer = self.set_interval(SETTLE / float(self._steps), self._tick)

    def _tick(self):
        """Advance one interpolation step toward ``_target``."""
        self._step += 1
        if self._step >= self._steps:
            self._current = self._target
            self.update(self._fmt(self._current))
            if self._timer is not None:
                self._timer.stop()
                self._timer = None
            return
        frac = self._step / float(self._steps)
        self._current = self._start + (self._target - self._start) * frac
        self.update(self._fmt(self._current))


class NeoComposer(TextArea):
    """Lean prompt composer that expands with newlines up to half the screen height."""

    class Submitted(Message):
        """Posted when the user presses Enter to send or steer."""

        def __init__(self, text):
            super().__init__()
            self.text = text

    def on_key(self, event):
        """Route Enter to submit and Shift+Enter / Ctrl+J to newline."""
        if event.key == "enter":
            event.prevent_default()
            event.stop()
            self.post_message(self.Submitted(self.text))
            return
        if event.key in ("shift+enter", "ctrl+j"):
            event.prevent_default()
            event.stop()
            self.insert("\n")

    def on_focus(self):
        """Highlight the outer composer box on focus."""
        if self.parent and self.parent.parent:
            self.parent.parent.add_class("focused")

    def on_blur(self):
        """Clear the focus highlight when leaving the composer."""
        if self.parent and self.parent.parent:
            self.parent.parent.remove_class("focused")


class CenteredModal(ModalScreen):
    """Consistent centered, rounded modal base that closes on Escape or backdrop click."""

    BINDINGS = [
        Binding("escape", "close_modal", "Close", priority=True),
    ]

    def __init__(self, motion="full"):
        super().__init__()
        self._motion = motion

    def on_mount(self):
        """Fade in gently in ``full`` motion."""
        if self._motion == "full":
            for shell in self.query(".modal-shell, .modal-shell-wide"):
                shell.styles.opacity = 0.0
                shell.styles.animate("opacity", value=1.0, duration=EASE)

    def on_click(self, event):
        """Dismiss when clicking outside the centered shell."""
        if event.widget is self:
            self.dismiss(None)

    def action_close_modal(self):
        """Close the modal."""
        self.dismiss(None)


class PickerModal(CenteredModal):
    """Compact centered picker with left-aligned rows and optional live filtering."""

    def __init__(self, title, items, filterable=False, wide=False, motion="full"):
        super().__init__(motion=motion)
        self._title = title
        self._items = list(items)
        self._filterable = bool(filterable)
        self._wide = bool(wide)
        self._row_map = {}

    def compose(self):
        """Compose the centered rounded shell, filter box, list, and Close button."""
        shell_cls = "modal-shell-wide" if self._wide else "modal-shell"
        with Vertical(classes=shell_cls):
            yield Static(self._title, classes="modal-title")
            if self._filterable:
                yield Input(placeholder="Filter...", id="picker-filter", classes="modal-filter")
            with VerticalScroll(id="picker-list", classes="modal-list"):
                yield from self._build_rows("")
            with Horizontal(classes="modal-footer"):
                yield Button("Close", id="picker-close", classes="modal-close-btn")

    def _build_rows(self, query):
        """Yield left-aligned clickable option buttons matching ``query``."""
        self._row_map = {}
        needle = query.strip().lower()
        idx = 0
        for item in self._items:
            label = str(item.get("label") or "")
            hint = str(item.get("hint") or "")
            if needle and needle not in label.lower() and needle not in hint.lower():
                continue
            row_id = "picker-row-%d" % idx
            idx += 1
            self._row_map[row_id] = item
            cls = "modal-row active" if item.get("active") else "modal-row"
            prefix = GLYPHS["bullet_done"] + " " if item.get("active") else "  "
            display = "%s%s   %s" % (prefix, label, hint) if hint else (prefix + label)
            yield Button(display, id=row_id, classes=cls)

    def on_mount(self):
        """Focus the filter box when filterable."""
        super().on_mount()
        if self._filterable:
            self.query_one("#picker-filter", Input).focus()

    def on_input_changed(self, event):
        """Update rows as the filter text changes."""
        if event.input.id != "picker-filter":
            return
        lst = self.query_one("#picker-list", VerticalScroll)
        lst.remove_children()
        for w in self._build_rows(event.value):
            lst.mount(w)

    def on_button_pressed(self, event):
        """Invoke the chosen item or close."""
        bid = event.button.id or ""
        if bid == "picker-close":
            self.dismiss(None)
            return
        item = self._row_map.get(bid)
        if item is not None:
            self.dismiss(item.get("id"))
            cb = item.get("on_select")
            if callable(cb):
                cb(item)


class SettingsModal(CenteredModal):
    """Unified tabbed settings hub: Appearance, Model, Keys, Environment."""

    def __init__(self, state, settings, on_update):
        super().__init__(motion=settings.get("motion", "full"))
        self._state = state
        self._settings = settings
        self._on_update = on_update
        self._tab = "appearance"

    def compose(self):
        """Compose the tabbed centered settings dialog."""
        with Vertical(classes="modal-shell-wide"):
            yield Static(GLYPHS["gear"] + " Settings", classes="modal-title")
            with Horizontal(classes="modal-tabs"):
                yield Button("1 Appearance", id="set-tab-appearance", classes="modal-tab active")
                yield Button("2 Model", id="set-tab-model", classes="modal-tab")
                yield Button("3 Keys", id="set-tab-keys", classes="modal-tab")
                yield Button("4 Environment", id="set-tab-env", classes="modal-tab")
            yield VerticalScroll(id="set-pane", classes="modal-pane")
            with Horizontal(classes="modal-footer"):
                yield Button("Close", id="set-close", classes="modal-close-btn")

    def on_mount(self):
        """Render the initial Appearance tab."""
        super().on_mount()
        self._render_tab()

    def _render_tab(self):
        """Populate ``#set-pane`` with left-aligned controls for ``self._tab``."""
        for name in ("appearance", "model", "keys", "env"):
            btn = self.query_one("#set-tab-" + name, Button)
            if name == self._tab:
                btn.add_class("active")
            else:
                btn.remove_class("active")
        pane = self.query_one("#set-pane", VerticalScroll)
        pane.remove_children()
        if self._tab == "appearance":
            pane.mount(Static("Color theme", classes="rail-heading"))
            for key, pal in PALETTES.items():
                mark = GLYPHS["bullet_done"] + " " if self._settings["palette"] == key else "  "
                cls = "modal-row active" if self._settings["palette"] == key else "modal-row"
                pane.mount(Button(mark + pal["label"], id="set-pal-" + key, classes=cls))
            pane.mount(Static("Control rail side", classes="rail-heading"))
            for side in ("left", "hidden"):
                mark = GLYPHS["bullet_done"] + " " if self._settings["rail"] == side else "  "
                cls = "modal-row active" if self._settings["rail"] == side else "modal-row"
                pane.mount(Button(mark + side.capitalize(), id="set-rail-" + side, classes=cls))
            pane.mount(Static("Activity density", classes="rail-heading"))
            for den in ("live", "folded", "expanded"):
                mark = GLYPHS["bullet_done"] + " " if self._settings["density"] == den else "  "
                cls = "modal-row active" if self._settings["density"] == den else "modal-row"
                pane.mount(Button(mark + den.capitalize(), id="set-den-" + den, classes=cls))
            pane.mount(Static("Motion level", classes="rail-heading"))
            for mot in ("full", "subtle", "off"):
                mark = GLYPHS["bullet_done"] + " " if self._settings["motion"] == mot else "  "
                cls = "modal-row active" if self._settings["motion"] == mot else "modal-row"
                pane.mount(Button(mark + mot.capitalize(), id="set-mot-" + mot, classes=cls))
        elif self._tab == "model":
            pane.mount(Static("Active model: " + self._state["model"], classes="rail-text"))
            pane.mount(Static("Mode: " + self._state["mode"] + "   Thinking: " + self._state["thinking"], classes="rail-muted"))
            pane.mount(Button("Switch model...", id="set-open-model", classes="modal-row"))
            pane.mount(Button("Switch mode...", id="set-open-mode", classes="modal-row"))
        elif self._tab == "keys":
            pane.mount(Static("OPENROUTER_API_KEY   configured (demo)", classes="rail-text"))
            pane.mount(Static("LOCAL MLX SERVER     localhost:8080 (simulated)", classes="rail-muted"))
            pane.mount(Button("Replay onboarding...", id="set-replay-onb", classes="modal-row"))
        else:
            pane.mount(Static("Workspace: " + self._state["workspace"] + " (" + self._state["branch"] + ")", classes="rail-text"))
            pane.mount(Static("Prototype: hotfix_coder.neo_v2 (isolated from hotfix_harness)", classes="rail-muted"))
            pane.mount(Static("Keyboard shortcuts: Enter send | Esc stop/close | Ctrl+P model | Ctrl+B rail | Ctrl+Q quit", classes="rail-muted"))

    def on_button_pressed(self, event):
        """Handle tab switches, setting changes, and close."""
        bid = event.button.id or ""
        if bid == "set-close":
            self.dismiss(None)
        elif bid.startswith("set-tab-"):
            self._tab = bid[len("set-tab-"):]
            self._render_tab()
        elif bid.startswith("set-pal-"):
            self._on_update("palette", bid[len("set-pal-"):])
            self._render_tab()
        elif bid.startswith("set-rail-"):
            self._on_update("rail", bid[len("set-rail-"):])
            self._render_tab()
        elif bid.startswith("set-den-"):
            self._on_update("density", bid[len("set-den-"):])
            self._render_tab()
        elif bid.startswith("set-mot-"):
            self._on_update("motion", bid[len("set-mot-"):])
            self._render_tab()
        elif bid == "set-open-model":
            self.dismiss("open_model")
        elif bid == "set-open-mode":
            self.dismiss("open_mode")
        elif bid == "set-replay-onb":
            self.dismiss("replay_onboarding")


class LogsModal(CenteredModal):
    """Centered, left-aligned canned event log viewer."""

    def __init__(self, entries, motion="full"):
        super().__init__(motion=motion)
        self._entries = list(entries)

    def compose(self):
        """Compose filter input, event list, detail box, and Close button."""
        with Vertical(classes="modal-shell-wide"):
            yield Static(GLYPHS["logs"] + " View Logs", classes="modal-title")
            yield Input(placeholder="Filter events...", id="logs-filter", classes="modal-filter")
            with VerticalScroll(id="logs-list", classes="modal-list"):
                yield from self._build_rows("")
            yield Static(self._entries[0] if self._entries else "No events yet.", id="logs-detail", classes="modal-detail")
            with Horizontal(classes="modal-footer"):
                yield Button("Close", id="logs-close", classes="modal-close-btn")

    def _build_rows(self, query):
        """Yield left-aligned event rows matching ``query``."""
        needle = query.strip().lower()
        for idx, entry in enumerate(self._entries):
            if needle and needle not in entry.lower():
                continue
            btn = Button(entry, id="log-row-%d" % idx, classes="modal-row")
            btn._log_entry = entry
            yield btn

    def on_input_changed(self, event):
        """Filter log rows live."""
        if event.input.id != "logs-filter":
            return
        lst = self.query_one("#logs-list", VerticalScroll)
        lst.remove_children()
        for w in self._build_rows(event.value):
            lst.mount(w)

    def on_button_pressed(self, event):
        """Show clicked event detail or close."""
        if event.button.id == "logs-close":
            self.dismiss(None)
        elif hasattr(event.button, "_log_entry"):
            self.query_one("#logs-detail", Static).update(event.button._log_entry)
