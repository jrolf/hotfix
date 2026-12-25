"""Reusable UI primitives, terminal input guard, and keyboard-first modals for Neo V5."""

import ctypes
import ctypes.util
import math
import os
import sys

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, OptionList, Static, TabbedContent, TabPane, TextArea
from textual.widgets.option_list import Option

from hotfix_coder.neo_v5.tokens import (
    EASE,
    GLYPHS,
    PALETTES,
    SETTLE,
    SHORTCUT_GROUPS,
    SNAP,
    get_palette,
    is_newline_key,
    lerp_hex,
)

ENABLE_KEYS_SEQ = "\x1b[>4;2m"
DISABLE_KEYS_SEQ = "\x1b[>4;0m"

_CG_LIB = None
_CG_SHIFT_MASK = 0x20000
_CG_OPTION_MASK = 0x80000


def probe_macos_newline_modifier():
    """Return True when Shift or Option is physically held on a local macOS session.

    Terminal.app and unconfigured iTerm2 collapse Shift+Enter and Option+Enter to
    a bare carriage return, hiding the modifier from Textual. Querying CoreGraphics
    ``CGEventSourceFlagsState`` via stdlib ``ctypes`` recovers the held modifier
    without requiring terminal-specific config. Skipped over SSH and non-macOS.
    """
    global _CG_LIB
    if sys.platform != "darwin" or os.environ.get("SSH_CONNECTION"):
        return False
    try:
        if _CG_LIB is None:
            lib_path = ctypes.util.find_library("CoreGraphics")
            if not lib_path:
                return False
            lib = ctypes.CDLL(lib_path)
            lib.CGEventSourceFlagsState.restype = ctypes.c_uint64
            lib.CGEventSourceFlagsState.argtypes = [ctypes.c_int32]
            _CG_LIB = lib
        flags = int(_CG_LIB.CGEventSourceFlagsState(0))
        return bool(flags & (_CG_SHIFT_MASK | _CG_OPTION_MASK))
    except Exception:
        return False


def active_enter_layer_summary():
    """Return a concise description of the active Shift+Enter detection layers."""
    if sys.platform == "darwin" and not os.environ.get("SSH_CONNECTION"):
        return "Protocol (kitty / modifyOtherKeys) + macOS CoreGraphics probe + \\+Enter"
    return "Protocol (kitty / modifyOtherKeys) + Ctrl+J + \\+Enter"


class TerminalInputGuard:
    """Enable ``modifyOtherKeys`` level 2 so macOS terminals report Shift+Enter distinctly.

    Without ``>4;2m``, Terminal.app and iTerm2 collapse Shift+Enter into a plain CR
    byte, which looks identical to Enter. Best-effort when stdin/stdout are TTYs.
    """

    def __init__(self):
        self._tty = False

    def __enter__(self):
        try:
            if sys.stdout and sys.stdout.isatty():
                sys.stdout.write(ENABLE_KEYS_SEQ)
                sys.stdout.flush()
                self._tty = True
        except Exception:
            self._tty = False
        return self

    def __exit__(self, *_exc):
        if self._tty:
            try:
                sys.stdout.write(DISABLE_KEYS_SEQ)
                sys.stdout.flush()
            except Exception:
                pass
            self._tty = False


def flash_press(widget, motion="full"):
    """Briefly darken ``widget`` to acknowledge a click before its action runs."""
    if motion == "off":
        return
    widget.add_class("pressed")
    widget.set_timer(SNAP, lambda: widget.remove_class("pressed"))


