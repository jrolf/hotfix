"""Reusable UI primitives for Neo: heat line, gauge, counting number, popover, and composer."""

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.scalar import ScalarOffset
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static, TextArea

from hotfix_coder.neo.tokens import EASE, GLYPHS, SETTLE, SNAP, get_palette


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
        self._palette_name = "ember"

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
        self._palette_name = "ember"

    def set_usage(self, used, limit, palette_name="ember"):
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
        self._paint() if False else self.update(self._fmt(self._current))


class StatusShimmer(Static):
    """One-line status text that shimmers across its letters while running in ``full`` motion."""

    def __init__(self, initial="", **kwargs):
        super().__init__(initial, **kwargs)
        self._text = initial
        self._running = False
        self._motion = "full"
        self._palette_name = "ember"
        self._phase = 0
        self._timer = None

    def set_status(self, text, running=None, motion=None, palette_name=None):
        """Update status text and shimmer timer state."""
        self._text = str(text or "")
        if running is not None:
            self._running = bool(running)
        if motion is not None:
            self._motion = motion
        if palette_name is not None:
            self._palette_name = palette_name
        want_timer = self._running and self._motion == "full"
        if want_timer and self._timer is None:
            self._timer = self.set_interval(0.10, self._tick)
        elif not want_timer and self._timer is not None:
            self._timer.stop()
            self._timer = None
        self._paint()

    def _tick(self):
        """Advance the shimmer highlight by one character."""
        if not self._running:
            return
        self._phase = (self._phase + 1) % max(len(self._text) + 6, 8)
        self._paint()

    def _paint(self):
        """Render plain text when idle or a sweeping highlight when running."""
        pal = get_palette(self._palette_name)
        if not self._running or self._motion != "full" or not self._text:
            self.update(Text(self._text, style=pal["muted"], no_wrap=True))
            return
        line = Text(no_wrap=True)
        for idx, ch in enumerate(self._text):
            dist = abs(idx - self._phase)
            if dist <= 1:
                line.append(ch, style="bold " + pal["heat"][2])
            elif dist <= 3:
                line.append(ch, style=pal["paper"])
            else:
                line.append(ch, style=pal["muted"])
        self.update(line)


class NeoComposer(TextArea):
    """Multi-line prompt composer: Enter sends, Shift+Enter or Ctrl+J inserts a newline."""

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


