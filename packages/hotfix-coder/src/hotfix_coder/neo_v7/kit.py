"""Reusable UI primitives, terminal input guard, and keyboard-first modals for Neo V7."""

import ctypes
import ctypes.util
import math
import os
import random
import subprocess
import sys
import time
from datetime import datetime, timedelta

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.coordinate import Coordinate
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, OptionList, Static, TabbedContent, TabPane, TextArea
from textual.widgets.option_list import Option

from hotfix_coder.neo_v7.i18n import LANGUAGES, localized, relabel, t
from hotfix_coder.neo_v7.tokens import (
    EASE,
    GLYPHS,
    PALETTES,
    SETTLE,
    SHORTCUT_GROUPS,
    SHORTCUT_ROWS,
    SNAP,
    current_keymap,
    shortcut_row_key,
    validate_keymap_change,
    cyclic_gradient,
    get_palette,
    is_newline_key,
    lerp_hex,
    model_chip_label,
    think_chip_label,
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


def native_clipboard_command(platform=None, which=None, environ=None):
    """Return the argv of the OS clipboard writer for this machine, or None.

    macOS uses ``pbcopy``, Windows ``clip``, Wayland ``wl-copy``, and X11 ``xclip`` or
    ``xsel``. Only tools that are actually on ``PATH`` are returned.

    Example: ``native_clipboard_command("darwin", which=lambda name: "/usr/bin/" + name)``
    returns ``["pbcopy"]``.
    """
    import shutil

    platform = platform or sys.platform
    which = which or shutil.which
    environ = os.environ if environ is None else environ
    if platform == "darwin":
        candidates = [["pbcopy"]]
    elif platform.startswith("win"):
        candidates = [["clip"]]
    else:
        candidates = []
        if environ.get("WAYLAND_DISPLAY"):
            candidates.append(["wl-copy"])
        candidates.append(["xclip", "-selection", "clipboard"])
        candidates.append(["xsel", "--clipboard", "--input"])
    for argv in candidates:
        if which(argv[0]):
            return argv
    return None


def copy_native_clipboard(text, command=None, run=None, timeout=2.0):
    """Write ``text`` to the OS clipboard through its native tool; return True on success.

    Textual's ``copy_to_clipboard`` only sends the OSC 52 escape, which macOS Terminal.app
    and several other terminals ignore, so Copy buttons silently did nothing there. This
    fallback always works on a local machine. It never raises: a missing tool, a timeout,
    or a non-zero exit just returns False. ``command`` and ``run`` exist for tests.
    """
    import subprocess

    argv = command if command is not None else native_clipboard_command()
    if not argv:
        return False
    run = run or subprocess.run
    try:
        result = run(
            argv,
            input=str(text).encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return getattr(result, "returncode", 1) == 0


def _applescript_string(text):
    """Quote ``text`` as an AppleScript string literal."""
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def export_folder(home=None):
    """Return where saved chats go: ``~/Downloads``, or the home folder without one."""
    home = home or os.path.expanduser("~")
    downloads = os.path.join(home, "Downloads")
    return downloads if os.path.isdir(downloads) else home


def export_file_path(folder, chat_name, extension, when=None):
    """Return an unused path in ``folder`` for a saved chat.

    The name is built from the chat's name and the time. Only letters, digits,
    ``-`` and ``_`` survive, so a chat name can never reach outside ``folder``. A
    number is added rather than replacing a file that is already there.

    Example::

        export_file_path("/tmp", "Fix the cache!", "md")
        # "/tmp/hotfix-Fix-the-cache-20261225-140509.md"
    """
    kept = [char if char.isalnum() or char in "-_" else " " for char in str(chat_name or "")]
    slug = "-".join("".join(kept).split())[:40].strip("-_") or "chat"
    stamp = (when or datetime.now()).strftime("%Y%m%d-%H%M%S")
    stem = "hotfix-%s-%s" % (slug, stamp)
    path = os.path.join(folder, "%s.%s" % (stem, extension))
    number = 2
    while os.path.exists(path):
        path = os.path.join(folder, "%s-%d.%s" % (stem, number, extension))
        number += 1
    return path


def write_export(folder, chat_name, extension, text):
    """Write ``text`` to a new file in ``folder`` and return its full path.

    The file is opened for exclusive creation, so an existing file is never
    overwritten. Raises ``OSError`` when the folder cannot be written.
    """
    path = export_file_path(folder, chat_name, extension)
    with open(path, "x", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _osascript(lines):
    """Return the ``osascript`` command that runs ``lines`` as one AppleScript."""
    command = ["osascript"]
    for line in lines:
        command += ["-e", line]
    return command


def terminal_window_commands(argv, cwd, environ=None, platform=None, which=None, size=None):
    """Return ``[(label, launcher_argv), ...]`` that open ``argv`` in a new terminal window.

    Candidates are ordered best first and only include launchers whose program is on
    ``PATH``. ``argv`` runs inside ``cwd``.

    - macOS: the terminal you are in (``TERM_PROGRAM``) when it can be scripted
      (iTerm2 through AppleScript, WezTerm and kitty through their CLIs), then
      Terminal.app, which every Mac has. Ghostty and others fall back to Terminal.app.
    - Linux and other Unix: ``$TERMINAL``, ``x-terminal-emulator``, GNOME Terminal,
      Konsole, kitty, WezTerm, then xterm.
    - Windows: Windows Terminal (``wt``), then a new ``cmd`` console.

    ``size`` is ``(columns, rows)`` for the new window. It is set for Terminal.app,
    iTerm2, WezTerm, kitty, Windows Terminal, GNOME Terminal, Konsole, and xterm; the
    others open at their own default size.

    Example: ``terminal_window_commands(["hotfix"], "/repo", platform="darwin",
    environ={}, which=lambda name: name)[0][0] == "Terminal"``.
    """
    import shlex
    import shutil
    import subprocess

    environ = os.environ if environ is None else environ
    platform = platform or sys.platform
    which = which or shutil.which
    shell_line = "cd %s && %s" % (shlex.quote(cwd), shlex.join([str(part) for part in argv]))
    columns, rows = size or (0, 0)
    sized = columns > 0 and rows > 0
    geometry = "%dx%d" % (columns, rows)
    # WezTerm and kitty take the size before the program they run.
    wezterm = ["wezterm"]
    kitty = ["kitty"]
    if sized:
        wezterm += ["--config", "initial_cols=%d" % columns, "--config", "initial_rows=%d" % rows]
        kitty += [
            "-o", "remember_window_size=no",
            "-o", "initial_window_width=%dc" % columns,
            "-o", "initial_window_height=%dc" % rows,
        ]
    wezterm += ["start", "--cwd", cwd, "--"] + list(argv)
    kitty += ["--directory", cwd] + list(argv)
    candidates = []
    if platform == "darwin":
        program = str(environ.get("TERM_PROGRAM") or "")
        if program == "iTerm.app":
            create = "create window with default profile command " + _applescript_string(
                "/bin/sh -lc " + shlex.quote(shell_line)
            )
            script_lines = ['tell application "iTerm2" to ' + create]
            if sized:
                script_lines = [
                    'tell application "iTerm2"',
                    "set newWindow to (%s)" % create,
                    "tell current session of newWindow",
                    "set columns to %d" % columns,
                    "set rows to %d" % rows,
                    "end tell",
                    "end tell",
                ]
            candidates.append(("iTerm2", _osascript(script_lines)))
        elif program == "WezTerm":
            candidates.append(("WezTerm", wezterm))
        elif program == "kitty" or environ.get("KITTY_WINDOW_ID"):
            candidates.append(("kitty", kitty))
        script_lines = ['tell application "Terminal"', "set newTab to do script " + _applescript_string(shell_line)]
        if sized:
            script_lines.append("set number of columns of newTab to %d" % columns)
            script_lines.append("set number of rows of newTab to %d" % rows)
        script_lines += ["activate", "end tell"]
        candidates.append(("Terminal", _osascript(script_lines)))
    elif platform.startswith("win"):
        window_size = ["--size", "%d,%d" % (columns, rows)] if sized else []
        candidates.append(("Windows Terminal", ["wt"] + window_size + ["-d", cwd] + list(argv)))
        command_line = subprocess.list2cmdline([str(part) for part in argv])
        candidates.append(("Command Prompt", ["cmd", "/c", "start", "", "cmd", "/k", command_line]))
    else:
        shell = ["sh", "-c", shell_line]
        preferred = str(environ.get("TERMINAL") or "").strip()
        if preferred:
            candidates.append((preferred, [preferred, "-e"] + shell))
        candidates.append(("x-terminal-emulator", ["x-terminal-emulator", "-e"] + shell))
        gnome = ["--geometry=" + geometry] if sized else []
        konsole = ["-p", "TerminalColumns=%d" % columns, "-p", "TerminalRows=%d" % rows] if sized else []
        xterm = ["-geometry", geometry] if sized else []
        candidates.append(("GNOME Terminal", ["gnome-terminal"] + gnome + ["--"] + shell))
        candidates.append(("Konsole", ["konsole"] + konsole + ["-e"] + shell))
        candidates.append(("kitty", kitty))
        candidates.append(("WezTerm", wezterm))
        candidates.append(("xterm", ["xterm"] + xterm + ["-e"] + shell))
    return [(label, command) for label, command in candidates if which(command[0])]


def open_terminal_window(argv, cwd, environ=None, platform=None, which=None, run=None, size=None):
    """Open ``argv`` (run in ``cwd``) in a new terminal window; return ``(ok, detail)``.

    Tries each launcher from ``terminal_window_commands`` until one starts. ``detail``
    names the terminal on success, or explains why nothing opened, so the caller can
    fall back (Neo copies the command to the clipboard). Never raises. ``run`` starts
    a launcher and exists for tests; by default it is a detached ``subprocess.Popen``
    so closing Neo never closes the new window. ``size`` is ``(columns, rows)``.
    """
    import subprocess

    def _spawn(command):
        subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=not sys.platform.startswith("win"),
        )

    run = run or _spawn
    commands = terminal_window_commands(argv, cwd, environ=environ, platform=platform, which=which, size=size)
    if not commands:
        return False, "No terminal launcher was found on PATH."
    failures = []
    for label, command in commands:
        try:
            run(command)
        except (OSError, subprocess.SubprocessError) as exc:
            failures.append("%s: %s" % (label, exc))
            continue
        return True, label
    return False, "; ".join(failures)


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


# How long after the last key, click, paste, or mouse move the resting interface
# keeps its ambient motion. After this the screen holds still until the next input.
AMBIENT_AWAKE_SECONDS = 30.0


def ambient_awake(running, focused, seconds_since_input):
    """Return True when decorative motion is worth its CPU cost.

    Every ambient frame repaints cells that the terminal must redraw, so a window
    left open for days should cost nothing. A running turn always animates, because
    the motion reports progress. At rest it animates only while the terminal has
    focus and the person touched it within ``AMBIENT_AWAKE_SECONDS``. The time
    limit also covers terminals that never report focus changes.

    Example: ``ambient_awake(False, True, 120.0)`` is False.
    """
    if running:
        return True
    return bool(focused) and seconds_since_input < AMBIENT_AWAKE_SECONDS


class HeatLine(Static):
    """One-row energy bar beneath the header: calm ambient drift at rest, fast sweep while running."""

    def __init__(self, **kwargs):
        super().__init__("", **kwargs)
        self._state = "idle"
        # Single continuous phase across idle and running so state flips never jump the glow.
        self._phase = 0.0
        self._timer = None
        self._idle_timer = None
        self._motion = "full"
        self._palette_name = "flame"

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
                self._timer = self.set_interval(1.0 / 30.0, self._advance)
            elif motion != "full" and self._timer is not None:
                self._timer.stop()
                self._timer = None
        self._sync_idle_timer()
        self._paint()

    def start_run(self):
        """Enter the active running state and start the 30 fps sweep timer in ``full`` motion."""
        self._state = "running"
        self._sync_idle_timer()
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        if self._motion == "full":
            self._timer = self.set_interval(1.0 / 30.0, self._advance)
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
        """Advance the smooth 10 Hz ambient idle drift (+25% over V5)."""
        if self._state != "idle" or not self.is_attached:
            return
        # Resting: hold the last frame so the terminal has nothing to redraw.
        if not getattr(self.app, "ambient_awake_now", True):
            return
        self._phase = (self._phase + 0.0109375) % 1.0
        self._paint()

    def _advance(self):
        """Advance the smooth 30 fps running gradient phase."""
        if self._state != "running" or not self.is_attached:
            return
        self._phase = (self._phase + 0.04) % 1.0
        self._paint()

    def on_resize(self):
        """Repaint to match the new terminal width."""
        self._paint()

    def _paint_cosine_bell(self, width, base_color, span, color_at_glow):
        """Render one smooth cosine bell centered at ``self._phase``."""
        bar = Text(no_wrap=True)
        center = int(self._phase * width)
        for col in range(width):
            dist = min(abs(col - center), width - abs(col - center))
            if dist < span:
                glow = 0.5 * (1.0 + math.cos(math.pi * dist / float(span)))
                bar.append(GLYPHS["heat_full"], style=color_at_glow(glow))
            else:
                bar.append(GLYPHS["heat_full"], style=base_color)
        self.update(bar)

    def _paint(self):
        """Render the current heat line into a Rich ``Text`` object."""
        width = max(int(self.size.width or 80), 10)
        pal = get_palette(self._palette_name)
        heat = pal["heat"]
        if self._state == "idle":
            if self._motion != "full":
                self.update(Text(GLYPHS["heat_full"] * width, style=pal["line"], no_wrap=True))
                return
            peak = lerp_hex(heat[0], heat[2], 0.45)
            self._paint_cosine_bell(
                width,
                pal["line"],
                max(width // 5, 10),
                lambda glow: lerp_hex(pal["line"], peak, glow),
            )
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

        def _heat_at(glow):
            ramp_pos = glow * (len(heat) - 1)
            lo = int(ramp_pos)
            hi = min(len(heat) - 1, lo + 1)
            hue = lerp_hex(heat[lo], heat[hi], ramp_pos - lo)
            return lerp_hex(pal["line"], hue, min(1.0, glow * 1.25))

        self._paint_cosine_bell(width, pal["line"], max(width // 3, 12), _heat_at)


# Thinking pulse motion, per motion setting. Glyphs churn quickly (the "busy" signal)
# while color drifts slowly (the calm part): color is a pure function of cell position
# and time, never random, so nothing strobes. The row spans one stop of the theme's
# five-color loop, so it reads as one color leaning toward the next, and the whole loop
# glides by so that one color's peak follows the previous one after PULSE_PEAK_SECONDS.
PULSE_CELLS = 10
PULSE_TICK_SECONDS = {"full": 0.05, "subtle": 0.12}
PULSE_PEAK_SECONDS = {"full": 2.0, "subtle": 4.0}
PULSE_BIRTH_SECONDS = 0.5


def pulse_stops(palette_name):
    """Return the pulse's closed-loop gradient stops: five or more colors from the theme.

    A theme lists them under ``pulse``. A theme without a list gets its deepest heat, warn,
    ok, ice, and error colors, so every theme travels through five hues of its own.
    """
    pal = get_palette(palette_name)
    listed = pal.get("pulse")
    if listed:
        return tuple(listed)
    return (pal["heat"][0], pal["warn"], pal["ok"], pal["ice"], pal["error"])


def pulse_colors(width, elapsed, palette_name, motion="full"):
    """Return the ``#rrggbb`` color of each of ``width`` pulse cells ``elapsed`` seconds in.

    Pure and deterministic: cell ``x`` sits at ``x / (width * stops)`` along the loop (a
    span of one stop), and the loop drifts right so a new color peaks every
    ``PULSE_PEAK_SECONDS``. Example: with motion off the drift is 0, so every frame
    returns the same colors.
    """
    stops = pulse_stops(palette_name)
    peak = PULSE_PEAK_SECONDS.get(motion)
    drift = 0.0 if peak is None else 1.0 / (peak * len(stops))
    phase = float(elapsed) * drift
    span = float(max(int(width), 1) * len(stops))
    colors = []
    for x in range(int(width)):
        colors.append(cyclic_gradient(x / span - phase, stops))
    return colors


class ThinkingPulse(Static):
    """Crush-style thinking row: churning glyphs under a slowly drifting gradient.

    Layout: ``[10 scramble cells] Thinking...  12s``. The cells ease in left to right
    over ``PULSE_BIRTH_SECONDS``, then their glyphs change every tick while their
    colors come from ``pulse_colors`` (smooth in space and time). The label stays in
    body color with a calm 2 Hz ellipsis. Motion subtle slows both; motion off shows
    static ``Thinking...  12s``.
    """

    _SCRAMBLE_CHARS = "0123456789abcdef\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2591\u2592\u2593"

    def __init__(self, palette_name="flame", motion="full", **kwargs):
        """Initialize the pulse; the clock starts now."""
        super().__init__("", classes="neo-thinking-pulse neo-quiet", **kwargs)
        self._palette_name = palette_name
        self._motion = motion
        self._started = time.monotonic()
        self._timer = None
        self._stopped = False
        self._label = ""

    def on_mount(self):
        """Paint once and start the animation timer when motion is enabled."""
        self._paint()
        self._restart_timer()

    def _restart_timer(self):
        """(Re)start the tick timer at the current motion's rate, or stop it when off."""
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        tick = PULSE_TICK_SECONDS.get(self._motion)
        if tick is not None and not self._stopped and self.is_attached:
            self._timer = self.set_interval(tick, self._paint)
        elif self._motion == "off" and not self._stopped and self.is_attached:
            # Motion off still has to move the seconds, or the wait looks frozen.
            self._timer = self.set_interval(1.0, self._paint)

    def stop(self):
        """Stop the animation timer immediately."""
        self._stopped = True
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None

    def on_unmount(self):
        """Stop the animation timer on removal."""
        self.stop()

    def configure(self, palette_name, motion):
        """Update palette and motion settings."""
        self._palette_name = palette_name
        self._motion = motion
        self._restart_timer()
        self._paint()

    def set_label(self, text):
        """Show ``text`` on the live row and restart the seconds for this step.

        The seconds count from the moment the label changed, so a long command
        reads ``Running: pytest -q  42s``.
        """
        label = str(text or "").strip() or t("Thinking")
        if label != self._label:
            self._label = label
            self._started = time.monotonic()
        self._paint()

    def _paint(self):
        """Render the scramble cells, the label, and elapsed seconds for this moment."""
        if not self.is_attached:
            return
        pal = get_palette(self._palette_name)
        elapsed = max(time.monotonic() - self._started, 0.0)
        seconds = "  %ds" % int(elapsed)
        label = self._label or t("Thinking")
        out = Text(no_wrap=True)
        if self._motion not in PULSE_TICK_SECONDS:
            out.append(label, style=pal["muted"])
            if label == t("Thinking"):
                out.append("...", style=pal["muted"])
            out.append(seconds, style=pal["faint"])
            self.update(out)
            return
        colors = pulse_colors(PULSE_CELLS, elapsed, self._palette_name, self._motion)
        born = int(PULSE_CELLS * elapsed / PULSE_BIRTH_SECONDS)
        for x, color in enumerate(colors):
            if x < born:
                out.append(random.choice(self._SCRAMBLE_CHARS), style=color)
            else:
                out.append(" ")
        if label == t("Thinking"):
            dots = int(elapsed * 2.0) % 4
            out.append(" " + label + "." * dots + " " * (3 - dots), style=pal["body"])
        else:
            out.append(" " + label, style=pal["body"])
        out.append(seconds, style=pal["faint"])
        self.update(out)


class StopLink(Static):
    """Quiet ``\u25a0 Stop`` text control at the right end of the running turn's live row.

    Stop is deliberately not a button and never red: it is muted text that brightens
    to ``paper`` under the pointer, because the Send button must keep meaning Send
    (during a run it steers). A click calls ``app.stop_run``; from then on the link
    reads ``Stopping...`` in ``faint`` and ignores clicks until the turn ends.
    Escape still stops a run, but the link itself never names that key.
    """

    def __init__(self, palette_name="flame", **kwargs):
        """Initialize an idle (not yet stopping, not hovered) link."""
        super().__init__("", classes="neo-stop-link", **kwargs)
        self._palette_name = palette_name
        self._hover = False
        self.stopping = False

    def on_mount(self):
        """Paint the idle label."""
        self.paint()

    def restyle(self, palette_name):
        """Repaint for ``palette_name``."""
        self._palette_name = palette_name
        self.paint()

    def mark_stopping(self):
        """Switch to the ``Stopping...`` label (Stop was requested from any source)."""
        self.stopping = True
        self.paint()

    def paint(self):
        """Render the label for the current hover and stopping state."""
        if not self.is_attached:
            return
        pal = get_palette(self._palette_name)
        out = Text(no_wrap=True)
        if self.stopping:
            out.append(t("Stopping..."), style=pal["faint"])
        else:
            word = pal["paper"] if self._hover else pal["muted"]
            out.append("\u25a0 " + t("Stop"), style=word)
        self.update(out)

    def on_enter(self, event):
        """Brighten under the pointer."""
        self._hover = True
        self.paint()

    def on_leave(self, event):
        """Return to muted when the pointer leaves."""
        self._hover = False
        self.paint()

    def on_click(self, event):
        """Ask the app to stop the running turn (once)."""
        event.stop()
        if self.stopping:
            return
        stop = getattr(self.app, "stop_run", None)
        if callable(stop):
            stop()


class TurnLiveRow(Horizontal):
    """The running turn's last line: a slot for ``ThinkingPulse`` on the left, ``StopLink`` on the right.

    The row lives for the whole turn (mounted as the ``TurnPipe`` live row at turn
    start, removed at turn end), so Stop is always where the activity is. The pulse
    comes and goes inside the slot: it is shown during silence and removed while
    prose streams, leaving only the faint Stop link on the row.
    """

    def __init__(self, palette_name="flame", **kwargs):
        """Initialize an empty-slot row."""
        super().__init__(classes="neo-live-row", **kwargs)
        self._palette_name = palette_name
        self._pending_pulse = None
        self._ready = False
        self._stopping = False

    def compose(self):
        """Compose the pulse slot and the Stop link."""
        yield Horizontal(classes="neo-live-slot")
        yield StopLink(palette_name=self._palette_name)

    def on_mount(self):
        """Attach a pulse that was set before the row mounted, and any early Stop."""
        self._ready = True
        if self._stopping:
            self.mark_stopping()
        if self._pending_pulse is not None:
            pulse = self._pending_pulse
            self._pending_pulse = None
            self.set_pulse(pulse)

    def stop_link(self):
        """Return the row's ``StopLink`` (None before the row has composed)."""
        links = list(self.query(StopLink))
        return links[0] if links else None

    def mark_stopping(self):
        """Show ``Stopping...`` on the Stop link, even if Stop arrives before the row mounts."""
        self._stopping = True
        link = self.stop_link()
        if link is not None:
            link.mark_stopping()

    def set_pulse(self, pulse):
        """Show ``pulse`` in the slot (buffered until the row mounts)."""
        if not self._ready:
            self._pending_pulse = pulse
            return
        self.query_one(".neo-live-slot").mount(pulse)

    def clear_pulse(self, pulse):
        """Remove ``pulse`` from the slot (or forget it if it never mounted)."""
        if self._pending_pulse is pulse:
            self._pending_pulse = None
            return
        if pulse.parent is not None:
            pulse.remove()


class TailSpacer(Static):
    """Blank rows at the end of the transcript that say "this is the end of the chat"."""

    def __init__(self, rows, **kwargs):
        """Build an empty spacer exactly ``rows`` tall."""
        super().__init__("", id="neo-tail-spacer", **kwargs)
        self.styles.height = int(rows)


class BandSpacer(Static):
    """Blank rows standing in for released turns above or below the built band.

    The transcript window keeps one contiguous run of turns built and hides the rest.
    A hidden widget takes no room in layout, so the scrollbar would shrink and the
    reader would see the conversation jump. Each spacer is exactly as tall as the
    turns it stands in for, so the total height never changes and the scrollbar still
    covers the whole conversation.

    A zero-height spacer is hidden rather than kept as an empty box, so it costs no
    layout pass while nothing has been released.
    """

    def __init__(self, spacer_id, **kwargs):
        """Start empty and hidden."""
        super().__init__("", id=spacer_id, **kwargs)
        self._rows = 0
        self.styles.height = 0
        self.display = False

    def set_rows(self, rows):
        """Set the stand-in height and hide the spacer again at zero."""
        self._rows = max(int(rows), 0)
        self.styles.height = self._rows
        self.display = self._rows > 0

    def rows(self):
        """Return the height this spacer is standing in for."""
        return self._rows


# Rows moved per mouse-wheel or trackpad scroll event (Textual's
# ``App.scroll_sensitivity_y``, default 2). This is a permanent UI rule: the smallest
# user-driven line scroll in the Hotfix Coder TUI is one row. PageUp, PageDown, Home,
# End, and scrollbar-track clicks may still move a page or jump. Fast flicks still
# travel because terminals send more events the faster the wheel turns.
WHEEL_LINES = 1.0

# Some terminals emit two wheel events for one physical notch. Those twins arrive
# within a few milliseconds of each other. Dropping the twin keeps one notch at one
# row. A later event, even 40 ms later, is a new notch and still moves one row.
WHEEL_NOTCH_WINDOW_S = 0.03


class WheelGate:
    """Drop the duplicate half of a double-reported wheel notch.

    ``accept(direction, now)`` returns True when the event should move the view
    by ``WHEEL_LINES``, and False when it is the twin of the event just accepted
    in the same direction. Direction changes always pass, so a reverse flick is
    never swallowed.

    Example::

        gate = WheelGate()
        gate.accept("up", 1.00)   # True
        gate.accept("up", 1.01)   # False, same notch
        gate.accept("up", 1.20)   # True, later notch
    """

    def __init__(self, window_s=WHEEL_NOTCH_WINDOW_S):
        """Start with no previous wheel event."""
        self.window_s = float(window_s)
        self._last_dir = None
        self._last_ts = None
        self._armed = False

    def accept(self, direction, now):
        """Return True when this wheel event should scroll, False when it is a twin."""
        direction = str(direction or "")
        now = float(now)
        twin = (
            self._armed
            and self._last_dir == direction
            and self._last_ts is not None
            and (now - self._last_ts) <= self.window_s
        )
        self._last_dir = direction
        self._last_ts = now
        if twin:
            # The twin is consumed. The next event, even in the same direction, is new.
            self._armed = False
            return False
        self._armed = True
        return True


def apply_one_row_scroll(app):
    """Give ``app`` the permanent one-row wheel step and a fresh notch gate.

    Call this from every Hotfix Coder TUI ``__init__``. Textual's default is two
    rows per event, which a double-reporting terminal turns into a four-row jump.
    """
    app.scroll_sensitivity_y = WHEEL_LINES
    app._wheel_gate = WheelGate()


def accept_wheel_event(app, event):
    """Return False when ``event`` is a duplicate wheel notch that should be ignored.

    Non-wheel events always return True. The first event of a notch returns True
    and is forwarded as usual. The twin returns False so the caller can drop it
    before any scrollable widget sees it.
    """
    name = type(event).__name__
    if name == "MouseScrollUp":
        direction = "up"
    elif name == "MouseScrollDown":
        direction = "down"
    else:
        return True
    if getattr(event, "is_forwarded", False):
        return True
    gate = getattr(app, "_wheel_gate", None)
    if gate is None:
        return True
    stamp = getattr(event, "time", None)
    if stamp is None:
        stamp = time.monotonic()
    return gate.accept(direction, stamp)


class TranscriptScroll(VerticalScroll):
    """Transcript scroller that follows the action unless the person scrolls away.

    Following is a flag driven only by user intent, never by content growth:

    - Sending a message (``resume_follow``) turns it on and jumps to the end.
    - While on, every growth in virtual height (new widgets, streamed text, Markdown
      reflow) scrolls to the end after layout, so the newest text is always visible.
    - Any upward user scroll (wheel, PageUp, Home, Up, scrollbar drag upward) turns it
      off, so reading older content is never interrupted.
    - A downward user scroll that brings any of the empty tail-pad lines into view
      turns it back on.

    Wheel steps are one row per accepted event (``WHEEL_LINES``, applied by the app
    through ``scroll_sensitivity_y``) and never animated. The app drops the twin
    event some terminals emit for one notch, so the smallest wheel move stays one
    row.

    The tail pad is a real ``TailSpacer`` widget kept as the last child, not bottom
    padding: Textual draws a scroll container's padding as a fixed blank band that
    content never scrolls into, so padding would steal ``TAIL_PAD`` rows from the
    reader even while they scroll through history. The spacer is content, so it is
    only visible at the very end. Callers therefore add entries with ``mount_entry``
    (which mounts before the spacer) and clear with ``clear_entries`` (which keeps it).

    ``on_follow_change(follow)`` lets the app show or hide the Jump to latest pill.

    A widget with ``is_crown`` set (the welcome wordmark) sits above the upper band
    spacer. It is not a turn: the window never releases it, clearing the chat keeps
    it, and ``crown_rows`` lets the window arithmetic skip over it.
    """

    TAIL_PAD = 7

    def __init__(self, *children, on_follow_change=None, **kwargs):
        """Start in follow mode."""
        super().__init__(*children, **kwargs)
        self.follow = True
        self._on_follow_change = on_follow_change
        self._spacer = TailSpacer(self.TAIL_PAD)
        # The two stand-ins for released turns, one at each end of the built band.
        self.band_above = BandSpacer("neo-band-above")
        self.band_below = BandSpacer("neo-band-below")
        # Called after the reader scrolls. The app sets this to schedule one window
        # slice; the watcher never does window work inline, so a scroll step stays
        # cheap no matter how long the conversation is.
        self.on_scroll = None

    def on_mount(self):
        """Append the two band spacers and the tail spacer after any composed children."""
        self.mount(self.band_above)
        self.mount(self.band_below)
        self.mount(self._spacer)

    def watch_scroll_y(self, old_value, new_value):
        """Repaint the scrollbar, then hand the new position to the app's window hook."""
        super().watch_scroll_y(old_value, new_value)
        if round(old_value) == round(new_value):
            return
        if callable(self.on_scroll):
            self.on_scroll()

    def mount_entry(self, widget):
        """Mount ``widget`` as the newest transcript entry (just above the lower band spacer)."""
        if self.band_below.parent is self:
            self.mount(widget, before=self.band_below)
        elif self._spacer.parent is self:
            self.mount(widget, before=self._spacer)
        else:
            self.mount(widget)
        return widget

    def mount_crown(self, widget):
        """Mount ``widget`` at the very top, above the upper band spacer."""
        if self.band_above.parent is self:
            self.mount(widget, before=self.band_above)
        else:
            self.mount(widget)
        return widget

    def crown_rows(self):
        """Return how many rows the crown takes above the first transcript entry."""
        rows = 0
        for child in self.children:
            if getattr(child, "is_crown", False) and child.display:
                margin = child.styles.margin
                rows += child.outer_size.height + margin.top + margin.bottom
        return rows

    def _entries(self):
        """Return every child that is a transcript entry: not a spacer and not the crown."""
        spacers = (self.band_above, self.band_below, self._spacer)
        return [
            child
            for child in self.children
            if child not in spacers and not getattr(child, "is_crown", False)
        ]

    def band_turns(self):
        """Return the turn widgets the window is currently keeping, in transcript order."""
        return self._entries()

    def set_band_rows(self, above, below):
        """Set both stand-in heights from the released turns on each side."""
        self.band_above.set_rows(above)
        self.band_below.set_rows(below)

    def clear_entries(self):
        """Remove every transcript entry but keep the crown and the spacers."""
        for child in self._entries():
            child.remove()

    def set_tail_pad(self, visible):
        """Show or hide the tail spacer (hidden under the welcome card, which has no tail)."""
        self._spacer.display = bool(visible)

    def _set_follow(self, value):
        """Update the follow flag and notify the app only on a real change."""
        value = bool(value)
        if value == self.follow:
            return
        self.follow = value
        if callable(self._on_follow_change):
            self._on_follow_change(value)

    def tail_pad_visible(self):
        """Return True when any of the bottom padding rows are inside the viewport."""
        return (self.max_scroll_y - self.scroll_y) < self.TAIL_PAD

    def follow_tail(self):
        """Scroll to the end (after the next layout pass) when following."""
        if self.follow:
            self.scroll_end(animate=False)

    def resume_follow(self):
        """Turn following on and jump to the end (used on submit and Jump to latest)."""
        self._set_follow(True)
        self.scroll_end(animate=False)

    def park_top(self):
        """Show the top without following (the welcome card): nothing is live yet, so no
        Jump to latest pill either. The next ``resume_follow`` (first send) un-parks."""
        self.follow = False
        self.scroll_home(animate=False)

    def watch_virtual_size(self, old_size, new_size):
        """Content grew or reflowed: keep the newest rows visible when following."""
        if self.follow and new_size.height != old_size.height:
            self.scroll_end(animate=False)

    def _user_moved_up(self):
        """An upward user scroll always releases follow."""
        self._set_follow(False)

    def _user_moved_down(self):
        """A downward user scroll re-arms follow once a tail-pad row is visible."""
        self.call_after_refresh(self._rearm_if_at_tail)

    def _rearm_if_at_tail(self):
        """Resume following when the viewport reaches the bottom padding."""
        if self.tail_pad_visible():
            self._set_follow(True)

    def _on_mouse_scroll_up(self, event):
        """Wheel up: scroll and release follow."""
        super()._on_mouse_scroll_up(event)
        self._user_moved_up()

    def _on_mouse_scroll_down(self, event):
        """Wheel down: scroll and maybe re-arm follow."""
        super()._on_mouse_scroll_down(event)
        self._user_moved_down()

    def _on_scroll_to(self, message):
        """Scrollbar drag: direction decides release or re-arm."""
        before = self.scroll_y
        super()._on_scroll_to(message)
        target = getattr(message, "y", None)
        if target is not None and target < before:
            self._user_moved_up()
        else:
            self._user_moved_down()

    def _on_scroll_up(self, event):
        """Scrollbar track click above the thumb (page up)."""
        super()._on_scroll_up(event)
        self._user_moved_up()

    def _on_scroll_down(self, event):
        """Scrollbar track click below the thumb (page down)."""
        super()._on_scroll_down(event)
        self._user_moved_down()

    def action_scroll_up(self):
        """Up key while the transcript is focused."""
        super().action_scroll_up()
        self._user_moved_up()

    def action_page_up(self):
        """PageUp while the transcript is focused."""
        super().action_page_up()
        self._user_moved_up()

    def action_scroll_home(self):
        """Home while the transcript is focused."""
        super().action_scroll_home()
        self._user_moved_up()

    def action_scroll_down(self):
        """Down key while the transcript is focused."""
        super().action_scroll_down()
        self._user_moved_down()

    def action_page_down(self):
        """PageDown while the transcript is focused."""
        super().action_page_down()
        self._user_moved_down()

    def action_scroll_end(self):
        """End while the transcript is focused resumes following."""
        self.resume_follow()


class NeoGauge(Static):
    """One-row context usage bar that warms as it fills."""

    def __init__(self, **kwargs):
        super().__init__("", **kwargs)
        self._used = 0
        self._limit = 128000
        self._palette_name = "flame"

    def set_usage(self, used, limit, palette_name="flame"):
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

    # TextArea already binds Cut (ctrl+x / cmd+x) and Copy (ctrl+c / cmd+c), and both
    # route through ``app.copy_to_clipboard`` (native clipboard included). Cmd+A selects
    # all; Ctrl+A keeps its terminal meaning (start of line). Cmd keys only arrive in
    # terminals that forward them (kitty, WezTerm, Ghostty, iTerm2 with CSI u);
    # macOS Terminal.app keeps Cmd+X / Cmd+C / Cmd+A for its own menu.
    BINDINGS = [
        Binding("super+a", "select_all", "Select all", show=False),
    ]

    class Submitted(Message):
        """Posted when the user presses Enter to send or steer."""

        def __init__(self, text):
            super().__init__()
            self.text = text

    class FilesDropped(Message):
        """Posted when a paste is one or more existing file paths."""

        def __init__(self, paths):
            super().__init__()
            self.paths = list(paths or [])

    class ClipboardImageRequested(Message):
        """Posted when an empty paste may mean the clipboard holds an image.

        Terminals often send no text when the clipboard holds a screenshot and
        no text. The app then reads the OS clipboard itself. Ordinary text
        paste, including Ctrl+V, stays a text paste.
        """

        def __init__(self):
            super().__init__()

    def __init__(self, *args, modifier_probe=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._history = []
        self._cursor = None
        self._modifier_probe = modifier_probe or probe_macos_newline_modifier
        # Set by the app to ``engine.mask_secrets`` so a pasted key never lands in the box.
        self.mask_fn = None

    async def _on_paste(self, event):
        """Turn a dropped path or an empty image paste into an attachment, else mask keys.

        A terminal delivers a file drop as pasted text. When every token is an
        existing file, the path must not land in the box: the app stages a chip
        instead. An empty paste is how several terminals report a clipboard
        image. ``prevent_default`` stops ``TextArea._on_paste`` from also
        inserting the text, because Textual skips the rest of the handler chain
        once the default action is prevented.
        """
        from hotfix_coder.neo_v7.attachments import parse_dropped_paths

        paths = parse_dropped_paths(event.text)
        if paths:
            event.prevent_default()
            event.stop()
            self.post_message(self.FilesDropped(paths))
            return
        if not str(event.text or "").strip():
            event.prevent_default()
            event.stop()
            self.post_message(self.ClipboardImageRequested())
            return
        if callable(self.mask_fn):
            event.text = self.mask_fn(event.text)
        # Textual then runs ``TextArea._on_paste`` itself; calling super() here would insert twice.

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
        if key == "backspace" and self.text == "":
            remover = getattr(self.app, "remove_last_attachment", None)
            if callable(remover) and remover():
                event.prevent_default()
                event.stop()
                return
        if is_newline_key(key):
            event.prevent_default()
            event.stop()
            self.insert("\n")
            return
        if self._command_list_open():
            if key in ("up", "down", "tab", "escape", "enter"):
                event.prevent_default()
                event.stop()
                handler = getattr(self.app, "handle_command_list_key", None)
                if callable(handler) and handler(key):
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

    def _command_list_open(self):
        """Return True when the slash command list is showing."""
        checker = getattr(self.app, "command_list_open", None)
        return bool(callable(checker) and checker())

    def on_focus(self):
        """Highlight the outer composer box on focus."""
        if self.parent and self.parent.parent:
            self.parent.parent.add_class("focused")

    def on_blur(self):
        """Clear the focus highlight when leaving the composer."""
        if self.parent and self.parent.parent:
            self.parent.parent.remove_class("focused")


class NeoInput(Input):
    """Text field that does not highlight its content when it receives focus.

    Textual's ``Input`` selects everything on focus (``select_on_focus``), including
    focus the app hands over when a page opens, which shows as a highlight nobody made.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("select_on_focus", False)
        super().__init__(*args, **kwargs)


# How many opacity steps a pop-up fade takes. Six steps over EASE reads as a smooth
# fade and costs six cheap repaints.
FADE_STEPS = 6


def refresh_text_backgrounds(root):
    """Make ``root`` and every widget inside it recompute the color painted behind its text.

    Textual works out the background behind a widget's text once, from the backgrounds
    and opacities of the widget and its ancestors, and keeps that answer until the
    stylesheet touches the widget again. An inline style change on an ancestor does not
    count, so after an opacity fade the text kept the dark color it was first painted
    on and looked highlighted. ``notify_style_update`` is Textual's own "your styles
    changed" hook and drops the kept answer.
    """
    for node in root.walk_children(with_self=True):
        node.notify_style_update()
        node.refresh()


def fade_in(widget, duration=EASE, steps=FADE_STEPS):
    """Fade ``widget`` in from invisible to fully visible with correct text colors.

    This is the only supported way to fade a container in Neo V7. Never call
    ``styles.animate("opacity", ...)`` on a container: every label inside it is then
    painted on a stale dark background (see ``refresh_text_backgrounds``).

    A timer steps the opacity. After each step the text backgrounds under ``widget``
    are recomputed, so every frame is right, and the last step always lands on an
    opacity of exactly 1.0. The timer belongs to ``widget``, so it stops by itself if
    the widget is removed mid-fade.

    Example::

        fade_in(self.query_one("#onb-shell"), duration=0.25)
    """
    state = {"step": 0, "timer": None}
    widget.styles.opacity = 0.0

    def _tick():
        state["step"] += 1
        finished = state["step"] >= steps
        widget.styles.opacity = 1.0 if finished else state["step"] / float(steps)
        refresh_text_backgrounds(widget)
        if finished and state["timer"] is not None:
            state["timer"].stop()

    state["timer"] = widget.set_interval(duration / float(steps), _tick)


class CenteredModal(ModalScreen):
    """Consistent centered, rounded modal base that closes on Escape or backdrop click.

    Modals hold no conversation content, so text selection is off for the whole screen.
    """

    ALLOW_SELECT = False

    BINDINGS = [
        Binding("escape", "close_modal", "Close", priority=True),
    ]

    def __init__(self, motion="full"):
        super().__init__()
        self._motion = motion

    def on_mount(self):
        """Mark a narrow window, then fade in gently in ``full`` motion.

        A pushed modal is its own screen, so the main screen's ``narrow`` class
        does not reach it. Copy the class here so 80-column rules still apply.
        """
        width = int(getattr(self.app.size, "width", 120) or 120)
        if width < 120:
            self.add_class("narrow")
        if self._motion == "full":
            for shell in self.query(".modal-shell-picker, .modal-shell-models, .modal-shell-shortcuts, .modal-shell-settings, .modal-shell-logs"):
                fade_in(shell)

    def on_click(self, event):
        """Dismiss when clicking outside the centered shell."""
        if event.widget is self:
            self.dismiss(None)

    def action_close_modal(self):
        """Close the modal."""
        self.dismiss(None)


def filter_app_commands(prefix, actions=None, modes=None):
    """Return command rows whose slash spelling starts with ``prefix``.

    ``prefix`` is the composer text, including the leading ``/``. A space means
    the person is typing a value, so the list stays closed. Mode commands are
    appended after the registry.

    Example::

        filter_app_commands("/mo")  # rows for /model and /mode
    """
    text = str(prefix or "")
    if not text.startswith("/") or " " in text:
        return []
    needle = text.lower()
    if actions is None:
        from hotfix_coder.neo_v7.tokens import APP_ACTIONS

        actions = APP_ACTIONS
    rows = []
    for row in actions:
        for command in row.get("slash") or []:
            if command.startswith(needle):
                rows.append(
                    {
                        "command": command,
                        "label": row.get("label") or command,
                        "hint": row.get("hint") or "",
                        "id": row.get("id") or "",
                    }
                )
    for mode in modes or []:
        command = "/" + str(mode.get("id") or "")
        if command.startswith(needle):
            rows.append(
                {
                    "command": command,
                    "label": mode.get("label") or command,
                    "hint": mode.get("hint") or "",
                    "id": "mode:" + str(mode.get("id") or ""),
                }
            )
    return rows


def unknown_command_text(typed, commands):
    """Return the unknown-command line, with a close match when one exists."""
    import difflib

    word = str(typed or "").split()[0] if str(typed or "").strip() else "/"
    matches = difflib.get_close_matches(word, list(commands or []), n=1, cutoff=0.5)
    if matches:
        return t("Unknown command %(typed)s. Did you mean %(match)s? Type / to see every command.", typed=word, match=matches[0])
    return t("Unknown command %(typed)s. Type / to see every command.", typed=word)


def format_help_text(actions=None):
    """Return ``/help`` grouped by task, with shortcuts, from the action registry."""
    rows = list(actions or [])
    lines = [t("Open the Menu, or type / to see every command.")]
    groups = []
    for row in rows:
        group = row.get("group") or "Help"
        if group not in groups:
            groups.append(group)
    for group in groups:
        lines.append("")
        headings = {
            "Chats": t("Chats"),
            "Model and mode": t("Model and mode"),
            "Your work": t("Your work"),
            "Look and feel": t("Look and feel"),
            "Keys and tools": t("Keys and tools"),
            "Help": t("Help"),
        }
        lines.append(headings.get(group) or group)
        for row in rows:
            if (row.get("group") or "Help") != group:
                continue
            slash = (row.get("slash") or [""])[0]
            keys = row.get("keys") or ""
            label = t(row.get("label") or "")
            hint = t(row.get("hint") or "")
            piece = label
            if slash:
                piece += "  " + slash
            if keys:
                piece += "  " + keys
            if hint:
                piece += "  " + hint
            lines.append(piece)
    return "\n".join(lines)


def format_info_report(facts):
    """Return the ``/info`` lines from a plain facts dict.

    The dict is gathered by the app so this formatter can be tested with a fake.
    """
    facts = facts or {}
    lines = [
        t("Hotfix Coder %(version)s", version=facts.get("coder_version") or "?"),
        t("Harness %(label)s (%(id)s)", label=facts.get("harness_label") or "?", id=facts.get("harness_id") or "?"),
        t("Model %(provider)s / %(model)s", provider=facts.get("provider") or "?", model=facts.get("model") or "?"),
        t("Thinking %(level)s", level=facts.get("thinking") or "?"),
        t("Mode %(mode)s", mode=facts.get("mode") or "?"),
        t("Workspace %(path)s", path=facts.get("workspace") or "?"),
        t("Hotfix home %(path)s", path=facts.get("home") or "?"),
        t("Settings %(path)s", path=facts.get("settings") or "?"),
        t("Chats saved in %(path)s", path=facts.get("chats") or "?"),
        t("Language %(language)s, theme %(theme)s", language=facts.get("language") or "?", theme=facts.get("theme") or "?"),
        t("Python %(python)s, Textual %(textual)s", python=facts.get("python") or "?", textual=facts.get("textual") or "?"),
        t("Web search key: %(state)s", state=facts.get("search_key") or t("not saved")),
        t("MCP servers %(mcp)s, skills %(skills)s", mcp=facts.get("mcp") or "0", skills=facts.get("skills") or "0"),
    ]
    return "\n".join(lines)


def activity_label(name, detail=""):
    """Return a short present-tense phrase for a running tool.

    ``name`` is the tool name from either family (``read`` or ``file_read``).
    ``detail`` is the short argument text the interface already has.

    Example::

        activity_label("file_read", "tasks.py")  # "Reading tasks.py"
    """
    tool = str(name or "").strip().lower()
    text = str(detail or "").strip()
    first = text.split()[0] if text else ""
    base = os.path.basename(first) if first else ""
    short = text[:50]
    if tool in ("read", "file_read", "read_file"):
        return t("Reading %(name)s", name=base or text or tool)
    if tool in ("search", "grep", "find", "file_search", "search_files"):
        return t("Searching for %(detail)s", detail=short or tool)
    if tool in ("edit", "file_edit"):
        return t("Editing %(name)s", name=base or text or tool)
    if tool in ("write", "file_write", "write_file"):
        return t("Writing %(name)s", name=base or text or tool)
    if tool in ("shell", "bash", "bash_scoped", "run", "run_command"):
        return t("Running: %(detail)s", detail=short or tool)
    if tool in ("web_search", "search_web"):
        return t("Searching the web: %(detail)s", detail=short or tool)
    if tool in ("web_fetch", "fetch"):
        host = text
        if "://" in text:
            host = text.split("://", 1)[1]
        host = host.split("/", 1)[0] or text or tool
        return t("Reading %(name)s", name=host)
    if tool in ("delegate", "delegate_task"):
        return t("Starting a helper: %(detail)s", detail=short or tool)
    if tool in ("job", "wait", "job_wait"):
        return t("Waiting for a running command")
    return t("Working: %(name)s", name=tool or "tool")


class CommandList(Vertical):
    """Small list of matching slash commands shown above the composer."""

    def __init__(self, **kwargs):
        super().__init__(id="neo-command-list", **kwargs)
        self._rows = []
        self._index = 0
        self.display = False

    def compose(self):
        """Compose the highlighted command rows."""
        yield Static("", id="neo-command-rows")

    def set_rows(self, rows):
        """Replace the visible rows and reset the highlight to the first one."""
        self._rows = list(rows or [])
        self._index = 0
        self.display = bool(self._rows)
        self._paint()

    def move(self, step):
        """Move the highlight by ``step`` rows, wrapping at the ends."""
        if not self._rows:
            return
        self._index = (self._index + int(step)) % len(self._rows)
        self._paint()

    def current(self):
        """Return the highlighted row, or ``None`` when the list is empty."""
        if not self._rows:
            return None
        return self._rows[self._index]

    def _paint(self):
        """Draw each command and its one-line hint."""
        lines = []
        for idx, row in enumerate(self._rows):
            mark = ">" if idx == self._index else " "
            hint = t(row.get("hint") or "") if row.get("hint") else ""
            lines.append("%s %s  %s" % (mark, row.get("command") or "", hint))
        for widget in self.query("#neo-command-rows"):
            widget.update("\n".join(lines))


class AttachmentTray(Horizontal):
    """One row of removable attachment chips, hidden while the draft has none.

    The tray sits inside the composer box, above the text. ``set_items`` rebuilds
    the chips from the app's attachment records. A chip that is still being read
    ends with ``reading...`` instead of the remove mark, and a chip the model
    could not read takes the ``-failed`` class.
    """

    def __init__(self, **kwargs):
        super().__init__(id="neo-attach-tray", **kwargs)
        self.display = False
        self._items = []

    def set_items(self, attachments):
        """Replace the chips with ``attachments`` and hide the tray when the list is empty."""
        from hotfix_coder.neo_v7.attachments import short_attachment_name

        self._items = list(attachments or [])
        self.display = bool(self._items)
        for child in list(self.children):
            child.remove()
        for item in self._items:
            number = int(item.get("number") or 0)
            label = str(item.get("label") or "")
            name = short_attachment_name(item.get("name") or "")
            status = str(item.get("status") or "")
            if status == "reading":
                caption = "%s %s  %s" % (label, name, t("reading..."))
            else:
                caption = "%s %s  x" % (label, name)
            classes = "neo-attach-chip"
            if status == "failed":
                classes += " -failed"
            button = Button(caption, id="neo-attach-%d" % number, classes=classes)
            button.tooltip = t("Remove")
            self.mount(button)


class NewChatConfirmModal(CenteredModal):
    """Ask before starting a new chat. Dismisses ``here``, ``window``, or ``None``."""

    def compose(self):
        """Compose the question, the saved-chat line, and the three buttons."""
        with Vertical(classes="modal-shell-shortcuts"):
            yield Static(t("Start a new chat?"), classes="modal-title")
            yield Static(t("Your current chat is saved and stays in History."))
            with Horizontal(classes="modal-footer -tall"):
                yield Button(t("Yes, start new chat"), id="new-chat-yes", classes="neo-pipe-btn")
                yield Button(t("Open in a new window"), id="new-chat-window", classes="neo-pipe-btn")
                yield Button(t("Cancel"), id="new-chat-cancel", classes="neo-pipe-btn")

    def on_mount(self):
        """Focus Yes, so Enter starts the new chat."""
        super().on_mount()
        self.query_one("#new-chat-yes", Button).focus()

    def on_button_pressed(self, event):
        """Return the chosen action."""
        bid = event.button.id or ""
        if bid == "new-chat-yes":
            self.dismiss("here")
        elif bid == "new-chat-window":
            self.dismiss("window")
        else:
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
            yield Static(t("Up/Down move") + "  " + GLYPHS["dot"] + "  " + t("Enter select"), classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button(t("Close"), id="opt-picker-close", classes="modal-close-btn")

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


def carried_model(engine):
    """Return the provider and model ids a harness switch should carry.

    The session config holds the id the person selected. ``current_model()``
    may rewrite a saved custom host onto a first-class catalog id, and a frozen
    harness then looks up a different entry and a different key. Carry the raw
    ids. Fall back to ``current_model()`` only when the config names neither.

    Returns ``{"default_provider", "default_model"}``, or ``{}`` when nothing
    is known.

    Example::

        carried_model(engine)["default_provider"]   # "cerebras-ai"
    """
    config = getattr(getattr(engine, "session", None), "config", None) or {}
    provider = str(config.get("default_provider") or "").strip()
    model = str(config.get("default_model") or "").strip()
    if provider and model:
        return {"default_provider": provider, "default_model": model}

    current = {}
    getter = getattr(engine, "current_model", None)
    if callable(getter):
        try:
            current = getter() or {}
        except Exception:
            current = {}
    provider = str(current.get("provider") or "").strip()
    model = str(current.get("model") or "").strip()
    if provider and model:
        return {"default_provider": provider, "default_model": model}
    return {}


def running_harness(engine):
    """Return ``{"id", "label", "version"}`` of the harness answering in ``engine``.

    A hosted engine (``engine_client.RemoteEngine``) carries its own identity,
    plus ``path`` for the folder it was imported from. Anything else runs the
    installed harness, so the installed constants answer.

    Example::

        running_harness(engine)["label"]   # "NEO-03A"
    """
    harness = getattr(engine, "harness", None)
    if isinstance(harness, dict):
        return harness
    from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__

    label = HARNESS_GENERATION
    try:
        from hotfix_harness.neo.profile_stamp import stamped_profile
        profile = stamped_profile()
        if profile and profile != HARNESS_ID and profile != "neo-05":
            label = "%s (%s)" % (HARNESS_GENERATION, HARNESS_ID.upper())
    except Exception:
        label = HARNESS_GENERATION
    return {"id": HARNESS_ID, "label": label, "version": __version__}


def _harness_summary(engine=None):
    """Return the Settings line for the harness: running generation, plus the pin when it differs.

    Example: ``NEO-03A`` or ``NEO-03A (pinned: neo-03c)``. The pin is what the
    next plain ``hotfix`` launch runs, so the two differ right after a pick that
    only takes effect on restart, or when another window changed the pin.
    """
    try:
        from hotfix_harness.generations import effective_pin

        running = running_harness(engine)
        pinned = effective_pin()
    except Exception:
        return "-"
    if pinned == running["id"]:
        return running["label"]
    return "%s (%s: %s)" % (running["label"], t("pinned"), pinned)


def format_self_report(engine):
    """Return the Neo V7 ``/self`` notice: running identity plus the customize footer.

    Neo V7 must not import ``hotfix_coder.interface``, so this rebuilds the same
    identity facts classic ``/self`` prints, then adds the three-speed map.
    """
    from hotfix_coder import __version__ as coder_version
    from hotfix_harness.tools.common import coder_package_root, harness_package_root
    from hotfix_harness.tools.introspect import build_self_introspection_report

    running = running_harness(engine)
    # A hosted harness is another tree in another process, so the installed
    # introspection cannot describe it; its own identity and folder can.
    hosted = isinstance(getattr(engine, "harness", None), dict)
    session = None if hosted else getattr(engine, "session", None)
    identity = {}
    if hosted:
        identity = {"harness_version": running.get("version") or "?"}
    elif session is not None:
        try:
            report = build_self_introspection_report(session, section="summary")
            identity = report.get("identity") or {}
        except Exception as exc:
            identity = {"error": "%s: %s" % (type(exc).__name__, exc)}
    engine_root = running.get("path") or harness_package_root()
    coder_root = coder_package_root() or ""
    lines = [
        "Harness %s (%s)" % (running["label"], running["id"]),
        "hotfix-harness %s | hotfix-coder %s" % (identity.get("harness_version", "?"), coder_version),
        "Engine %s" % engine_root,
        "Interface %s" % coder_root,
    ]
    git_state = identity.get("git_state") or ""
    if git_state:
        dirty = " (uncommitted changes)" if identity.get("git_dirty") else ""
        lines.append("Build %s%s" % (git_state, dirty))
    if identity.get("error"):
        lines.append("Identity unavailable: %s" % identity["error"])
    lines.extend([
        "",
        t("Customize: /customize"),
        t("Changes that apply immediately") + ": " + t("Skills, MCP servers, identity files, and themes. These apply without restarting Hotfix."),
        t("Changes that need a restart") + ": " + t("Copy a harness, edit the copy, test it, then turn it on. Hotfix must restart."),
        t("Switching harness generations") + ": " + t("Pick a named harness generation with /harness or the harness badge."),
        t("Ask Hotfix in this chat. This tab only shows what is installed."),
    ])
    return "\n".join(lines)


def customize_inventory_rows(engine):
    """Return read-only Customize-tab rows for the running session.

    Each row is ``(label, value)``. Missing engine data becomes ``-`` rather
    than raising, so Settings still opens on a fixture or a half-started app.
    """
    from hotfix_harness.generations import effective_pin
    from hotfix_harness.prompt.assemble import IDENTITY_REFERENCE_DOCS, identity_doc_source
    from hotfix_harness.tools.introspect import build_self_introspection_report

    session = getattr(engine, "session", None) if engine is not None else None
    home_dir = getattr(session, "home_dir", None)
    rows = []
    identity = {}
    extensions = {}
    versions = {}
    # The installed introspection cannot look inside a hosted harness, so its
    # skills and servers read as unknown (``-``) rather than as none.
    hosted = isinstance(getattr(engine, "harness", None), dict)
    if hosted:
        from hotfix_harness.tools.common import coder_package_root

        identity = {
            "active_build_source": engine.harness.get("path"),
            "coder_source_root": coder_package_root(),
        }
    elif session is not None:
        try:
            summary = build_self_introspection_report(session, section="summary")
            identity = summary.get("identity") or {}
            extensions = summary.get("extensions_summary") or {}
        except Exception:
            identity = {}
            extensions = {}
        try:
            versions = build_self_introspection_report(session, section="versions")
        except Exception:
            versions = {}

    rows.append((t("Harness"), _harness_summary(engine)))
    try:
        pinned = effective_pin(home_dir=home_dir) or "-"
    except Exception:
        pinned = "-"
    rows.append((t("Pinned generation"), pinned))
    rows.append((t("Engine source"), identity.get("active_build_source") or "-"))
    rows.append((t("Interface source"), identity.get("coder_source_root") or "-"))

    skill_names = []
    for item in extensions.get("skills") or []:
        if isinstance(item, dict) and item.get("name"):
            skill_names.append(str(item["name"]))
        elif item:
            skill_names.append(str(item))
    missing = "-" if hosted else t("none")
    rows.append((t("Skills"), ", ".join(skill_names) if skill_names else missing))

    # A harness that lists its own capabilities is the authority, hosted or not.
    listed = {}
    lister = getattr(engine, "list_capabilities", None)
    if callable(lister):
        try:
            listed = lister() or {}
        except Exception:
            listed = {}
    if listed:
        hosted = False
        extensions = {
            "skills": [{"name": "%s (%s)" % (row.get("name"), row.get("source"))} for row in listed.get("skills") or []],
            "mcp_servers": [
                row.get("name") if isinstance(row, dict) else row for row in listed.get("mcp_servers") or []
            ],
        }
        skill_names = [item["name"] for item in extensions["skills"]]
        rows[-1] = (t("Skills"), ", ".join(skill_names) or t("none"))
        missing = t("none")
        rules = ["%s (%s)" % (row.get("name"), row.get("source")) for row in listed.get("rules") or []]
        rows.append((t("Rules"), ", ".join(rules) or missing))
        rows.append((t("Custom tools"), ", ".join(listed.get("custom_tools") or []) or missing))
        rows.append((t("Agents"), ", ".join(str(row.get("name")) for row in listed.get("agents") or []) or missing))
    mcp_names = [str(name) for name in (extensions.get("mcp_servers") or []) if name]
    rows.append((t("MCP servers"), ", ".join(mcp_names) if mcp_names else missing))

    overlay_bits = []
    try:
        soul_src = identity_doc_source("SOUL.md", home_dir=home_dir)
        if soul_src and home_dir and str(soul_src).startswith(str(home_dir)):
            overlay_bits.append(t("Using an override SOUL.md"))
        else:
            overlay_bits.append(t("Using the shipped SOUL.md"))
        for name in IDENTITY_REFERENCE_DOCS:
            src = identity_doc_source(name, home_dir=home_dir)
            if src and home_dir and str(src).startswith(str(home_dir)):
                overlay_bits.append(t("Using an override %(name)s", name=name))
    except Exception:
        overlay_bits = []
    rows.append((t("Identity files"), ", ".join(overlay_bits) if overlay_bits else t("Using the shipped SOUL.md")))

    forge_ids = []
    for item in versions.get("forged_versions") or []:
        if isinstance(item, dict):
            forge_ids.append(str(item.get("version") or item.get("id") or ""))
        elif item:
            forge_ids.append(str(item))
    forge_ids = [fid for fid in forge_ids if fid]
    rows.append((t("Custom harness builds"), ", ".join(forge_ids) if forge_ids else t("No custom harness builds yet")))
    rows.append((t("Changes that apply immediately"), t("Skills, MCP servers, identity files, and themes. These apply without restarting Hotfix.")))
    rows.append((t("Changes that need a restart"), t("Copy a harness, edit the copy, test it, then turn it on. Hotfix must restart.")))
    rows.append((t("Switching harness generations"), t("Pick a named harness generation with /harness or the harness badge.")))
    rows.append((t("How to change"), t("Ask Hotfix in this chat. This tab only shows what is installed.")))
    return rows


class PickerTable(DataTable):
    """A row table where one click selects the row, the same as Enter.

    Textual's ``DataTable`` moves the cursor on the first click and posts a
    selection only when the clicked row is already the cursor row. A picker
    should treat that first click as the choice, so this subclass puts the
    cursor on the clicked row before the table's own handler runs.
    """

    async def _on_click(self, event):
        """Put the cursor on the clicked row so the table's own handler selects it once.

        Textual calls a message handler on every class in the MRO that defines it,
        so ``DataTable._on_click`` runs right after this method. Do not call it from
        here: that ran it twice, and one click then chose the row twice. With the
        cursor already on the clicked row, the base handler posts exactly one
        selection, whether it selects on every click or only on the cursor row.
        """
        meta = event.style.meta
        row_index = meta.get("row", -1)
        column_index = meta.get("column", -1)
        if row_index < 0 or column_index < 0 or meta.get("out_of_bounds", False):
            return
        self.cursor_coordinate = Coordinate(row_index, column_index)


class TablePickerModal(CenteredModal):
    """Keyboard-first multi-column picker with filter ``Input`` and ``DataTable``.

    Each row is a dict with a unique ``id`` (the DataTable key) and ``cells`` (one string per
    column); any other keys ride along to ``on_select``. The row whose ``id`` equals
    ``active_id`` gets the bullet and the initial cursor.

    Optional behavior, all off by default so other pickers are unchanged:

    - ``focus_filter``: focus the filter on open, so typing narrows the list at once. Down
      moves into the table; Enter in the filter picks the commit row when one is showing,
      otherwise the highlighted table row.
    - ``custom_row_for(query)``: return a row for free text (or ``None``). It is shown first
      while the filter is non-empty, so a person can commit an id the catalog does not list
      (for example ``Use: openrouter - x-ai/grok-5``).
    - ``add_rows(rows)``: append rows after open (live local server models found by a
      background probe) without losing the filter or the cursor.
    - ``cursor_id``: start the cursor on this row instead of the active one (the model
      picker reopened after an add lands on the new row while the bullet stays on the
      model in use).
    """

    def __init__(
        self,
        title,
        columns,
        rows,
        active_id=None,
        on_select=None,
        add_label=None,
        on_add=None,
        motion="full",
        focus_filter=False,
        custom_row_for=None,
        cursor_id=None,
    ):
        super().__init__(motion=motion)
        self._title = title
        self._columns = list(columns)
        self._rows = list(rows)
        self._active_id = active_id
        self._on_select = on_select
        self._add_label = add_label
        self._on_add = on_add
        self._focus_filter = bool(focus_filter)
        self._custom_row_for = custom_row_for
        self._cursor_id = cursor_id
        self._visible_rows = list(rows)

    def compose(self):
        """Compose title, filter input, ``DataTable``, key hints, and footer actions."""
        with Vertical(classes="modal-shell-picker"):
            yield Static(self._title, classes="modal-title")
            yield NeoInput(placeholder=t("Filter..."), id="tbl-filter", classes="modal-filter")
            yield PickerTable(id="tbl-picker", classes="modal-table", cursor_type="row")
            yield Static(t("Up/Down move") + "  " + GLYPHS["dot"] + "  " + t("Enter or click select"), classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                if self._add_label:
                    yield Button(self._add_label, id="tbl-add", classes="modal-add-btn")
                yield Button(t("Close"), id="tbl-close", classes="modal-close-btn")

    def on_mount(self):
        """Add columns, populate rows, and focus the table so arrows work immediately."""
        super().on_mount()
        tbl = self.query_one("#tbl-picker", DataTable)
        for col in self._columns:
            tbl.add_column(col)
        self._populate("")
        if self._focus_filter:
            self.query_one("#tbl-filter", Input).focus()
        else:
            tbl.focus()

    def add_rows(self, rows):
        """Append ``rows`` (skipping ids already present) and repaint under the current filter."""
        known = set(row["id"] for row in self._rows)
        added = False
        for row in rows or []:
            if row["id"] not in known:
                self._rows.append(row)
                known.add(row["id"])
                added = True
        if added and self.is_mounted:
            self._populate(self.query_one("#tbl-filter", Input).value)

    def _populate(self, query):
        """Rebuild table rows matching ``query``, put any commit row first, and highlight the active item."""
        tbl = self.query_one("#tbl-picker", DataTable)
        tbl.clear(columns=False)
        needle = query.strip().lower()
        self._visible_rows = []
        active_row = 0
        cursor_row = None
        candidates = []
        if needle and callable(self._custom_row_for):
            custom = self._custom_row_for(query.strip())
            if custom is not None:
                candidates.append(custom)
        for row in self._rows:
            hay = " ".join(str(v) for v in row["cells"]).lower()
            hay = hay + " " + str(row.get("search") or row.get("id") or "").lower()
            if needle and needle not in hay:
                continue
            candidates.append(row)
        for row in candidates:
            idx = len(self._visible_rows)
            self._visible_rows.append(row)
            cells = list(row["cells"])
            if row["id"] == self._active_id:
                active_row = idx
                cells[0] = GLYPHS["bullet_done"] + " " + str(cells[0])
            else:
                cells[0] = "  " + str(cells[0])
            if self._cursor_id and row["id"] == self._cursor_id:
                cursor_row = idx
            tbl.add_row(*cells, key=row["id"])
        if self._visible_rows:
            tbl.move_cursor(row=active_row if cursor_row is None else cursor_row)

    def _pick(self, row):
        """Dismiss with ``row``'s id and hand the row to ``on_select``."""
        self.dismiss(row["id"])
        if callable(self._on_select):
            self._on_select(row)

    def on_input_submitted(self, event):
        """Enter in the filter picks the commit row if shown, else the highlighted row."""
        if event.input.id != "tbl-filter" or not self._visible_rows:
            return
        event.stop()
        first = self._visible_rows[0]
        if first.get("custom"):
            self._pick(first)
            return
        tbl = self.query_one("#tbl-picker", DataTable)
        index = min(max(tbl.cursor_row, 0), len(self._visible_rows) - 1)
        self._pick(self._visible_rows[index])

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
        if row is None:
            self.dismiss(row_id)
            return
        self._pick(row)

    def on_button_pressed(self, event):
        """Close or launch the optional Add Connection flow."""
        if event.button.id == "tbl-add":
            self.dismiss("__add__")
            if callable(self._on_add):
                self._on_add()
        elif event.button.id == "tbl-close":
            self.dismiss(None)


# Named cloud providers appear in this order on the left of the model picker.
# Local servers and custom providers follow, then Add provider.
MODEL_PICKER_CLOUD_ORDER = (
    "openrouter",
    "google",
    "anthropic",
    "openai",
    "cerebras",
    "groq",
    "featherless",
    "venice",
    "deepseek",
)


def friendly_time(timestamp, now=None):
    """Return a short local time for History: ``Today 09:14``, ``Yesterday 18:02``, or ``Dec 24 09:14``.

    ``timestamp`` may be a Unix float, a numeric string, or text that is already
    readable. Unreadable values come back unchanged so a missing stamp still shows.

    Example::

        friendly_time(datetime(2026, 12, 28, 9, 14).timestamp(), datetime(2026, 12, 28, 18, 0))
        # "Today 09:14"
    """
    clock_now = now if isinstance(now, datetime) else datetime.now()
    stamp = None
    if isinstance(timestamp, (int, float)):
        stamp = float(timestamp)
    else:
        text = str(timestamp or "").strip()
        if not text or text == "-":
            return text or "-"
        try:
            stamp = float(text)
        except ValueError:
            return text
    try:
        when = datetime.fromtimestamp(stamp)
    except (OverflowError, OSError, ValueError):
        return str(timestamp)
    clock = when.strftime("%H:%M")
    if when.date() == clock_now.date():
        return t("Today %(time)s", time=clock)
    yesterday = clock_now.date() - timedelta(days=1)
    if when.date() == yesterday:
        return t("Yesterday %(time)s", time=clock)
    return when.strftime("%b ") + str(when.day) + " " + clock


def merge_file_change(files, path, added, removed, lines, replaced=False):
    """Return a new Review Changes list with one file change merged in.

    The first sighting of ``path`` stores ``lines``. A later edit appends a
    ``...`` gap and the new lines, and adds to the counts, so Review shows
    every edit in order. A later write replaces the lines and counts, because
    the whole file was rewritten.

    Example::

        rows = merge_file_change([], "a.py", 1, 1, ["- x", "+ y"])
        rows = merge_file_change(rows, "a.py", 1, 1, ["- y", "+ z"])
        # rows[0]["hunks"] holds both edits, separated by "..."
    """
    rows = []
    for row in files or []:
        rows.append(
            {
                "path": row.get("path"),
                "added": int(row.get("added") or 0),
                "removed": int(row.get("removed") or 0),
                "hunks": list(row.get("hunks") or []),
            }
        )
    path = str(path or "")
    incoming = list(lines or [])
    added = int(added or 0)
    removed = int(removed or 0)
    existing = None
    for row in rows:
        if row.get("path") == path:
            existing = row
            break
    if existing is None:
        rows.append({"path": path, "added": added, "removed": removed, "hunks": incoming})
        return rows
    if replaced:
        existing["added"] = added
        existing["removed"] = removed
        existing["hunks"] = incoming
        return rows
    hunks = list(existing.get("hunks") or [])
    if hunks and incoming:
        hunks.append("...")
    hunks.extend(incoming)
    existing["hunks"] = hunks
    existing["added"] = int(existing.get("added") or 0) + added
    existing["removed"] = int(existing.get("removed") or 0) + removed
    return rows


def write_review_lines(content, cap=200):
    """Return Review lines for a newly written file: ``+ `` plus each line, capped.

    Example::

        write_review_lines("one\\ntwo\\n")  # ["+ one", "+ two"]
    """
    lines = str(content or "").splitlines()
    shown = ["+ " + line for line in lines[: int(cap)]]
    extra = len(lines) - int(cap)
    if extra > 0:
        shown.append("... %d more lines" % extra)
    return shown


def restore_button_label(paths):
    """Return the footer Restore label for the files this turn changed.

    One file names it. Several files use a count. An empty list keeps the
    old ``Restore files`` wording so a checkpoint with no recorded names still
    has a button.
    """
    names = []
    for path in paths or []:
        name = os.path.basename(str(path or "").rstrip("/"))
        if name:
            names.append(name)
    if len(names) == 1:
        return t("Restore %(name)s", name=names[0])
    if len(names) > 1:
        return t("Restore %(count)d files", count=len(names))
    return t("Restore files")


def restore_result_text(preview_rows):
    """Build the notice after a restore from the preview rows' actions.

    Example: ``Removed notes.txt. Restored config.py. Your messages were not undone.``
    At most three names are listed; the rest become ``and N more``.
    """
    verbs = {
        "remove": t("Removed %(name)s."),
        "restore": t("Restored %(name)s."),
        "recreate": t("Brought back %(name)s."),
    }
    parts = []
    rows = list(preview_rows or [])
    shown = rows[:3]
    extra = len(rows) - len(shown)
    for row in shown:
        name = os.path.basename(str(row.get("path") or "").rstrip("/")) or str(row.get("path") or "")
        action = str(row.get("action") or "restore")
        template = verbs.get(action) or t("Restored %(name)s.")
        parts.append(template % {"name": name})
    if extra > 0:
        parts.append(t("and %(count)d more.", count=extra))
    parts.append(t("Your messages were not undone."))
    return " ".join(parts)


def secret_card_prompt(secret_name, purpose):
    """Return the key-card text: a translated first sentence, then the agent's purpose."""
    name = str(secret_name or "").strip() or t("API")
    lead = t("Paste your %(name)s key.", name=name)
    extra = str(purpose or "").strip()
    # The harness already writes the English first sentence onto the card.
    # Drop it so the translated lead is not repeated.
    english = "Paste your %s key." % name
    if extra.startswith(english):
        extra = extra[len(english):].strip()
    elif extra.lower().startswith("paste your ") and ". " in extra:
        extra = extra.split(". ", 1)[1].strip()
    if extra:
        return lead + " " + extra
    return lead


def model_row_label(name, is_current, certified):
    """Build the model picker name cell.

    The current model gets the done bullet. Every other row is indented by
    two spaces so the names line up. A leading check means the model passed
    its check; a leading ``x`` means it has not been checked yet. The mark
    stays visible when later columns are clipped.
    """
    label = str(name or "")
    mark_cell = GLYPHS["check"] if certified else "x"
    if is_current:
        text = GLYPHS["bullet_done"] + " " + mark_cell + " " + label
    else:
        text = "  " + mark_cell + " " + label
    return text


def model_mark_text(name, is_current, certified, palette_name="flame"):
    """Return the picker name cell with a green check or a muted ``x``.

    The words stay the same as ``model_row_label``. Only the mark is colored:
    palette ``ok`` for a model that passed, palette ``faint`` otherwise.
    """
    pal = get_palette(palette_name)
    mark_cell = GLYPHS["check"] if certified else "x"
    mark_style = pal["ok"] if certified else pal["faint"]
    text = Text()
    if is_current:
        text.append(GLYPHS["bullet_done"] + " ")
    else:
        text.append("  ")
    text.append(mark_cell, style=mark_style)
    text.append(" " + str(name or ""))
    return text


def secret_service_entry(secret_name):
    """Return the capabilities registry row for ``secret_name``, or ``None``.

    Matching is against each entry's ``secrets`` list, then its ``id`` and
    display ``name``. Unknown names, including a model-provider key that is
    not in the registry, return ``None`` so the key card can omit Get a key.
    """
    needle = str(secret_name or "").strip()
    if not needle:
        return None
    from hotfix_coder.skills.capabilities import load_services

    lowered = needle.lower()
    for entry in load_services():
        secrets = [str(item or "").strip() for item in (entry.get("secrets") or [])]
        if needle in secrets:
            return entry
        if lowered == str(entry.get("id") or "").strip().lower():
            return entry
        if lowered == str(entry.get("name") or "").strip().lower():
            return entry
    return None


class ModelPickerModal(CenteredModal):
    """Two-pane model picker: providers on the left, that provider's models on the right.

    ``providers`` is a list of dicts with ``id``, ``shortName``, and optional
    ``is_local``. ``models_by_provider`` maps a provider id to row dicts with
    ``id``, ``provider``, ``model``, ``name``, ``price_in``, ``price_out``,
    ``context``, ``thinking``, and ``certified``. The current route opens
    highlighted. The filter is focused on open and narrows models; while it
    is non-empty each provider shows its match count. A typed id that matches
    nothing becomes ``Use: <provider>, <id>`` and is handed to ``on_probe``.
    A Refresh row re-runs detection for the highlighted provider. Certify
    again and Remove act on the last focused pane. Below 90 columns the left
    pane narrows and the right pane keeps Model and price.
    """

    BINDINGS = [
        Binding("escape", "close_modal", "Close", priority=True),
        Binding("left", "pane_left", "Providers", priority=True, show=False),
        Binding("right", "pane_right", "Models", priority=True, show=False),
        Binding("tab", "pane_toggle", "Switch pane", priority=True, show=False),
        Binding("ctrl+e", "certify_again", "Certify again", priority=True, show=False),
        Binding("ctrl+d", "remove_target", "Remove", priority=True, show=False),
    ]

    def __init__(
        self,
        providers,
        models_by_provider,
        current,
        on_select=None,
        on_add=None,
        on_refresh=None,
        on_probe=None,
        on_certify=None,
        on_remove=None,
        motion="full",
        cursor_route=None,
    ):
        super().__init__(motion=motion)
        self._providers = list(providers or [])
        self._models = {}
        for provider_id, rows in (models_by_provider or {}).items():
            self._models[str(provider_id)] = list(rows or [])
        self._current = tuple(current or ("", ""))
        self._on_select = on_select
        self._on_add = on_add
        self._on_refresh = on_refresh
        self._on_probe = on_probe
        self._on_certify = on_certify
        self._on_remove = on_remove
        self._cursor_route = tuple(cursor_route) if cursor_route else None
        self._focus_pane = "models"
        self._remove_armed = ""
        self._provider_id = str(self._current[0] or "")
        if self._cursor_route:
            self._provider_id = str(self._cursor_route[0] or self._provider_id)
        self._visible_rows = []
        self._filter = ""
        self._status = ""
        self._checking = ""

    def compose(self):
        """Compose title, filter, provider list, model table, status, and footer."""
        with Vertical(classes="modal-shell-models"):
            yield Static(t("Select Model"), classes="modal-title")
            yield NeoInput(placeholder=t("Filter..."), id="mdl-filter", classes="modal-filter")
            with Horizontal(id="mdl-panes", classes="model-picker-panes"):
                yield OptionList(id="mdl-providers", classes="model-picker-left")
                yield PickerTable(id="mdl-models", classes="model-picker-right", cursor_type="row")
            yield Static("", id="mdl-status", classes="modal-hints")
            yield Static(
                GLYPHS["check"] + " = " + t("checked and working") + ", x = " + t("not checked yet"),
                id="mdl-legend",
                classes="modal-hints",
            )
            yield Static(
                t("Left/Right switch") + "  " + GLYPHS["dot"] + "  " + t("Enter or click select"),
                classes="modal-hints",
            )
            with Horizontal(classes="modal-footer"):
                yield Button(t("Certify again"), id="mdl-certify", classes="modal-close-btn")
                yield Button(t("Remove"), id="mdl-remove", classes="modal-close-btn")
                yield Button(t("Close"), id="mdl-close", classes="modal-close-btn")

    def on_mount(self):
        """Fill both panes, focus the filter, and apply the narrow layout if needed."""
        super().on_mount()
        table = self.query_one("#mdl-models", DataTable)
        table.add_column(t("Model"), key="model")
        table.add_column(t("$ in"), key="price_in")
        table.add_column(t("$ out"), key="price_out")
        table.add_column(t("Thinking"), key="thinking")
        table.add_column(t("Context"), key="context")
        table.add_column(t("ID"), key="id")
        self._apply_width()
        self._paint_providers()
        self._paint_models()
        self.query_one("#mdl-filter", NeoInput).focus()

    def on_resize(self, event):
        """Narrow the left pane below 90 columns."""
        self._apply_width()

    def add_rows(self, rows):
        """Append live local rows after open, adding a provider pane when needed."""
        added = False
        known_providers = set(item["id"] for item in self._providers)
        for row in rows or []:
            provider_id = str(row.get("provider") or "")
            model_id = str(row.get("model") or "")
            if not provider_id or not model_id:
                continue
            bucket = self._models.setdefault(provider_id, [])
            row_id = str(row.get("id") or "")
            if row_id and row_id in set(item.get("id") for item in bucket):
                continue
            bucket.append(row)
            added = True
            if provider_id not in known_providers:
                self._providers.append({
                    "id": provider_id,
                    "shortName": str(row.get("shortName") or provider_id),
                    "is_local": True,
                })
                known_providers.add(provider_id)
        if added and self.is_mounted:
            self._paint_providers()
            self._paint_models()

    def set_status(self, message, checking=False):
        """Show ``message`` under the panes (probe errors, refresh notes).

        ``checking`` keeps the in-flight row lock. Any other status ends that
        lock so a failed check can be tried again.
        """
        self._status = str(message or "")
        if not checking:
            self._checking = ""
        for node in self.query("#mdl-status"):
            node.update(self._status)

    def mark_certified(self, provider_id, model_id):
        """Flip one row to the green check after a successful probe."""
        self._checking = ""
        for row in self._models.get(provider_id) or []:
            if str(row.get("model") or "") == str(model_id):
                row["certified"] = True
        self._paint_models()

    def reload(self, providers, models_by_provider):
        """Replace the provider and model maps after a refresh."""
        self._providers = list(providers or [])
        self._models = {}
        for provider_id, rows in (models_by_provider or {}).items():
            self._models[str(provider_id)] = list(rows or [])
        if self.is_mounted:
            self._paint_providers()
            self._paint_models()

    def _apply_width(self):
        """Toggle the narrow class from the modal width."""
        narrow = bool(self.size.width) and self.size.width < 90
        for pane in self.query("#mdl-providers"):
            pane.set_class(narrow, "-narrow")
        table = self.query_one("#mdl-models", DataTable)
        # Below 90 columns the right side keeps Model and price only.
        try:
            table.ordered_columns  # touch to ensure columns exist
        except Exception:
            return
        show_extra = not narrow
        for key in ("id", "context", "thinking"):
            try:
                column = table.columns.get(key)
            except Exception:
                column = None
            if column is not None:
                column.width = None if show_extra else 0

    def _match_count(self, provider_id, needle):
        """How many of ``provider_id``'s models match ``needle``."""
        count = 0
        for row in self._models.get(provider_id) or []:
            hay = ("%s %s" % (row.get("name") or "", row.get("model") or "")).lower()
            if not needle or needle in hay:
                count += 1
        return count

    def _paint_providers(self):
        """Repaint the left list, with match counts while filtering."""
        listing = self.query_one("#mdl-providers", OptionList)
        listing.clear_options()
        needle = self._filter.strip().lower()
        highlight = 0
        for index, item in enumerate(self._providers):
            label = str(item.get("shortName") or item.get("id") or "")
            certified = bool(item.get("certified"))
            pal = get_palette(getattr(self.app, "_settings", {}).get("palette") or "flame")
            painted = Text()
            painted.append(GLYPHS["check"] if certified else "x", style=pal["ok"] if certified else pal["faint"])
            painted.append(" " + label)
            if needle:
                painted.append("  %d" % self._match_count(item["id"], needle))
            listing.add_option(Option(painted, id="p:" + str(item["id"])))
            if item["id"] == self._provider_id:
                highlight = index
        listing.add_option(Option(t("Refresh"), id="__refresh__"))
        listing.add_option(Option(t("Add provider"), id="__add__"))
        if listing.option_count:
            listing.highlighted = highlight

    def _paint_models(self):
        """Repaint the right table for the highlighted provider and filter."""
        table = self.query_one("#mdl-models", DataTable)
        table.clear(columns=False)
        needle = self._filter.strip()
        lowered = needle.lower()
        rows = []
        known_ids = set()
        for row in self._models.get(self._provider_id) or []:
            hay = ("%s %s" % (row.get("name") or "", row.get("model") or "")).lower()
            if lowered and lowered not in hay:
                continue
            rows.append(row)
            known_ids.add(str(row.get("model") or ""))
        rows.sort(key=lambda item: (0 if item.get("certified") else 1, str(item.get("name") or item.get("model") or "")))
        if needle and needle not in known_ids:
            short = self._provider_id
            for item in self._providers:
                if item["id"] == self._provider_id:
                    short = str(item.get("shortName") or short)
                    break
            rows.insert(0, {
                "id": "typed::%s::%s" % (self._provider_id, needle),
                "provider": self._provider_id,
                "model": needle,
                "name": t("Use: %(provider)s, %(model)s", provider=short, model=needle),
                "price_in": "",
                "price_out": "",
                "context": "",
                "thinking": "-",
                "certified": False,
                "probe": True,
            })
        self._visible_rows = rows
        active_row = 0
        cursor_row = None
        current_id = "%s::%s" % (self._current[0], self._current[1])
        want_cursor = None
        if self._cursor_route:
            want_cursor = "%s::%s" % (self._cursor_route[0], self._cursor_route[1])
        narrow = bool(self.size.width) and self.size.width < 90
        for index, row in enumerate(rows):
            name = str(row.get("name") or row.get("model") or "")
            row_id = str(row.get("id") or "")
            is_current = row_id == current_id
            if is_current:
                active_row = index
            pal_name = getattr(self.app, "_settings", {}).get("palette") or "flame"
            name = model_mark_text(name, is_current, bool(row.get("certified")), pal_name)
            if want_cursor and row_id == want_cursor:
                cursor_row = index
            if narrow:
                table.add_row(
                    name,
                    str(row.get("price_in") or ""),
                    str(row.get("price_out") or ""),
                    "",
                    "",
                    "",
                    key=row_id,
                )
            else:
                table.add_row(
                    name,
                    str(row.get("price_in") or ""),
                    str(row.get("price_out") or ""),
                    str(row.get("thinking") or "-") if row.get("certified") else "-",
                    str(row.get("context") or ""),
                    str(row.get("model") or ""),
                    key=row_id,
                )
        if rows:
            table.move_cursor(row=active_row if cursor_row is None else cursor_row)

    def _highlight_provider(self, provider_id):
        """Show ``provider_id`` on the right."""
        self._provider_id = str(provider_id or "")
        self._paint_models()

    def _pick_visible(self, row):
        """Select a model row, or certify a typed id or an uncertified row first."""
        if row.get("probe") or not row.get("certified"):
            key = "%s::%s" % (row.get("provider"), row.get("model"))
            if self._checking:
                return
            self._checking = key
            self.set_status(
                t("Checking %(model)s...", model=row.get("name") or row.get("model") or ""),
                checking=True,
            )
            if callable(self._on_probe):
                self._on_probe(row["provider"], row["model"], self)
            return
        route = (row.get("provider"), row.get("model"))
        self.dismiss(row.get("id"))
        if route == self._current:
            return
        if callable(self._on_select):
            self._on_select(row)

    def on_option_list_option_highlighted(self, event):
        """Moving the left cursor switches the right pane."""
        if event.option_list.id != "mdl-providers":
            return
        option_id = str(event.option.id or "")
        self._focus_pane = "providers"
        if option_id.startswith("p:"):
            self._highlight_provider(option_id[2:])

    def on_option_list_option_selected(self, event):
        """Enter on Refresh or Add provider."""
        if event.option_list.id != "mdl-providers":
            return
        option_id = str(event.option.id or "")
        if option_id == "__add__":
            self.dismiss("__add__")
            if callable(self._on_add):
                self._on_add()
        elif option_id == "__refresh__":
            if callable(self._on_refresh):
                self._on_refresh(self._provider_id, self)

    def on_input_changed(self, event):
        """Filter models live and update provider match counts."""
        if event.input.id != "mdl-filter":
            return
        self._filter = str(event.value or "")
        self._paint_providers()
        self._paint_models()

    def on_input_submitted(self, event):
        """Enter in the filter picks the typed-id row or the highlighted model."""
        if event.input.id != "mdl-filter" or not self._visible_rows:
            return
        event.stop()
        first = self._visible_rows[0]
        if first.get("probe"):
            self._pick_visible(first)
            return
        table = self.query_one("#mdl-models", DataTable)
        index = min(max(table.cursor_row, 0), len(self._visible_rows) - 1)
        self._pick_visible(self._visible_rows[index])

    def on_data_table_row_selected(self, event):
        """Enter or click on a model row."""
        self._focus_pane = "models"
        row_id = str(event.row_key.value)
        row = next((item for item in self._visible_rows if item.get("id") == row_id), None)
        if row is not None:
            self._pick_visible(row)

    def _filter_is_editing(self):
        """True when the filter has text, so Left/Right should move the caret."""
        try:
            focused = self.focused
            filt = self.query_one("#mdl-filter", NeoInput)
        except Exception:
            return False
        return focused is filt and bool(str(filt.value or ""))

    def action_pane_left(self):
        """Move focus to the provider list, unless the filter caret is moving."""
        if self._filter_is_editing():
            return
        self._focus_pane = "providers"
        self.query_one("#mdl-providers", OptionList).focus()

    def action_pane_right(self):
        """Move focus to the model table, unless the filter caret is moving."""
        if self._filter_is_editing():
            return
        self._focus_pane = "models"
        self.query_one("#mdl-models", DataTable).focus()

    def action_pane_toggle(self):
        """Tab switches between the provider list and the model table."""
        focused = self.focused
        if isinstance(focused, DataTable):
            self._focus_pane = "providers"
            self.query_one("#mdl-providers", OptionList).focus()
        else:
            self._focus_pane = "models"
            self.query_one("#mdl-models", DataTable).focus()

    def on_key(self, event):
        """Down from the filter enters the table; Up at row 0 returns to the filter."""
        focused = self.focused
        if event.key == "down" and isinstance(focused, Input):
            event.stop()
            self.query_one("#mdl-models", DataTable).focus()
        elif event.key == "up" and isinstance(focused, DataTable):
            if focused.cursor_row == 0:
                event.stop()
                self.query_one("#mdl-filter", NeoInput).focus()

    def _highlighted_model_row(self):
        """Return the highlighted model row, or ``None``."""
        if not self._visible_rows:
            return None
        table = self.query_one("#mdl-models", DataTable)
        index = min(max(table.cursor_row, 0), len(self._visible_rows) - 1)
        return self._visible_rows[index]

    def _action_target(self):
        """Return ``(provider_id, model_id, label)`` for Certify again or Remove.

        The model table acts on the highlighted model. The provider list acts
        on the highlighted provider, with an empty model id.
        """
        if self._focus_pane == "providers":
            label = self._provider_id
            for item in self._providers:
                if item.get("id") == self._provider_id:
                    label = str(item.get("shortName") or label)
                    break
            return self._provider_id, "", label
        row = self._highlighted_model_row()
        if row is None:
            return self._provider_id, "", self._provider_id
        return str(row.get("provider") or self._provider_id), str(row.get("model") or ""), str(row.get("name") or row.get("model") or "")

    def action_certify_again(self):
        """Rerun certification for the last focused model or provider."""
        provider_id, model_id, _label = self._action_target()
        if callable(self._on_certify):
            self._on_certify(provider_id, model_id, self)

    def action_remove_target(self):
        """Ask once, then remove the last focused model or provider."""
        provider_id, model_id, label = self._action_target()
        token = "%s/%s" % (provider_id, model_id)
        if self._remove_armed != token:
            self._remove_armed = token
            self.set_status(t("Press Remove again to delete %(name)s.", name=label))
            return
        self._remove_armed = ""
        if callable(self._on_remove):
            self._on_remove(provider_id, model_id, self)

    def on_button_pressed(self, event):
        """Close the picker, or run Certify again / Remove."""
        if event.button.id == "mdl-close":
            self.dismiss(None)
            return
        if event.button.id == "mdl-certify":
            self.action_certify_again()
            return
        if event.button.id == "mdl-remove":
            self.action_remove_target()


class SettingsModal(CenteredModal):
    """Unified keyboard-navigable tabbed settings hub."""

    def __init__(self, state, settings, on_update, engine=None, initial_tab="tab-model"):
        super().__init__(motion=settings.get("motion", "full"))
        self._state = state
        self._settings = settings
        self._on_update = on_update
        self._engine = engine
        self._initial_tab = initial_tab or "tab-model"
        # Highlighting a theme row only previews it; this is what Esc and Close go back to.
        settings.setdefault("saved_palette", settings.get("palette"))

    def compose(self):
        """Compose ``TabbedContent`` with Model, Keys, Customize, Environment, Appearance, and Dictation."""
        with Vertical(classes="modal-shell-settings"):
            yield localized(Static("", classes="modal-title"), "Settings", prefix=GLYPHS["gear"] + " ")
            with TabbedContent(initial=self._initial_tab, classes="settings-tabs"):
                with TabPane(t("1 Model"), id="tab-model"):
                    with VerticalScroll(classes="settings-pane"):
                        yield DataTable(id="set-model-kv", classes="settings-kv", show_header=False)
                        yield localized(Static("", classes="settings-label"), "ACTIONS")
                        yield OptionList(id="set-model-actions", classes="modal-options")
                with TabPane(t("2 Keys"), id="tab-keys"):
                    with VerticalScroll(classes="settings-pane"):
                        with Horizontal(id="set-keys-buttons", classes="modal-footer -tall"):
                            yield Button(t("Add Key"), id="set-keys-add", classes="neo-pipe-btn")
                            yield Button(t("Edit Selected"), id="set-keys-edit", classes="neo-pipe-btn")
                            yield Button(t("Test Selected"), id="set-keys-test", classes="neo-pipe-btn")
                            yield Button(t("Delete Selected"), id="set-keys-delete", classes="neo-pipe-btn")
                        yield DataTable(id="set-keys-table", classes="modal-table", cursor_type="row")
                        yield OptionList(id="set-keys-actions", classes="modal-options")
                with TabPane(t("3 Customize"), id="tab-customize"):
                    with VerticalScroll(classes="settings-pane"):
                        yield localized(Static("", classes="settings-label"), "CUSTOMIZE")
                        yield DataTable(id="set-customize-kv", classes="settings-kv", show_header=False)
                with TabPane(t("4 Environment"), id="tab-env"):
                    with VerticalScroll(classes="settings-pane"):
                        yield DataTable(id="set-env-kv", classes="settings-kv", show_header=False)
                        yield localized(Static("", classes="settings-label"), "ACTIONS")
                        yield OptionList(id="set-env-actions", classes="modal-options")
                with TabPane(t("5 Appearance"), id="tab-appearance"):
                    with VerticalScroll(classes="settings-pane"):
                        yield localized(Static("", classes="settings-label"), "THEME")
                        yield OptionList(id="set-palette-list", classes="modal-options")
                        yield localized(Static("", classes="settings-label"), "LANGUAGE")
                        yield OptionList(id="set-language-list", classes="modal-options")
                        yield localized(Static("", classes="settings-label"), "CONTROL RAIL")
                        yield OptionList(id="set-rail-list", classes="modal-options")
                        yield localized(Static("", classes="settings-label"), "ACTIVITY DENSITY")
                        yield OptionList(id="set-density-list", classes="modal-options")
                        yield localized(Static("", classes="settings-label"), "MOTION LEVEL")
                        yield OptionList(id="set-motion-list", classes="modal-options")
                with TabPane(t("6 Dictation"), id="tab-dictation"):
                    with VerticalScroll(classes="settings-pane"):
                        yield localized(Static("", classes="settings-label"), "DICTATION")
                        yield OptionList(id="set-dictation-list", classes="modal-options")
                        yield DataTable(id="set-dictation-kv", classes="settings-kv", show_header=False)
                        yield localized(Static("", classes="settings-label"), "ACTIONS")
                        yield OptionList(id="set-dictation-actions", classes="modal-options")
            yield Static("", id="set-status", classes="modal-hints")
            yield Static(
                t("Left/Right switch tabs") + "  " + GLYPHS["dot"] + "  " + t("Up/Down move") + "  " + GLYPHS["dot"] + "  " + t("Enter select"),
                classes="modal-hints",
            )
            with Horizontal(classes="modal-footer"):
                yield localized(Button("", id="set-close", classes="modal-close-btn"), "Close")

    def on_mount(self):
        """Populate all tabs and focus the first control of the opening tab."""
        super().on_mount()
        self._populate_appearance()
        self._populate_model()
        self._populate_keys()
        self._populate_env()
        self._populate_customize()
        self._populate_dictation()
        self._focus_active_tab()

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
            self._settings["saved_palette"],
        )
        self._fill_radio_list(
            "set-language-list",
            [(entry["id"], entry["native"]) for entry in LANGUAGES],
            self._settings.get("language") or "en",
        )
        self._fill_radio_list(
            "set-rail-list",
            [("left", t("Left control rail")), ("hidden", t("Hidden (toggle with Ctrl+B)"))],
            self._settings["rail"],
        )
        self._fill_radio_list(
            "set-density-list",
            [("live", t("Live (fold finished lanes)")), ("folded", t("Folded (compact)")), ("expanded", t("Expanded (keep steps open)"))],
            self._settings["density"],
        )
        self._fill_radio_list(
            "set-motion-list",
            [("full", t("Full motion")), ("subtle", t("Subtle motion")), ("off", t("Off"))],
            self._settings["motion"],
        )

    def _populate_model(self):
        """Fill Model summary table and action list."""
        from hotfix_harness.conversation.modes import get_mode_spec

        tbl = self.query_one("#set-model-kv", DataTable)
        tbl.clear(columns=True)
        tbl.add_columns(t("Setting"), t("Value"))
        full_model = str(self._state["model"] or "")
        provider = str(self._state.get("provider") or "openrouter")
        pinned = str(self._state.get("openrouter_provider") or "").strip()
        route = "%s / %s" % (provider, full_model)
        if provider == "openrouter" and pinned:
            route += " (%s: %s)" % (t("pinned"), pinned)
        route += "  (%s)" % (t("local") if self._state.get("is_local") else t("cloud"))
        tbl.add_row(t("Active model"), model_chip_label(self._state))
        tbl.add_row(t("Model route"), route)
        tbl.add_row(t("Mode"), get_mode_spec(self._state["mode"])["label"])
        tbl.add_row(t("Thinking depth"), think_chip_label(self._state))
        tbl.add_row(t("Harness"), _harness_summary(self._engine))
        acts = self.query_one("#set-model-actions", OptionList)
        acts.clear_options()
        acts.add_option(Option(t("Switch model..."), id="open_model"))
        acts.add_option(Option(t("Add a model..."), id="add_model"))
        acts.add_option(Option(t("Switch mode..."), id="open_mode"))
        acts.add_option(Option(t("Switch thinking depth..."), id="open_think"))
        acts.add_option(Option(t("Switch harness..."), id="open_harness"))

    def _populate_keys(self):
        """Fill Keys table from real ``describe_credentials`` status."""
        tbl = self.query_one("#set-keys-table", DataTable)
        tbl.clear(columns=True)
        tbl.add_columns(t("Group"), t("Credential"), t("Status"), t("Source"))
        try:
            from hotfix_coder.skills.capabilities import client_credential_slots
            from hotfix_harness.sovereignty.credentials import describe_credentials

            rows = describe_credentials(cwd=self._state.get("cwd"), extra_slots=client_credential_slots())
            # Models, Web, and Integrations come first, in that order; anything else follows.
            order = {"Models": 0, "Web": 1, "Integrations": 2}
            rows = sorted(rows, key=lambda row: order.get(row.get("category"), 3))
            for row in rows:
                status = (t("Set") + " (" + row["hint"] + ")") if row.get("configured") and row.get("hint") else (t("Set") if row.get("configured") else t("Missing"))
                group = {"Models": t("Models"), "Web": t("Web"), "Integrations": t("Integrations")}.get(row.get("category"), str(row.get("category") or "-"))
                tbl.add_row(group, str(row.get("name") or ""), status, str(row.get("source") or "-"), key=str(row.get("name") or ""))
        except Exception:
            tbl.add_row(t("Models"), "OPENROUTER_API_KEY", t("Unknown"), "-", key="OPENROUTER_API_KEY")
        acts = self.query_one("#set-keys-actions", OptionList)
        acts.clear_options()
        acts.add_option(Option(t("Add or test a model connection..."), id="replay_onboarding"))

    def _populate_env(self):
        """Fill Environment key-value table with live session and Shift+Enter layer info."""
        tbl = self.query_one("#set-env-kv", DataTable)
        tbl.clear(columns=True)
        tbl.add_columns(t("Property"), t("Value"))
        tbl.add_row(t("Interface"), "hotfix_coder.neo_v7")
        tbl.add_row(t("Workspace"), str(self._state.get("cwd") or "."))
        tbl.add_row(t("Session ID"), str(self._state.get("session_id") or "-"))
        tbl.add_row(t("Enter / Newline"), active_enter_layer_summary())
        tbl.add_row(t("Reading width"), t("140 columns max"))
        acts = self.query_one("#set-env-actions", OptionList)
        acts.clear_options()
        acts.add_option(Option(t("Show help"), id="help"))
        acts.add_option(Option(t("Show session info"), id="info"))
        acts.add_option(Option(t("View logs"), id="logs"))
        acts.add_option(Option(t("Shortcuts"), id="shortcuts"))
        acts.add_option(Option(t("Rename chat"), id="rename"))

    def _populate_dictation(self):
        """Fill the Dictation radio list, summary table, and action list."""
        from hotfix_coder.dictation import capture
        from hotfix_coder.dictation import catalog
        from hotfix_coder.neo_v7.dictation_view import settings_rows
        from hotfix_harness.sovereignty.secrets import get_secret

        enabled = bool(self._settings.get("dictation_enabled"))
        self._fill_radio_list(
            "set-dictation-list",
            [("on", t("On")), ("off", t("Off"))],
            "on" if enabled else "off",
        )
        config = catalog.dictation_config(self._settings)
        provider = catalog.provider_entry(config.get("provider"))
        secret = ""
        if provider is not None:
            secret = str(provider.get("secret") or "")
        has_key = bool(secret and get_secret(secret))
        mic = capture.microphone_status()
        tbl = self.query_one("#set-dictation-kv", DataTable)
        tbl.clear(columns=True)
        tbl.add_columns(t("Setting"), t("Value"))
        for label, value in settings_rows(config, mic, has_key):
            tbl.add_row(label, value)
        acts = self.query_one("#set-dictation-actions", OptionList)
        acts.clear_options()
        acts.add_option(Option(t("Set up or change provider..."), id="dictation_setup"))
        acts.add_option(Option(t("Try dictation..."), id="dictation_try"))

    def _populate_customize(self):
        """Fill the read-only Customize inventory from the live session."""
        tbl = self.query_one("#set-customize-kv", DataTable)
        tbl.clear(columns=True)
        tbl.add_columns(t("Item"), t("Value"))
        for label, value in customize_inventory_rows(self._engine):
            tbl.add_row(label, value)

    def on_option_list_option_highlighted(self, event):
        """Preview the highlighted theme without saving it."""
        if event.option_list.id == "set-palette-list":
            self._on_update("palette_preview", str(event.option.id))

    def dismiss(self, result=None):
        """Close Settings, putting the saved theme back when a preview was never confirmed."""
        saved = self._settings.get("saved_palette")
        if self._settings.get("palette") != saved:
            self._on_update("palette_preview", saved)
        return super().dismiss(result)

    def on_option_list_option_selected(self, event):
        """Handle radio changes and action selections."""
        lid = event.option_list.id
        oid = event.option.id
        if lid == "set-language-list":
            self._on_update("language", oid)
            relabel(self)
            self._populate_appearance()
            self._populate_model()
            self._populate_keys()
            self._populate_env()
            self._populate_customize()
            self._populate_dictation()
            self._mark_saved()
        elif lid == "set-palette-list":
            self._on_update("palette", oid)
            self._populate_appearance()
            self._mark_saved()
        elif lid == "set-rail-list":
            self._on_update("rail", oid)
            self._populate_appearance()
            self._mark_saved()
        elif lid == "set-density-list":
            self._on_update("density", oid)
            self._populate_appearance()
            self._mark_saved()
        elif lid == "set-motion-list":
            self._on_update("motion", oid)
            self._populate_appearance()
            self._mark_saved()
        elif lid == "set-dictation-list":
            self._on_update("dictation_enabled", oid == "on")
            self._populate_dictation()
            self._mark_saved()
            if oid == "on":
                from hotfix_coder.dictation import catalog
                from hotfix_harness.sovereignty.secrets import get_secret

                config = catalog.dictation_config(self._settings)
                if catalog.config_problem(config, get_secret):
                    self.dismiss("dictation_setup")
                    return
        elif lid in ("set-model-actions", "set-keys-actions", "set-env-actions"):
            self.dismiss("replay_onboarding" if oid.startswith("replay_onboarding") else oid)
        elif lid == "set-dictation-actions":
            self.dismiss(oid)

    def _mark_saved(self):
        """Tell the person the choice was kept and how to return to the chat."""
        for node in self.query("#set-status"):
            node.update(t("Saved."))

    TAB_ORDER = ("tab-model", "tab-keys", "tab-customize", "tab-env", "tab-appearance", "tab-dictation")

    def on_key(self, event):
        """Left/Right move between tabs, as the hint line promises, unless a text field has focus."""
        if event.key not in ("left", "right") or isinstance(self.focused, Input):
            return
        tabs = self.query_one(TabbedContent)
        current = tabs.active if tabs.active in self.TAB_ORDER else self.TAB_ORDER[0]
        step = 1 if event.key == "right" else -1
        index = (self.TAB_ORDER.index(current) + step) % len(self.TAB_ORDER)
        tabs.active = self.TAB_ORDER[index]
        event.stop()
        self.call_after_refresh(self._focus_active_tab)

    def _focus_active_tab(self):
        """Put focus on the first focusable list or table of the active tab."""
        tabs = self.query_one(TabbedContent)
        if tabs.active == "tab-appearance":
            self.query_one("#set-palette-list", OptionList).focus()
            return
        pane = tabs.get_pane(tabs.active)
        for widget in pane.query("OptionList, DataTable"):
            if widget.can_focus:
                widget.focus()
                return

    def _selected_key_name(self):
        """Return the credential name on the highlighted Keys table row, or ``""``."""
        tables = list(self.query("#set-keys-table"))
        if not tables:
            return ""
        table = tables[0]
        try:
            return str(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value or "")
        except Exception:
            return ""

    def on_button_pressed(self, event):
        """Close Settings, or run a Keys manager action."""
        bid = event.button.id or ""
        if bid == "set-close":
            self.dismiss(None)
            return
        if bid == "set-keys-add":
            self.dismiss("add_key")
            return
        name = self._selected_key_name()
        if bid == "set-keys-edit":
            if not name:
                self.query_one("#set-status", Static).update(t("Select a key in the table first."))
                return
            self.dismiss({"action": "edit_credential", "name": name})
            return
        if bid == "set-keys-test":
            if not name:
                self.query_one("#set-status", Static).update(t("Select a key in the table first."))
                return
            self.dismiss({"action": "test_credential", "name": name})
            return
        if bid == "set-keys-delete":
            if not name:
                self.query_one("#set-status", Static).update(t("Select a key in the table first."))
                return
            self.app.push_screen(
                KeyDeleteConfirmModal(name, motion=self._settings.get("motion", "full")),
                lambda confirmed: self._after_key_delete(name, confirmed),
            )

    def _after_key_delete(self, name, confirmed):
        """Clear ``name`` after the confirm dialog, then repaint the Keys table."""
        if not confirmed:
            return
        try:
            from hotfix_harness.sovereignty.credentials import clear_credential

            clear_credential(name)
            self._populate_keys()
            self.query_one("#set-status", Static).update(t("Deleted %(name)s.", name=name))
        except Exception as exc:
            self.query_one("#set-status", Static).update(t("Error: %(detail)s", detail=exc))


class LogsModal(CenteredModal):
    """Centered, filterable ``DataTable`` event log viewer."""

    def __init__(self, entries, motion="full"):
        super().__init__(motion=motion)
        self._entries = list(entries)
        self._visible = list(entries)

    def compose(self):
        """Compose filter input, ``DataTable``, detail box, and Close button."""
        with Vertical(classes="modal-shell-logs"):
            yield Static(GLYPHS["logs"] + " " + t("View Logs"), classes="modal-title")
            yield NeoInput(placeholder=t("Filter events..."), id="logs-filter", classes="modal-filter")
            yield DataTable(id="logs-table", classes="modal-table", cursor_type="row")
            yield Static("", id="logs-detail", classes="modal-detail")
            yield Static(t("Up/Down inspect"), classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button(t("Close"), id="logs-close", classes="modal-close-btn")

    def on_mount(self):
        """Populate columns and rows and focus the table."""
        super().on_mount()
        tbl = self.query_one("#logs-table", DataTable)
        tbl.add_columns(t("Time"), t("Kind"), t("Message"))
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
            self.query_one("#logs-detail", Static).update(t("No matching events."))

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


class KeyCaptureModal(CenteredModal):
    """Ask for the next key press and return it without running the old action."""

    def __init__(self, action_label, motion="full"):
        super().__init__(motion=motion)
        self._action_label = str(action_label or "")

    def compose(self):
        """Compose the prompt and a Cancel button."""
        with Vertical(classes="modal-shell-shortcuts"):
            yield Static(t("Press the new key for %(action)s", action=self._action_label), classes="modal-title")
            with Horizontal(classes="modal-footer"):
                yield Button(t("Cancel"), id="kc-cancel", classes="neo-pipe-btn")

    def on_mount(self):
        """Focus Cancel so a click can leave without capturing."""
        super().on_mount()
        self.query_one("#kc-cancel", Button).focus()

    def on_key(self, event):
        """Capture the next key and stop it so a priority binding cannot fire."""
        key = str(getattr(event, "key", "") or "")
        if key in ("escape",):
            event.stop()
            event.prevent_default()
            self.dismiss(None)
            return
        if not key or key in ("tab", "shift+tab"):
            return
        event.stop()
        event.prevent_default()
        self.dismiss(key)

    def on_button_pressed(self, event):
        """Cancel leaves the keymap unchanged."""
        if event.button.id == "kc-cancel":
            self.dismiss(None)


class ShortcutsModal(CenteredModal):
    """Command browser: filter, grouped rows, click to run, change key, reset."""

    def __init__(self, motion="full", keymap=None):
        super().__init__(motion=motion)
        self._keymap = current_keymap(keymap)
        self._filter = ""
        self._selected = None
        self._visible = []

    def compose(self):
        """Compose the filter, the scrolling command list, and the pinned buttons."""
        with Vertical(classes="modal-shell-shortcuts"):
            yield Static(GLYPHS["bolt"] + " " + t("Shortcuts"), classes="modal-title")
            yield Input(placeholder=t("Filter commands"), id="sc-filter", classes="modal-filter")
            yield OptionList(id="sc-list", classes="modal-options")
            yield Static("", id="sc-status", classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button(t("Change Key"), id="sc-change", classes="neo-pipe-btn")
                yield Button(t("Reset to Defaults"), id="sc-reset", classes="neo-pipe-btn")
                yield Button(t("Close"), id="sc-close", classes="modal-close-btn")

    def on_mount(self):
        """Fill the list and focus the filter."""
        super().on_mount()
        self._rebuild()
        self.query_one("#sc-filter", Input).focus()

    def _matches(self, row):
        """Return True when the filter text appears in the row's label, key, or slash."""
        needle = self._filter.strip().lower()
        if not needle:
            return True
        hay = " ".join([
            t(row.get("label") or ""),
            shortcut_row_key(row, self._keymap),
            str(row.get("slash") or ""),
            str(row.get("group") or ""),
        ]).lower()
        return needle in hay

    def _rebuild(self):
        """Redraw grouped rows that match the filter."""
        listing = self.query_one("#sc-list", OptionList)
        listing.clear_options()
        self._visible = []
        last_group = None
        for index, row in enumerate(SHORTCUT_ROWS):
            if not self._matches(row):
                continue
            group = str(row.get("group") or "")
            if group != last_group:
                listing.add_option(Option(t(group).upper(), id="group-%s" % group, disabled=True))
                last_group = group
            key = shortcut_row_key(row, self._keymap)
            slash = str(row.get("slash") or "")
            label = t(row.get("label") or "")
            line = label
            if key:
                line += "  " + key
            if slash:
                line += "  " + slash
            listing.add_option(Option(line, id="row-%d" % index))
            self._visible.append(index)
        if self._visible:
            listing.highlighted = 1 if listing.option_count > 1 else 0

    def on_input_changed(self, event):
        """Narrow the rows as the person types in the filter."""
        if event.input.id == "sc-filter":
            self._filter = str(event.value or "")
            self._rebuild()

    def _row_from_option(self, option_id):
        """Return the SHORTCUT_ROWS entry for an option id, or None."""
        raw = str(option_id or "")
        if not raw.startswith("row-"):
            return None
        try:
            index = int(raw[4:])
        except ValueError:
            return None
        if index < 0 or index >= len(SHORTCUT_ROWS):
            return None
        return SHORTCUT_ROWS[index]

    def on_option_list_option_highlighted(self, event):
        """Remember the highlighted command for Change Key."""
        if event.option_list.id != "sc-list":
            return
        self._selected = self._row_from_option(getattr(event.option, "id", ""))

    def on_option_list_option_selected(self, event):
        """Close the guide and run a row that has an action."""
        if event.option_list.id != "sc-list":
            return
        row = self._row_from_option(getattr(event.option, "id", ""))
        if row is None:
            return
        run = str(row.get("run") or "")
        if run:
            self.dismiss({"kind": "run", "id": run})

    def _change_selected(self):
        """Open the capture dialog for the selected remappable row."""
        row = self._selected
        if row is None or row.get("fixed") or str(row.get("id") or "") not in current_keymap():
            self.query_one("#sc-status", Static).update(t("Select a remappable command first."))
            return
        action_id = str(row.get("id") or "")
        label = t(row.get("label") or action_id)

        def _captured(key):
            if not key:
                return
            ok, message = validate_keymap_change(action_id, key, self._keymap)
            if not ok:
                shown = message
                if message == "That command cannot be remapped.":
                    shown = t("That command cannot be remapped.")
                elif message == "Press a key with a modifier, such as Ctrl or Alt.":
                    shown = t("Press a key with a modifier, such as Ctrl or Alt.")
                elif message == "That key is reserved.":
                    shown = t("That key is reserved.")
                elif message == "A single letter or symbol needs a modifier.":
                    shown = t("A single letter or symbol needs a modifier.")
                elif message.startswith("That key is already used by "):
                    other = message[len("That key is already used by "):].rstrip(".")
                    shown = t("That key is already used by %(action)s.", action=other)
                self.query_one("#sc-status", Static).update(shown)
                return
            saved = dict(getattr(self.app, "_settings", {}).get("keymap") or {})
            saved[action_id] = key
            saver = getattr(self.app, "save_keymap", None)
            if callable(saver):
                saver(saved)
            self._keymap = current_keymap(saved)
            self.query_one("#sc-status", Static).update(t("Saved."))
            self._rebuild()

        self.app.push_screen(KeyCaptureModal(label, motion=self._motion), _captured)

    def on_button_pressed(self, event):
        """Change Key, Reset to Defaults, or Close."""
        button_id = str(event.button.id or "")
        if button_id == "sc-close":
            self.dismiss(None)
        elif button_id == "sc-reset":
            saver = getattr(self.app, "save_keymap", None)
            if callable(saver):
                saver({})
            self._keymap = current_keymap({})
            self.query_one("#sc-status", Static).update(t("Saved."))
            self._rebuild()
        elif button_id == "sc-change":
            self._change_selected()


class RestoreFilesModal(CenteredModal):
    """List what a restore would change, and ask before doing it. Dismisses ``True`` to restore."""

    def __init__(self, preview, motion="full"):
        super().__init__(motion=motion)
        self._preview = preview

    def compose(self):
        """Compose the explanation, the file list, any warning, and the two buttons."""
        with Vertical(classes="modal-shell-shortcuts"):
            yield Static(t("Restore files"), classes="modal-title")
            yield Static(t("Files go back to how they were before this turn. Later changes are undone too. Your messages stay."))
            words = {"restore": t("Restore"), "recreate": t("Bring back"), "remove": t("Delete")}
            lines = []
            for row in self._preview.get("files") or []:
                mark = "  (%s)" % t("edited after the agent finished") if row.get("changed_after") else ""
                lines.append("%s  %s%s" % (words.get(row.get("action"), row.get("action")), row.get("path"), mark))
            with VerticalScroll(classes="shortcuts-scroll"):
                yield Static(Text("\n".join(lines) or t("Nothing differs.")))
            if any(row.get("changed_after") for row in self._preview.get("files") or []):
                yield Static(t("Restoring discards the edits made after the agent finished."), classes="settings-label")
            with Horizontal(classes="modal-footer"):
                yield Button(t("Restore"), id="restore-yes", classes="modal-close-btn")
                yield Button(t("Cancel"), id="restore-no", classes="modal-close-btn")

    def on_mount(self):
        """Focus Cancel, so Enter alone never changes files."""
        super().on_mount()
        self.query_one("#restore-no", Button).focus()

    def on_button_pressed(self, event):
        """Restore or close."""
        self.dismiss(event.button.id == "restore-yes")


class KeyDeleteConfirmModal(CenteredModal):
    """Ask before deleting one stored credential. Dismisses True or False."""

    def __init__(self, name, motion="full"):
        """Remember the credential name the confirm sentence will show."""
        super().__init__(motion=motion)
        self._name = str(name or "")

    def compose(self):
        """Compose the question and piped Delete / Cancel buttons."""
        with Vertical(classes="modal-shell-picker"):
            yield Static(t("Delete %(name)s?", name=self._name), classes="modal-title")
            with Horizontal(classes="modal-footer -tall"):
                yield Button(t("Delete"), id="key-delete-yes", classes="neo-pipe-btn")
                yield Button(t("Cancel"), id="key-delete-no", classes="neo-pipe-btn")

    def on_button_pressed(self, event):
        """Return True only when Delete was clicked."""
        self.dismiss(event.button.id == "key-delete-yes")


class CredentialEditModal(CenteredModal):
    """Masked credential editor backed by ``save_credential`` and ``clear_credential``."""

    def __init__(self, cwd=None, motion="full", service=None, name=""):
        """Initialize the credential editor modal; ``service`` is an optional registry entry that pre-fills the name."""
        super().__init__(motion=motion)
        self._cwd = cwd
        self._service = service
        self._name = str(name or "")

    def compose(self):
        """Compose key-name input, masked secret input, and Save / Clear / Cancel buttons."""
        with Vertical(classes="modal-shell-picker"):
            yield Static(t("Edit Stored Credential"), classes="modal-title")
            yield Static(t("ENV VAR NAME"), classes="settings-label")
            first = self._name or ((self._service or {}).get("secrets") or ["OPENROUTER_API_KEY"])[0]
            yield NeoInput(value=first, id="cred-name", classes="onb-input")
            yield Static(t("SECRET VALUE (LEAVE BLANK TO KEEP)"), classes="settings-label")
            yield NeoInput(placeholder=t("Paste API key (sk-...)"), password=True, id="cred-value", classes="onb-input")
            if self._service:
                yield Static(t("Key page: %(url)s", url=self._service.get("key_url") or "-"), id="cred-link", classes="rail-muted")
            yield Static("", id="cred-status", classes="rail-muted")
            with Horizontal(classes="modal-footer"):
                yield Button(t("Save"), id="cred-save", classes="modal-add-btn")
                if self._service:
                    yield Button(t("Test"), id="cred-test", classes="modal-add-btn")
                yield Button(t("Clear Key"), id="cred-clear", classes="modal-close-btn")
                yield Button(t("Close"), id="cred-close", classes="modal-close-btn")

    def on_mount(self):
        """Focus the secret input on open."""
        super().on_mount()
        self.query_one("#cred-value", Input).focus()

    def on_button_pressed(self, event):
        """Save, clear, or dismiss the credential editor."""
        bid = event.button.id
        if bid == "cred-close":
            self.dismiss(None)
            return
        name = self.query_one("#cred-name", Input).value.strip() or "OPENROUTER_API_KEY"
        if bid == "cred-test":
            self._run_test()
            return
        if bid == "cred-save":
            val = self.query_one("#cred-value", Input).value.strip()
            if not val:
                self.query_one("#cred-status", Static).update(t("Enter a key value to save."))
                return
            try:
                from hotfix_harness.sovereignty.credentials import save_credential

                save_credential(name, val)
                self.dismiss({"action": "saved", "name": name})
            except Exception as exc:
                self.query_one("#cred-status", Static).update(t("Error: %(detail)s", detail=exc))
        elif bid == "cred-clear":
            try:
                from hotfix_harness.sovereignty.credentials import clear_credential

                clear_credential(name)
                self.dismiss({"action": "cleared", "name": name})
            except Exception as exc:
                self.query_one("#cred-status", Static).update(t("Error: %(detail)s", detail=exc))

    def _run_test(self):
        """Run the registry verify call with the typed value, or the stored values when the box is blank."""
        status = self.query_one("#cred-status", Static)
        try:
            from hotfix_harness.sovereignty.secrets import get_secret
            from hotfix_harness.tools.secret_tools import verify_call

            typed = self.query_one("#cred-value", Input).value.strip()
            names = self._service.get("secrets") or []
            values = {n: get_secret(n) or "" for n in names}
            if typed and names:
                values[self.query_one("#cred-name", Input).value.strip() or names[0]] = typed
            if not any(values.values()):
                status.update(t("Enter a key value to save."))
                return
            ok, code, detail = verify_call(self._service, values)
            status.update(t("Test passed.") if ok else t("Test failed (status %(code)s).", code=code))
        except Exception as exc:
            status.update(t("Error: %(detail)s", detail=exc))


def full_file_path(path, cwd="."):
    """Return an absolute path for ``path``, joining ``cwd`` when it is relative.

    Example::

        >>> full_file_path("/tmp/notes.txt", "/work")
        '/tmp/notes.txt'
    """
    text = str(path or "").strip()
    if not text:
        return ""
    if os.path.isabs(text):
        return os.path.normpath(text)
    return os.path.abspath(os.path.join(str(cwd or "."), text))


def reveal_in_file_manager(path):
    """Show ``path`` in the system file manager. Return False on failure.

    macOS uses ``open -R`` so Finder selects the file. Windows uses
    ``explorer /select,``. Elsewhere ``xdg-open`` opens the parent folder.
    """
    target = os.path.abspath(os.path.expanduser(str(path or "")))
    if not target or not os.path.exists(target):
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", target])
        elif sys.platform.startswith("win"):
            subprocess.Popen(["explorer", "/select,", target])
        else:
            folder = target if os.path.isdir(target) else (os.path.dirname(target) or target)
            subprocess.Popen(["xdg-open", folder])
        return True
    except OSError:
        return False


def service_picker_items():
    """Return ``OptionPickerModal`` items: every registry service, then a custom-name entry."""
    from hotfix_coder.skills.capabilities import load_services

    items = [{"id": "custom", "label": t("Custom name..."), "hint": ""}]
    for entry in load_services():
        items.append({"id": entry["id"], "label": entry["name"], "hint": entry.get("purpose") or ""})
    return items