class HeatLine(Static):
    """One-row energy bar beneath the header: calm ambient drift at rest, fast sweep while running."""

    def __init__(self, **kwargs):
        super().__init__("", **kwargs)
        self._state = "idle"
        self._phase = 0.0
        self._idle_phase = 0.0
        self._timer = None
        self._idle_timer = None
        self._motion = "full"
        self._palette_name = "crimson"

    def on_mount(self):
        """Start the low-frequency ambient drift when mounted in ``full`` motion."""
        self._sync_idle_timer()
        self._paint()

    def _sync_idle_timer(self):
        """Run a smooth 10 Hz ambient pulse only when idle and ``full`` motion is active."""
        want_idle = self._state == "idle" and self._motion == "full"
        if want_idle and self._idle_timer is None:
            self._idle_timer = self.set_interval(0.1, self._advance_idle)
        elif not want_idle and self._idle_timer is not None:
            self._idle_timer.stop()
            self._idle_timer = None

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
        self._sync_idle_timer()
        self._paint()

    def start_run(self):
        """Enter the active running state and start the sweep timer in ``full`` motion."""
        self._state = "running"
        self._phase = 0.0
        self._sync_idle_timer()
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
            self._sync_idle_timer()
            self._paint()
            return
        self._state = "flash_ok" if ok else "flash_err"
        self._paint()
        self.set_timer(SETTLE, self._end_flash)

    def _end_flash(self):
        """Return to idle after the completion flash if no new run started."""
        if self._state in ("flash_ok", "flash_err"):
            self._state = "idle"
            self._sync_idle_timer()
            self._paint()

    def _advance_idle(self):
        """Advance the smooth 10 Hz ambient idle drift at constant velocity."""
        if self._state != "idle" or not self.is_attached:
            return
        self._idle_phase = (self._idle_phase + 0.00875) % 1.0
        self._paint()

    def _advance(self):
        """Advance the gradient sweep phase by one frame."""
        if self._state != "running" or not self.is_attached:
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
            if self._motion != "full":
                self.update(Text(GLYPHS["heat_full"] * width, style=pal["line"], no_wrap=True))
                return
            bar = Text(no_wrap=True)
            center = int(self._idle_phase * width)
            span = max(width // 5, 10)
            for col in range(width):
                dist = min(abs(col - center), width - abs(col - center))
                if dist < span:
                    glow = 0.5 * (1.0 + math.cos(math.pi * dist / float(span)))
                    peak = lerp_hex(heat[0], heat[2], 0.45)
                    color = lerp_hex(pal["line"], peak, glow)
                    bar.append(GLYPHS["heat_full"], style=color)
                else:
                    bar.append(GLYPHS["heat_full"], style=pal["line"])
            self.update(bar)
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
        span = max(width // 3, 12)
        for col in range(width):
            dist = (head - col) % width
            if dist < span:
                t = 1.0 - dist / float(span)
                ramp_pos = t * (len(heat) - 1)
                lo = int(ramp_pos)
                hi = min(len(heat) - 1, lo + 1)
                color = lerp_hex(heat[lo], heat[hi], ramp_pos - lo)
                color = lerp_hex(pal["line"], color, min(1.0, t * 1.4))
                bar.append(GLYPHS["heat_full"], style=color)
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
    """Multi-paragraph prompt editor: Enter sends, Shift+Enter / Alt+Enter / Ctrl+J / \\+Enter adds a newline.

    Up on the first line and Down on the last line walk sent prompt history when not
    navigating inside a multi-line draft. Overriding ``_on_key`` intercepts Enter and
    newline variants before ``TextArea``'s default bindings run.
    """

    class Submitted(Message):
        """Posted when the user presses Enter to send or steer."""

        def __init__(self, text):
            super().__init__()
            self.text = text

    def __init__(self, *args, modifier_probe=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._history = []
        self._cursor = None
        self._modifier_probe = modifier_probe or probe_macos_newline_modifier

    def record_sent(self, text):
        """Remember a sent prompt for Up/Down history recall."""
        clean = str(text or "").strip()
        if clean and (not self._history or self._history[-1] != clean):
            self._history.append(clean)
        self._cursor = None

    def _recall(self, step):
        """Walk ``_history`` by ``step`` (-1 older, +1 newer)."""
        if not self._history:
            return
        if self._cursor is None:
            if step > 0:
                return
            self._cursor = len(self._history)
        self._cursor += step
        if self._cursor >= len(self._history):
            self._cursor = None
            self.load_text("")
        else:
            self._cursor = max(self._cursor, 0)
            self.load_text(self._history[self._cursor])
        self.move_cursor(self.document.end)

    async def _on_key(self, event):
        """Layered newline/submit router: protocol keys -> OS modifier probe -> backslash -> submit."""
        key = str(event.key or "")
        if is_newline_key(key):
            event.prevent_default()
            event.stop()
            self.insert("\n")
            return
        if key == "enter":
            event.prevent_default()
            event.stop()
            if self._modifier_probe():
                self.insert("\n")
                return
            if self.text.rstrip().endswith("\\"):
                stripped = self.text.rstrip()[:-1].rstrip()
                self.load_text(stripped + "\n")
                self.move_cursor(self.document.end)
                return
            self.post_message(self.Submitted(self.text))
            return
        row = self.cursor_location[0]
        if key == "up" and row == 0 and self.selection.is_empty and (not self.text or self._cursor is not None):
            event.prevent_default()
            event.stop()
            self._recall(-1)
            return
        if key == "down" and row == self.document.line_count - 1 and self._cursor is not None:
            event.prevent_default()
            event.stop()
            self._recall(1)
            return
        await super()._on_key(event)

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
            for shell in self.query(".modal-shell-picker, .modal-shell-shortcuts, .modal-shell-settings, .modal-shell-logs"):
                shell.styles.opacity = 0.0
                shell.styles.animate("opacity", value=1.0, duration=EASE)

    def on_click(self, event):
        """Dismiss when clicking outside the centered shell."""
        if event.widget is self:
            self.dismiss(None)

    def action_close_modal(self):
        """Close the modal."""
        self.dismiss(None)


class OptionPickerModal(CenteredModal):
    """Keyboard-first single-column picker backed by ``OptionList``."""

    def __init__(self, title, items, active_id=None, motion="full"):
        super().__init__(motion=motion)
        self._title = title
        self._items = list(items)
        self._active_id = active_id

    def compose(self):
        """Compose title, two-line ``OptionList``, key hints, and Close button."""
        with Vertical(classes="modal-shell-picker"):
            yield Static(self._title, classes="modal-title")
            yield OptionList(id="opt-picker-list", classes="modal-options")
            yield Static("Up/Down move  " + GLYPHS["dot"] + "  Enter select  " + GLYPHS["dot"] + "  Esc close", classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button("Close", id="opt-picker-close", classes="modal-close-btn")

    def on_mount(self):
        """Populate ``OptionList``, highlight the active item, and focus it."""
        super().on_mount()
        olist = self.query_one("#opt-picker-list", OptionList)
        highlight_idx = 0
        for idx, item in enumerate(self._items):
            is_active = item["id"] == self._active_id
            if is_active:
                highlight_idx = idx
            prompt = Text()
            mark = GLYPHS["bullet_done"] + " " if is_active else "  "
            prompt.append(mark + item["label"], style="bold")
            if item.get("hint"):
                prompt.append("\n  " + item["hint"], style="dim")
            olist.add_option(Option(prompt, id=item["id"]))
        if self._items:
            olist.highlighted = highlight_idx
        olist.focus()

    def on_option_list_option_selected(self, event):
        """Dismiss with the chosen item ID and invoke its callback."""
        oid = event.option.id
        item = next((it for it in self._items if it["id"] == oid), None)
        self.dismiss(oid)
        if item and callable(item.get("on_select")):
            item["on_select"](item)

    def on_button_pressed(self, event):
        """Close on Close button."""
        if event.button.id == "opt-picker-close":
            self.dismiss(None)


class TablePickerModal(CenteredModal):
    """Keyboard-first multi-column picker with filter ``Input`` and ``DataTable``."""

    def __init__(self, title, columns, rows, active_id=None, on_select=None, add_label=None, on_add=None, motion="full"):
        super().__init__(motion=motion)
        self._title = title
        self._columns = list(columns)
        self._rows = list(rows)
        self._active_id = active_id
        self._on_select = on_select
        self._add_label = add_label
        self._on_add = on_add
        self._visible_rows = list(rows)

    def compose(self):
        """Compose title, filter input, ``DataTable``, key hints, and footer actions."""
        with Vertical(classes="modal-shell-picker"):
            yield Static(self._title, classes="modal-title")
            yield Input(placeholder="Filter...", id="tbl-filter", classes="modal-filter")
            yield DataTable(id="tbl-picker", classes="modal-table", cursor_type="row")
            yield Static("Up/Down move  " + GLYPHS["dot"] + "  Enter select  " + GLYPHS["dot"] + "  Esc close", classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                if self._add_label:
                    yield Button(self._add_label, id="tbl-add", classes="modal-add-btn")
                yield Button("Close", id="tbl-close", classes="modal-close-btn")

    def on_mount(self):
        """Add columns, populate rows, and focus the table so arrows work immediately."""
        super().on_mount()
        tbl = self.query_one("#tbl-picker", DataTable)
        for col in self._columns:
            tbl.add_column(col)
        self._populate("")
        tbl.focus()

    def _populate(self, query):
        """Rebuild table rows matching ``query`` and highlight active item."""
        tbl = self.query_one("#tbl-picker", DataTable)
        tbl.clear(columns=False)
        needle = query.strip().lower()
        self._visible_rows = []
        active_row = 0
        for row in self._rows:
            hay = " ".join(str(v) for v in row["cells"]).lower()
            if needle and needle not in hay:
                continue
            idx = len(self._visible_rows)
            self._visible_rows.append(row)
            cells = list(row["cells"])
            if row["id"] == self._active_id:
                active_row = idx
                cells[0] = GLYPHS["bullet_done"] + " " + str(cells[0])
            else:
                cells[0] = "  " + str(cells[0])
            tbl.add_row(*cells, key=row["id"])
        if self._visible_rows:
            tbl.move_cursor(row=active_row)

    def on_key(self, event):
        """Let Down from filter jump into the table, and Up at row 0 jump back to filter."""
        focused = self.focused
        if event.key == "down" and isinstance(focused, Input):
            event.stop()
            self.query_one("#tbl-picker", DataTable).focus()
        elif event.key == "up" and isinstance(focused, DataTable):
            if focused.cursor_row == 0:
                event.stop()
                self.query_one("#tbl-filter", Input).focus()

    def on_input_changed(self, event):
        """Filter rows live as the user types."""
        if event.input.id == "tbl-filter":
            self._populate(event.value)

    def on_data_table_row_selected(self, event):
        """Select the highlighted row on Enter or click."""
        row_id = str(event.row_key.value)
        row = next((r for r in self._visible_rows if r["id"] == row_id), None)
        self.dismiss(row_id)
        if row and callable(self._on_select):
            self._on_select(row)

    def on_button_pressed(self, event):
        """Close or launch the optional Add Connection flow."""
        if event.button.id == "tbl-add":
            self.dismiss("__add__")
            if callable(self._on_add):
                self._on_add()
        elif event.button.id == "tbl-close":
            self.dismiss(None)


class SettingsModal(CenteredModal):
    """Unified keyboard-navigable tabbed settings hub."""

    def __init__(self, state, settings, on_update):
        super().__init__(motion=settings.get("motion", "full"))
        self._state = state
        self._settings = settings
        self._on_update = on_update

    def compose(self):
        """Compose ``TabbedContent`` with Appearance, Model, Keys, and Environment."""
        with Vertical(classes="modal-shell-settings"):
            yield Static(GLYPHS["gear"] + " Settings", classes="modal-title")
            with TabbedContent(initial="tab-appearance", classes="settings-tabs"):
                with TabPane("1 Appearance", id="tab-appearance"):
                    with VerticalScroll(classes="settings-pane"):
                        yield Static("THEME", classes="settings-label")
                        yield OptionList(id="set-palette-list", classes="modal-options")
                        yield Static("CONTROL RAIL", classes="settings-label")
                        yield OptionList(id="set-rail-list", classes="modal-options")
                        yield Static("ACTIVITY DENSITY", classes="settings-label")
                        yield OptionList(id="set-density-list", classes="modal-options")
                        yield Static("MOTION LEVEL", classes="settings-label")
                        yield OptionList(id="set-motion-list", classes="modal-options")
                with TabPane("2 Model", id="tab-model"):
                    with VerticalScroll(classes="settings-pane"):
                        yield DataTable(id="set-model-kv", classes="settings-kv", show_header=False)
                        yield Static("ACTIONS", classes="settings-label")
                        yield OptionList(id="set-model-actions", classes="modal-options")
                with TabPane("3 Keys", id="tab-keys"):
                    with VerticalScroll(classes="settings-pane"):
                        yield DataTable(id="set-keys-table", classes="modal-table", cursor_type="row")
                        yield Static("ACTIONS", classes="settings-label")
                        yield OptionList(id="set-keys-actions", classes="modal-options")
                with TabPane("4 Environment", id="tab-env"):
                    with VerticalScroll(classes="settings-pane"):
                        yield DataTable(id="set-env-kv", classes="settings-kv", show_header=False)
            yield Static("Left/Right switch tabs  " + GLYPHS["dot"] + "  Up/Down move  " + GLYPHS["dot"] + "  Enter select  " + GLYPHS["dot"] + "  Esc close", classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button("Close", id="set-close", classes="modal-close-btn")

    def on_mount(self):
        """Populate all 4 tabs and focus the palette list."""
        super().on_mount()
        self._populate_appearance()
        self._populate_model()
        self._populate_keys()
        self._populate_env()
        self.query_one("#set-palette-list", OptionList).focus()

    def _fill_radio_list(self, list_id, options, current):
        """Fill an ``OptionList`` with radio-marked choices."""
        olist = self.query_one("#" + list_id, OptionList)
        olist.clear_options()
        hi = 0
        for idx, (val, label) in enumerate(options):
            mark = GLYPHS["bullet_done"] + " " if val == current else "  "
            if val == current:
                hi = idx
            olist.add_option(Option(mark + label, id=val))
        if options:
            olist.highlighted = hi

    def _populate_appearance(self):
        """Fill Appearance radio lists."""
        self._fill_radio_list(
            "set-palette-list",
            [(k, v["label"]) for k, v in PALETTES.items()],
            self._settings["palette"],
        )
        self._fill_radio_list(
            "set-rail-list",
            [("left", "Left control rail"), ("hidden", "Hidden (toggle with Ctrl+B)")],
            self._settings["rail"],
        )
        self._fill_radio_list(
            "set-density-list",
            [("live", "Live (fold finished lanes)"), ("folded", "Folded (compact)"), ("expanded", "Expanded (keep steps open)")],
            self._settings["density"],
        )
        self._fill_radio_list(
            "set-motion-list",
            [("full", "Full motion"), ("subtle", "Subtle motion"), ("off", "Off")],
            self._settings["motion"],
        )

    def _populate_model(self):
        """Fill Model summary table and action list."""
        from hotfix_harness.conversation.modes import get_mode_spec

        tbl = self.query_one("#set-model-kv", DataTable)
        tbl.add_columns("Setting", "Value")
        tbl.add_row("Active model", self._state["model"])
        tbl.add_row("Mode", get_mode_spec(self._state["mode"])["label"])
        tbl.add_row("Thinking depth", self._state["thinking"])
        acts = self.query_one("#set-model-actions", OptionList)
        acts.add_option(Option("Switch model...", id="open_model"))
        acts.add_option(Option("Switch mode...", id="open_mode"))
        acts.add_option(Option("Switch thinking depth...", id="open_think"))

    def _populate_keys(self):
        """Fill Keys table from real ``describe_credentials`` status."""
        tbl = self.query_one("#set-keys-table", DataTable)
        tbl.add_columns("Credential", "Status", "Source")
        try:
            from hotfix_harness.sovereignty.credentials import describe_credentials

            rows = describe_credentials(cwd=self._state.get("cwd"))
            for row in rows:
                status = ("Set (" + row["hint"] + ")") if row.get("configured") and row.get("hint") else ("Set" if row.get("configured") else "Missing")
                tbl.add_row(str(row.get("name") or ""), status, str(row.get("source") or "-"))
        except Exception:
            tbl.add_row("OPENROUTER_API_KEY", "Unknown", "-")
        acts = self.query_one("#set-keys-actions", OptionList)
        acts.add_option(Option("Add or test model connection...", id="replay_onboarding"))
        acts.add_option(Option("Edit / clear stored credential...", id="edit_credential"))

    def _populate_env(self):
        """Fill Environment key-value table with live session and Shift+Enter layer info."""
        tbl = self.query_one("#set-env-kv", DataTable)
        tbl.add_columns("Property", "Value")
        tbl.add_row("Interface", "hotfix_coder.neo_v5")
        tbl.add_row("Workspace", str(self._state.get("cwd") or "."))
        tbl.add_row("Session ID", str(self._state.get("session_id") or "-"))
        tbl.add_row("Enter / Newline", active_enter_layer_summary())
        tbl.add_row("Reading width", "140 columns max")

    def on_option_list_option_selected(self, event):
        """Handle radio changes and action selections."""
        lid = event.option_list.id
        oid = event.option.id
        if lid == "set-palette-list":
            self._on_update("palette", oid)
            self._populate_appearance()
        elif lid == "set-rail-list":
            self._on_update("rail", oid)
            self._populate_appearance()
        elif lid == "set-density-list":
            self._on_update("density", oid)
            self._populate_appearance()
        elif lid == "set-motion-list":
            self._on_update("motion", oid)
            self._populate_appearance()
        elif lid in ("set-model-actions", "set-keys-actions"):
            self.dismiss("replay_onboarding" if oid.startswith("replay_onboarding") else oid)

    def on_button_pressed(self, event):
        """Close on Close button."""
        if event.button.id == "set-close":
            self.dismiss(None)


class LogsModal(CenteredModal):
    """Centered, filterable ``DataTable`` event log viewer."""

    def __init__(self, entries, motion="full"):
        super().__init__(motion=motion)
        self._entries = list(entries)
        self._visible = list(entries)

    def compose(self):
        """Compose filter input, ``DataTable``, detail box, and Close button."""
        with Vertical(classes="modal-shell-logs"):
            yield Static(GLYPHS["logs"] + " View Logs", classes="modal-title")
            yield Input(placeholder="Filter events...", id="logs-filter", classes="modal-filter")
            yield DataTable(id="logs-table", classes="modal-table", cursor_type="row")
            yield Static("", id="logs-detail", classes="modal-detail")
            yield Static("Up/Down inspect  " + GLYPHS["dot"] + "  Esc close", classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button("Close", id="logs-close", classes="modal-close-btn")

    def on_mount(self):
        """Populate columns and rows and focus the table."""
        super().on_mount()
        tbl = self.query_one("#logs-table", DataTable)
        tbl.add_columns("Time", "Kind", "Message")
        self._populate("")
        tbl.focus()

    def _populate(self, query):
        """Filter log rows by ``query``."""
        tbl = self.query_one("#logs-table", DataTable)
        tbl.clear(columns=False)
        needle = query.strip().lower()
        self._visible = []
        for idx, entry in enumerate(self._entries):
            text = "%s %s %s" % (entry["time"], entry["kind"], entry["message"])
            if needle and needle not in text.lower():
                continue
            self._visible.append(entry)
            tbl.add_row(entry["time"], entry["kind"], entry["message"], key=str(idx))
        if self._visible:
            self.query_one("#logs-detail", Static).update(
                "%s  [%s]  %s" % (self._visible[0]["time"], self._visible[0]["kind"], self._visible[0]["message"])
            )
        else:
            self.query_one("#logs-detail", Static).update("No matching events.")

    def on_input_changed(self, event):
        """Filter log rows live."""
        if event.input.id == "logs-filter":
            self._populate(event.value)

    def on_data_table_row_highlighted(self, event):
        """Update the detail pane as the cursor row moves."""
        idx = event.cursor_row
        if 0 <= idx < len(self._visible):
            entry = self._visible[idx]
            self.query_one("#logs-detail", Static).update(
                "%s  [%s]  %s" % (entry["time"], entry["kind"], entry["message"])
            )

    def on_button_pressed(self, event):
        """Close on Close button."""
        if event.button.id == "logs-close":
            self.dismiss(None)


class ShortcutsModal(CenteredModal):
    """Static, clean two-column shortcut guide grouped by Navigation, Composer, and Panels."""

    def compose(self):
        """Compose grouped shortcut tables and Close button."""
        with Vertical(classes="modal-shell-shortcuts"):
            yield Static(GLYPHS["bolt"] + " Shortcuts", classes="modal-title")
            with VerticalScroll(classes="shortcuts-scroll"):
                for gidx, (heading, rows) in enumerate(SHORTCUT_GROUPS):
                    yield Static(heading.upper(), classes="settings-label")
                    tbl = DataTable(id="sc-tbl-%d" % gidx, classes="settings-kv", show_header=False)
                    tbl.can_focus = False
                    yield tbl
            yield Static("Esc close", classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button("Close", id="sc-close", classes="modal-close-btn")

    def on_mount(self):
        """Populate each shortcut group table."""
        super().on_mount()
        for gidx, (_heading, rows) in enumerate(SHORTCUT_GROUPS):
            tbl = self.query_one("#sc-tbl-%d" % gidx, DataTable)
            tbl.add_columns("Keys", "Action")
            for keys, action in rows:
                tbl.add_row(keys, action)
        self.query_one("#sc-close", Button).focus()

    def on_button_pressed(self, event):
        """Close on Close button."""
        if event.button.id == "sc-close":
            self.dismiss(None)