class NeoPopover(ModalScreen):
    """Anchored dropdown or menu that dismisses on Escape or outside click."""

    BINDINGS = [
        Binding("escape", "dismiss_menu", "Close", priority=True),
    ]

    def __init__(self, items, anchor_region=None, filterable=False, title="", width=44, motion="full"):
        super().__init__()
        self._items = list(items)
        self._anchor = anchor_region
        self._filterable = bool(filterable)
        self._title = title
        self._width = width
        self._motion = motion
        self._row_map = {}

    def compose(self):
        """Build the floating panel with optional filter input and scrollable rows."""
        with Vertical(id="neo-popover-panel"):
            if self._title:
                yield Static(self._title, classes="neo-pop-group")
            if self._filterable:
                yield Input(placeholder="Filter...", id="neo-popover-filter")
            with VerticalScroll(id="neo-popover-list"):
                yield from self._build_rows("")

    def _build_rows(self, query):
        """Yield group headers and clickable rows matching ``query``."""
        self._row_map = {}
        needle = query.strip().lower()
        idx = 0
        for item in self._items:
            if "group" in item:
                if not needle:
                    yield Static(item["group"].upper(), classes="neo-pop-group")
                continue
            label = str(item.get("label") or "")
            if needle and needle not in label.lower():
                continue
            hint = str(item.get("hint") or "")
            row_id = "neo-pop-%d" % idx
            idx += 1
            self._row_map[row_id] = item
            classes = "neo-pop-row active" if item.get("active") else "neo-pop-row"
            display = _format_menu_row(label, hint, self._width - 6)
            yield Button(display, id=row_id, classes=classes)

    def on_mount(self):
        """Position the panel near the anchor and animate its rise in ``full`` motion."""
        panel = self.query_one("#neo-popover-panel", Vertical)
        panel.styles.width = self._width
        x, y = self._compute_origin()
        if self._motion == "full":
            panel.styles.offset = ScalarOffset.from_offset((x, y + 2))
            panel.styles.opacity = 0.0
            panel.styles.animate("offset", value=ScalarOffset.from_offset((x, y)), duration=EASE, easing="out_cubic")
            panel.styles.animate("opacity", value=1.0, duration=EASE)
        else:
            panel.styles.offset = (x, y)
        if self._filterable:
            self.query_one("#neo-popover-filter", Input).focus()

    def _compute_origin(self):
        """Clamp the popover within screen bounds, opening upward from the lower half."""
        sw = max(int(self.app.size.width or 100), 40)
        sh = max(int(self.app.size.height or 30), 16)
        est_height = min(len(self._items) + (4 if self._filterable else 2), 22)
        if self._anchor is None:
            return max((sw - self._width) // 2, 1), max((sh - est_height) // 2, 1)
        x = min(max(self._anchor.x, 1), max(sw - self._width - 1, 1))
        if self._anchor.y > sh // 2:
            y = max(self._anchor.y - est_height, 1)
        else:
            y = min(self._anchor.y + self._anchor.height, max(sh - est_height - 1, 1))
        return x, y

    def on_input_changed(self, event):
        """Re-filter rows as the user types in the search box."""
        if event.input.id != "neo-popover-filter":
            return
        container = self.query_one("#neo-popover-list", VerticalScroll)
        container.remove_children()
        for widget in self._build_rows(event.value):
            container.mount(widget)

    def on_button_pressed(self, event):
        """Invoke the chosen item's callback and close the popover."""
        item = self._row_map.get(event.button.id or "")
        if item is None:
            return
        self.dismiss(item.get("id"))
        cb = item.get("on_select")
        if callable(cb):
            cb(item)

    def on_click(self, event):
        """Dismiss when clicking on the backdrop outside the panel."""
        if event.widget is self:
            self.dismiss(None)

    def action_dismiss_menu(self):
        """Close the popover without selecting."""
        self.dismiss(None)


def _format_menu_row(label, hint, inner_width):
    """Right-align ``hint`` beside ``label`` inside ``inner_width`` cells."""
    if not hint:
        return label
    gap = max(inner_width - len(label) - len(hint), 2)
    return "%s%s%s" % (label, " " * gap, hint)


VARIANT_SPECS = [
    ("palette", "Palette", [("ember", "Ember"), ("slate-neon", "Slate"), ("arcade", "Arcade")]),
    ("mark", "Mark", [("drawn", "Drawn"), ("emoji", "Emoji")]),
    ("nav", "Navigation", [("menu", "Menu btn"), ("bar", "Menu bar")]),
    ("rail", "Rail", [("right", "Right"), ("left", "Left"), ("hidden", "Hidden")]),
    ("density", "Density", [("live", "Live+fold"), ("folded", "Folded"), ("expanded", "Expanded")]),
    ("motion", "Motion", [("full", "Full"), ("subtle", "Subtle"), ("off", "Off")]),
    ("controls", "Controls", [("inside", "Inside"), ("strip", "Strip")]),
]


class DesignLabPopover(ModalScreen):
    """Live variant switcher so design choices can be compared on the running screen."""

    BINDINGS = [
        Binding("escape", "dismiss_lab", "Close", priority=True),
    ]

    def __init__(self, variant, on_change, anchor_region=None):
        super().__init__()
        self._variant = dict(variant)
        self._on_change = on_change
        self._anchor = anchor_region
        self._btn_map = {}

    def compose(self):
        """Compose one row of clickable option buttons per variant key."""
        with Vertical(id="neo-popover-panel"):
            yield Static("DESIGN LAB - LIVE VARIANTS", classes="neo-pop-group")
            for key, label, options in VARIANT_SPECS:
                with Horizontal(classes="lab-row"):
                    yield Static(label, classes="lab-label")
                    for val, opt_label in options:
                        bid = "lab-%s-%s" % (key, val)
                        self._btn_map[bid] = (key, val)
                        cls = "lab-opt selected" if self._variant.get(key) == val else "lab-opt"
                        yield Button(opt_label, id=bid, classes=cls)

    def on_mount(self):
        """Position near the Lab button in the upper right."""
        panel = self.query_one("#neo-popover-panel", Vertical)
        sw = max(int(self.app.size.width or 100), 70)
        x = max(sw - 70, 1)
        y = 2
        if self._anchor is not None:
            x = min(max(self._anchor.x - 54, 1), max(sw - 70, 1))
            y = self._anchor.y + 1
        if self._variant.get("motion") == "full":
            panel.styles.offset = ScalarOffset.from_offset((x, y + 2))
            panel.styles.opacity = 0.0
            panel.styles.animate("offset", value=ScalarOffset.from_offset((x, y)), duration=EASE, easing="out_cubic")
            panel.styles.animate("opacity", value=1.0, duration=EASE)
        else:
            panel.styles.offset = ScalarOffset.from_offset((x, y))

    def on_button_pressed(self, event):
        """Flip the selected variant key and refresh selection highlights."""
        pair = self._btn_map.get(event.button.id or "")
        if pair is None:
            return
        key, val = pair
        self._variant[key] = val
        for bid, (k, v) in self._btn_map.items():
            if k == key:
                btn = self.query_one("#" + bid, Button)
                if v == val:
                    btn.add_class("selected")
                else:
                    btn.remove_class("selected")
        if callable(self._on_change):
            self._on_change(key, val)

    def on_click(self, event):
        """Dismiss when clicking outside the Design Lab panel."""
        if event.widget is self:
            self.dismiss(None)

    def action_dismiss_lab(self):
        """Close the Design Lab."""
        self.dismiss(None)

