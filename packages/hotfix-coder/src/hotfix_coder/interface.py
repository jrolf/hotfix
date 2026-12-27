"""Full-screen single-column conversation interface: "Slate & Warm Paper".

This is what plain ``bin/hotfix`` opens on a real terminal (``tfc/__main__.py``): one
conversation, drawn as an interface rather than as REPL scrollback. It is a view over
``tfc.conversation.SessionEngine`` exactly like the REPL, the three-pane workbench
(``tfc/tui/app.py``), and the RPC server: it holds no conversation logic, only draws the
events the engine emits and forwards what the person types.

What the person sees, top to bottom:

- a two-row top bar over a hairline rule. The first row is the identity on the left
  (product and workspace), the run facts on the right (model, context use, session cost),
  and the action links at the far right (``logs``, ``settings``, ``copy chat``). The second
  row is the version line, always visible: hotfix coder, the harness generation and
  version, ThoughtFlow, and the Python it is all running on;
- the conversation, in a wide reading column (240 columns, with a few columns of margin on
  each side, so a big terminal shows dense text instead of empty space). The person's
  messages are tinted cards with a bright sky edge, a ``YOU`` label in cool sky-teal text,
  and a small local timestamp; the agent's turns are open prose in warm paper white behind
  a quiet rail (the rail lights up while the turn streams) with a ``HOTFIX`` label. Inside
  an agent turn, in the order they happen: the Strategist's reasoning in a collapsed
  ``ThoughtGroup`` that opens on click, its tool steps as muted rows, each specialist as a
  small role-colored tree, every edit as a red and green diff card, plans and questions as
  cards, and the streamed reply. A finished reply splits its fenced code into
  ``CodeBlockCard``s, each with its own copy control, and ends in a ``TurnFooter`` with the
  elapsed time, per-turn and session cost, the local time, the turn's 16-character event
  stamp, and a second copy control;
- a composer card: a multi-line text area (Enter or the Send button sends; Shift+Enter,
  Option+Enter, or Ctrl+J adds a line, and a trailing backslash works everywhere). While
  the box holds unsent text the status line says "Draft. Enter sends." A "You said" strip
  above the box keeps a few facts from the last sent message. The strip below the box is
  the mode chip (click it to pick a mode), the thinking chip (click it to cycle), and the
  live status.

Keys: Enter send, Shift+Enter newline, Shift+Tab (or Ctrl+T) next mode, Ctrl+S settings,
Ctrl+L event log, Ctrl+P model, Ctrl+K credentials, Ctrl+Y theme, Ctrl+O Hotfix version,
Ctrl+G quote the selection, Esc or Ctrl+C stop the running turn, Ctrl+Q quit. Slash
commands are the engine's. On macOS, Terminal.app and iTerm2 intercept Cmd+S and Cmd+L
before they reach the app, so the buttons in the top bar are the reliable path there; the
Settings Environment tab says exactly what to remap for each.

Every color is an explicit hex value from ``PALETTE`` (``rich_terminal.py``), set through a
registered Textual theme and the CSS below, so nothing inherits the terminal profile's own
foreground.

Threading: the engine calls listeners on its turn-worker thread (and on specialist
threads), while Textual widgets may only be touched on the app's thread. Streamed reply and
reasoning deltas are only appended to plain string buffers (a timer draws them about twelve
times a second); every other event is handed to the app thread with ``call_from_thread``,
which also keeps events in order. Events raised on the app thread itself (a slash command
switching modes) are handled directly, because Textual refuses ``call_from_thread`` there.

Source stays ASCII: glyphs come from ``rich_terminal.GLYPHS`` or are written as ``\\u``
escapes.
"""

import json
import os
import subprocess
import sys
import termios
import threading
import time
import webbrowser

from rich.console import Group
from rich.syntax import Syntax
from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Markdown, OptionList, Rule, Static, TextArea
from textual.widgets.option_list import Option

from hotfix_coder import __version__
from hotfix_coder.panels import DismissibleModal, LogsModal, ModePickerModal, SettingsModal, ShortcutsModal, local_time
from hotfix_coder.onboarding import (
    check_model_readiness,
    classify_turn_failure,
    detect_clipboard_openrouter_key,
    list_local_provider_options,
    provider_readiness_map,
    read_clipboard_text,
    recommended_openrouter_model,
    run_openrouter_oauth_flow,
    certify_saved_model,
    save_custom_local_provider,
    uses_runtime_llm_builder,
    verify_provider_connection,
)
from hotfix_coder.rich_repl import (
    CODE_THEME,
    GLYPHS,
    HIDDEN_TOOLS,
    interface_tool,
    PALETTE,
    SHELL_TOOLS,
    contract_label,
    edit_diff_lines,
    first_line,
    format_tokens,
)
from hotfix_harness.config import (
    assert_policy_safe_provider,
    is_project_meta_path,
    list_tfc_harnesses,
    project_root,
)
from hotfix_harness.sovereignty.credentials import (
    clear_credential,
    describe_credentials,
    save_credential,
    secrets_file_path,
)
from hotfix_harness.sovereignty.trust import is_repo_trusted
from hotfix_coder.repl import short_args
from hotfix_coder.surface import (
    first_prose_lines,
    parse_you_said,
    present_as_prose,
    split_markdown_fences,
    trace_group_summary,
)
from hotfix_coder.themes import DEFAULT_THEME, THEMES, build_palette, normalize_theme, textual_theme, theme_ids

from hotfix_harness.conversation.modes import public_mode_catalog

MODE_ORDER = tuple(m["id"] for m in public_mode_catalog())
# The reading column's maximum width, restored to the original 108-column measure.
COLUMN_WIDTH = 108
SPINNER_FRAMES = "\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f"
KEY_HINTS = (
    "Enter send \u00b7 Shift+Enter newline \u00b7 Shift+Tab mode \u00b7 "
    "Ctrl+S settings \u00b7 Ctrl+L log \u00b7 Ctrl+P model"
)
# The top-right action buttons, in draw order.
ACTION_LABELS = ("\u2699 Settings", "\u2630 View Logs", "\u29c9 Copy Chat")
LINKEDIN_URL = "https://www.linkedin.com/in/jamesrolfsen"
# Keys that mean "newline, not send". Apple Terminal sends a plain Enter for Shift+Enter
# unless the profile maps it, which is why Alt/Option+Enter and Ctrl+J are listed first
# among the reliable alternatives. Textual also decodes the xterm ``modifyOtherKeys``
# report as the odd-looking ``shift+\r`` (see ``Composer._on_key``).
NEWLINE_KEYS = (
    "shift+enter",
    "shift+return",
    "shift+\r",
    "alt+enter",
    "meta+enter",
    "ctrl+enter",
    "ctrl+j",
    "ctrl+\r",
)


def _fit_pieces(entries, room):
    """Return the leading run of ``entries`` whose drawn widths fit in ``room`` columns.

    ``entries`` is ``[(label, value)]`` and a piece is drawn as ``label + " " + value`` (or
    just ``value`` when the label is empty), separated from its neighbours by three spaces
    and a middle dot. Fitting is measured on exactly that drawn text so the caller never has
    to guess at the separator width, and a piece that does not fit ends the run rather than
    being clipped: half a version number is worse than no entry.
    """
    chosen = []
    used = 0
    for label, value in entries:
        piece = ("%s %s" % (label, value)).strip() if label else str(value)
        cost = len(piece) + (5 if chosen else 0)
        if room and used + cost > room:
            break
        chosen.append((label, value))
        used += cost
    return chosen


def is_newline_key(key):
    """Return True when ``key`` means "insert a newline" rather than "send".

    A small wrapper instead of a set membership test because the terminals report
    shifted Enter in three shapes: ``shift+enter`` (CSI-u / kitty protocol),
    ``shift+\\r`` (xterm ``modifyOtherKeys`` level 2, which Textual decodes literally),
    and ``alt+enter`` (Option+Enter in iTerm2 with "Esc+" mapping). Comparing the
    normalized form catches all three without the caller knowing which terminal it is.
    """
    name = str(key or "").lower()
    if name in NEWLINE_KEYS:
        return True
    # ``shift+<CR>`` and ``ctrl+<CR>`` both carry the literal carriage return character.
    return name.endswith(("\r", "return")) and name.split("+")[0] in ("shift", "ctrl", "alt", "meta")


# Escape sequences that make a terminal report the modifier keys a person actually held.
# ``modifyOtherKeys`` level 2 (``>4;2``) is what iTerm2 and Terminal.app understand; the
# kitty progressive-enhancement flag (``>1u``) is already sent by Textual's driver and is
# repeated here only so a terminal that reset it (a resumed tmux pane) gets it back.
ENABLE_KEYS_SEQ = "\x1b[>4;2m"
DISABLE_KEYS_SEQ = "\x1b[>4;0m"


class TerminalInputGuard:
    """Put the tty into a mode where Ctrl+S and Ctrl+L arrive as keys instead of signals.

    Two things have to be true for the Settings and Logs shortcuts to work in the
    terminals this interface actually runs in:

    1. **XON/XOFF flow control must be off.** On a tty with ``IXON`` set, Ctrl+S is
       swallowed by the line discipline and stalls output until Ctrl+Q; the byte never
       reaches the application. Textual's driver already clears it on the file it opens,
       but the guard clears it on the app's own stdin as well, because ``hotfix`` may be
       started under a wrapper that re-enables it.
    2. **The original attributes must be restored.** Leaving a terminal in raw mode with
       flow control disabled changes how the person's next shell behaves, so the guard
       remembers the attributes it found and puts them back on exit.

    Everything is best-effort: a non-tty stdin, a missing ``termios`` (Windows), or a
    permission error leaves the interface working with only the on-screen buttons.
    """

    def __init__(self, stream=None):
        self._stream = stream if stream is not None else sys.stdin
        self._saved = None
        self._tty = False

    def __enter__(self):
        self.enable()
        return self

    def __exit__(self, *_exc):
        self.restore()
        return False

    def enable(self):
        """Clear IXON/IXOFF on stdin and ask the terminal for modifier-rich key reports."""
        try:
            fd = self._stream.fileno()
            if not os.isatty(fd):
                return
            self._saved = termios.tcgetattr(fd)
            attrs = termios.tcgetattr(fd)
            attrs[0] &= ~(termios.IXON | termios.IXOFF)
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
        except (AttributeError, OSError, ValueError, termios.error):
            self._saved = None
            return
        self._tty = True
        self._write(ENABLE_KEYS_SEQ)

    def restore(self):
        """Undo :meth:`enable`, restoring the exact attributes the terminal had."""
        if getattr(self, "_tty", False):
            self._write(DISABLE_KEYS_SEQ)
        if self._saved is None:
            return
        try:
            fd = self._stream.fileno()
            termios.tcsetattr(fd, termios.TCSANOW, self._saved)
        except (AttributeError, OSError, ValueError, termios.error):
            pass
        self._saved = None
        self._tty = False

    def _write(self, sequence):
        """Write one escape sequence to stdout, ignoring a closed or redirected stream."""
        try:
            sys.stdout.write(sequence)
            sys.stdout.flush()
        except (AttributeError, OSError, ValueError):
            pass


def _resolve_version_tag():
    """Return the label shown beside the Hotfix brand in the top bar and welcome card.

    The generation badge is what a person reads and what the Strategist quotes
    back, so it leads: ``NEO-03A``. A forged build switched in via ``/harness``
    shows its folder suffix instead. The package number is available from
    ``hotfix --version`` and ``/self``; putting it here as well made the top
    bar disagree with the agent.
    """
    try:
        from hotfix_harness import HARNESS_GENERATION

        generation = str(HARNESS_GENERATION)
    except Exception:
        generation = ""
    # A forged build carries a manifest beside its ``src`` directory. Only that
    # case overrides the badge, because the folder name is then the version the
    # person chose. An editable install inside ``packages/hotfix-harness`` is
    # not a forged build, and its folder name must not be mistaken for a version.
    try:
        from hotfix_harness.ext.version_forge import inspect_build_identity

        build = inspect_build_identity()
        if build.get("forged") and build.get("forged_id"):
            return str(build["forged_id"])[len("hotfix-"):] or str(build["forged_id"])
    except Exception:
        pass
    return generation or __version__



def theme_name(theme_id):
    """Return the Textual theme name registered for a theme id (``slate-paper`` -> ``tfc-slate-paper``)."""
    return "tfc-" + str(theme_id)


def role_color(role):
    """Return the palette hex for a specialist role (unknown roles share one hue)."""
    return PALETTE.get("role_" + str(role or "").lower(), PALETTE["role_other"])


def tree_indent(hop):
    """Columns before a specialist's tree corner (and rail) at ``hop`` (1 = first level)."""
    return 2 + 3 * max(hop - 1, 0)


def step_text(hop, role, glyph, body, color):
    """Return one trace row: Strategist indent or a specialist's rail, glyph, then body.

    Rows never wrap (a wrapped shell command would start its second row under the rail),
    so long bodies end in an ellipsis.
    """
    line = Text(no_wrap=True, overflow="ellipsis")
    if hop <= 0:
        line.append("  ")
    else:
        line.append(" " * tree_indent(hop))
        line.append(GLYPHS["tree_rail"] + "  ", style=role_color(role))
    line.append(glyph + " ", style=color)
    line.append(body, style=color)
    return line


def trace_row(hop, role, glyph, body, key):
    """Return a zero-argument builder for one trace row, colored by palette ``key``.

    Rows are stored as builders (not finished ``Text``) so a live theme switch can rebuild
    them with the new palette: ``Live.restyle`` calls the builder again.
    """
    return lambda: step_text(hop, role, glyph, body, PALETTE[key])


def tree_open_row(hop, role, label):
    """Return a builder for a specialist's opening line (corner, role name, task label)."""
    def build():
        line = Text(" " * tree_indent(hop), no_wrap=True, overflow="ellipsis")
        line.append(GLYPHS["tree_open"] + " " + role, style="bold " + role_color(role))
        line.append("  " + label, style=PALETTE["agent_text"])
        return line
    return build


def tree_close_row(hop, role, status, failed, seconds):
    """Return a builder for a specialist's closing line (corner, mark, verdict, time)."""
    def build():
        color = role_color(role)
        line = Text(" " * tree_indent(hop), no_wrap=True, overflow="ellipsis")
        line.append(GLYPHS["tree_close"] + " ", style=color)
        line.append(GLYPHS["fail"] if failed else GLYPHS["ok"], style=PALETTE["err"] if failed else PALETTE["ok"])
        line.append(" %s %s" % (role, status), style=color)
        line.append("  %ds" % seconds, style=PALETTE["faint"])
        return line
    return build


def source_roots():
    """Return the engine directory and the interface directory this process loaded.

    The engine path is ``harness_package_root()``. The interface path is the
    ``hotfix_coder`` package directory. When the harness is older and has no
    ``coder_package_root``, this file's own package directory is the interface.
    The strings are filesystem paths, not a guessed checkout.
    """
    from hotfix_harness.tools import common as harness_common

    engine = harness_common.harness_package_root()
    finder = getattr(harness_common, "coder_package_root", None)
    coder = ""
    if callable(finder):
        coder = finder() or ""
    if not coder:
        coder = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    return engine, coder


def _forge_trace_title(name, args):
    """Return a forge header, or empty when this tool start is ordinary work.

    Fork and test name the version so the collapsed summary says what the
    run was. Activate and revert are a question card, not a trace title.
    """
    if name != "manage_harness_version" or not isinstance(args, dict):
        return ""
    action = str(args.get("action") or "")
    version = str(args.get("version") or "").strip()
    if version.startswith("hotfix-"):
        version = version[len("hotfix-"):]
    if not version:
        return ""
    if action == "fork":
        return "Forking hotfix-%s" % version
    if action == "test":
        return "Testing hotfix-%s" % version
    return ""


class Live(Static):
    """A ``Static`` whose content comes from a builder, so a theme switch can redraw it.

    Rich ``Text`` carries literal hex colors, which would stay stale after a theme change.
    Widgets that embed palette colors are built with ``Live(build)``; ``InterfaceApp``
    calls ``restyle()`` on every one of them after swapping the palette.
    """

    def __init__(self, build, **kwargs):
        self._build = build
        super().__init__(build(), **kwargs)

    def restyle(self):
        """Rebuild the content from the (new) palette."""
        self.update(self._build())


class Tag(Static):
    """A label that mouse selection skips, so dragging across a message never copies ``YOU``, ``TFC`` or ``copy``."""

    ALLOW_SELECT = False


class ActionLink(Tag):
    """A quiet clickable word in the top bar that runs a callback instead of copying.

    Same look as ``copylink`` (it is the same kind of small, secondary control) but a
    different intent, so the two stay distinguishable in code and in tests: a ``CopyLink``
    always puts text on the clipboard, an ``ActionLink`` always opens something.
    """

    def __init__(self, on_press, label, **kwargs):
        extra = str(kwargs.pop("classes", "") or "").strip()
        classes = ("copylink " + extra).strip()
        super().__init__(label, classes=classes, **kwargs)
        self._on_press = on_press

    def on_click(self, event):
        event.stop()
        self._on_press()


class AttributionLink(Static):
    """Right-aligned footer credit with a clickable LinkedIn hyperlink for James Rolfsen."""

    def __init__(self, **kwargs):
        label = Text(no_wrap=True)
        label.append("Made with love by ", style=PALETTE["faint"])
        label.append("James Rolfsen", style="underline " + PALETTE["muted"] + " link " + LINKEDIN_URL)
        super().__init__(label, **kwargs)

    def on_click(self, event):
        event.stop()
        try:
            webbrowser.open(LINKEDIN_URL)
        except Exception:
            pass
        self.app._flash("Opening %s" % LINKEDIN_URL)


class CopyLink(Tag):
    """A quiet clickable ``copy`` action that puts ``get_text()`` on the clipboard.

    ``classes`` is merged with the ``copylink`` base rather than replacing it, so a caller
    can add placement classes (``footcopy``, ``stamp``) without losing the shared styling.
    """

    def __init__(self, get_text, what="message", label="copy", **kwargs):
        extra = str(kwargs.pop("classes", "") or "").strip()
        classes = ("copylink " + extra).strip()
        super().__init__(label, classes=classes, **kwargs)
        self._get_text = get_text
        self._what = what

    def on_click(self, event):
        event.stop()
        self.app.copy_text(self._get_text(), self._what)


class Composer(TextArea):
    """The message box: Enter sends, Ctrl+J (or a trailing backslash) adds a line.

    Up on the first line and Down on the last line walk through earlier messages, like a
    shell. Posts ``Composer.Submitted`` with the stripped text; the app decides what a
    message means (slash command, answer, or new turn).
    """

    class Submitted(Message):
        """Posted when the person presses Enter on a non-continued message."""

        def __init__(self, text):
            super().__init__()
            self.text = text

    def __init__(self, **kwargs):
        super().__init__(
            "",
            soft_wrap=True,
            show_line_numbers=False,
            tab_behavior="focus",
            placeholder="Message Hotfix",
            **kwargs,
        )
        self._history = []
        self._cursor = None

    def remember(self, text):
        """Record a sent message for Up/Down recall."""
        if text and (not self._history or self._history[-1] != text):
            self._history.append(text)
        self._cursor = None

    def _recall(self, step):
        """Move through history by ``step`` (-1 older, +1 newer); past the end empties it."""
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
        key = str(event.key or "")
        if key == "enter":
            event.stop()
            event.prevent_default()
            text = self.text.rstrip()
            if text.endswith("\\"):
                self.load_text(text[:-1].rstrip() + "\n")
                self.move_cursor(self.document.end)
                return
            self.post_message(self.Submitted(text.strip()))
            return
        if is_newline_key(key):
            event.stop()
            event.prevent_default()
            self.insert("\n")
            return
        row = self.cursor_location[0]
        if key == "up" and row == 0 and self.selection.is_empty:
            event.stop()
            event.prevent_default()
            self._recall(-1)
            return
        if key == "down" and row == self.document.line_count - 1 and self._cursor is not None:
            event.stop()
            event.prevent_default()
            self._recall(1)
            return
        await super()._on_key(event)


class UserMessage(Vertical):
    """One person message: a tinted card with a sky edge, a ``YOU`` label, a copy link, time.

    The stamp under the text is the same ``YYYY-MM-DD HH:MM:SS`` local format every other
    timestamp in the interface prints, so a person reading back a long session can see when
    each exchange happened without opening the log. ``timestamp=None`` means "now", which is
    the live case; an empty string means "not known", which is how a redrawn session from
    before the event log simply omits the line instead of claiming a wrong time.
    """

    def __init__(self, text, timestamp=None):
        super().__init__(classes="user")
        self.raw_text = str(text)
        self.timestamp = local_time() if timestamp is None else str(timestamp)

    def compose(self):
        with Horizontal(classes="msghead"):
            yield Tag("YOU", classes="who youtag")
            yield CopyLink(lambda: self.raw_text)
        yield Static(Text(self.raw_text), classes="usertext")
        if self.timestamp:
            yield Static(Text(self.timestamp), classes="msgtime")


class TraceHeader(Static):
    """The one line that opens and closes a run of background rows.

    Click it, or press Enter while it is focused. The parent ``TraceGroup``
    owns the rows. This widget only asks it to toggle.
    """

    can_focus = True

    def on_click(self, event):
        event.stop()
        self.parent.toggle()

    def on_key(self, event):
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            self.parent.toggle()


class TraceGroup(Vertical):
    """One run of tool and delegation rows, with a summary header.

    Rows arrive one at a time. One or two start expanded. The third collapses
    the body unless the person has already toggled the header. Collapsing
    hides the rows. It does not drop them, and expanding does not re-run
    anything. A title, when set, replaces the counted summary (a forge or a
    test names itself).

    Reasoning is not a member of this group; it has its own ``ThoughtGroup``, which starts
    collapsed and stays that way until asked, because it is context rather than action.
    """

    def __init__(self):
        super().__init__(classes="trace-group")
        self._entries = []
        self._builders = []
        self._title = ""
        self._user_set = False
        self._expanded = True
        self._started = time.monotonic()
        self._body = None

    def compose(self):
        yield TraceHeader("", classes="trace-header")
        yield Live(self._body_renderable, classes="trace-body")

    def on_mount(self):
        self._body = self.query_one(".trace-body", Live)
        self._refresh()

    def _body_renderable(self):
        """Return every stored row, in the order it was recorded."""
        if not self._builders:
            return Text("")
        return Group(*[make() for make in self._builders])

    def add_row(self, builder, kind="tool", error=""):
        """Remember one row and redraw the header. ``error`` is a first line or empty."""
        self._entries.append({"kind": kind, "error": str(error or "").strip()})
        self._builders.append(builder)
        if not self._user_set and len(self._builders) >= 3:
            self._expanded = False
        self._refresh()

    def set_title(self, title):
        """Use ``title`` as the header instead of the counted summary."""
        self._title = str(title or "").strip()
        self._refresh()

    def toggle(self):
        """Open the rows if they are hidden, or hide them if they are open."""
        self._user_set = True
        self._expanded = not self._expanded
        self._refresh()

    def _refresh(self):
        header = self.query(".trace-header")
        body = self._body or (self.query(".trace-body").first() if self.query(".trace-body") else None)
        if not header:
            return
        mark = "\u25be" if self._expanded else "\u25b8"
        if self._title:
            label = self._title
        else:
            elapsed = time.monotonic() - self._started
            label = trace_group_summary(self._entries, seconds=elapsed)
        # Tool errors land in this label. A raw string would be read as markup
        # and a bracket in the error would throw while the turn is drawing.
        header.first().update(Text("%s %s" % (mark, label)))
        if body is None:
            return
        if self._expanded:
            body.remove_class("collapsed")
            if hasattr(body, "restyle"):
                body.restyle()
        else:
            body.add_class("collapsed")


class ThoughtGroup(Vertical):
    """The strategist's reasoning for part of a turn, collapsed until asked to open.

    The reasoning streams in as deltas. It is inspectable, never the main line: the header
    says how much has been thought so far and the body holds the text. Opening it is the
    same gesture as opening a run of tool rows (click the header, or Enter while it has
    focus), so there is one way to reveal hidden detail in this interface.

    Collapsed by default on purpose. Reasoning is often longer than the reply it produces,
    and a person reading the answer should not have to scroll past it to find the answer.
    """

    can_focus_children = False

    def __init__(self):
        super().__init__(classes="trace-group thought-group")
        self._text = ""
        self._started = time.monotonic()
        self._expanded = False
        self._body = None

    def compose(self):
        yield ThoughtHeader("", classes="trace-header thought-header")
        yield Live(self._body_renderable, classes="trace-body thought-body collapsed")

    def on_mount(self):
        self._body = self.query_one(".thought-body", Live)
        self._refresh()

    def _body_renderable(self):
        """Return the reasoning as wrapped muted prose (empty until something arrives)."""
        if not self._text.strip():
            return Text("")
        return Text(self._text.strip(), style=PALETTE["muted"])

    def append(self, delta):
        """Add one reasoning delta and redraw; the body only re-renders while open."""
        text = str(delta or "")
        if not text:
            return
        self._text += text
        self._refresh()

    @property
    def char_count(self):
        """Return how many characters of reasoning this group holds."""
        return len(self._text)

    @property
    def thought_text(self):
        """Return the reasoning text this group holds (the same string its body draws)."""
        return self._text

    def toggle(self):
        """Open or close the reasoning text."""
        self._expanded = not self._expanded
        self._refresh()

    def _refresh(self):
        header = self.query(".thought-header")
        if header:
            mark = "\u25be" if self._expanded else "\u25b8"
            seconds = int(time.monotonic() - self._started)
            if self._text.strip():
                label = "Thought %s %s chars %s %ds" % (GLYPHS["dot"], format_tokens(self.char_count), GLYPHS["dot"], seconds)
            else:
                label = "Thinking %s %ds" % (GLYPHS["dot"], seconds)
            header.first().update(Text("%s %s" % (mark, label)))
        body = self._body or (self.query(".thought-body").first() if self.query(".thought-body") else None)
        if body is None:
            return
        if self._expanded:
            body.remove_class("collapsed")
            if hasattr(body, "restyle"):
                body.restyle()
        else:
            body.add_class("collapsed")


class ThoughtHeader(Static):
    """The clickable one line that opens and closes a ``ThoughtGroup``."""

    can_focus = True

    def on_click(self, event):
        event.stop()
        self.parent.toggle()

    def on_key(self, event):
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            self.parent.toggle()


class CodeBlockCard(Vertical):
    """One fenced code block from a reply, with its language and a one-click copy.

    The body is Rich's own highlighter over the exact source, so what is copied is exactly
    what is shown. A block is a card rather than an inline part of the Markdown so the copy
    control belongs to the block: a person reading three snippets copies the one they mean.
    """

    def __init__(self, code, lang=""):
        super().__init__(classes="code-card")
        self.code = str(code or "")
        self.lang = str(lang or "").strip()

    def compose(self):
        with Horizontal(classes="code-head"):
            label = self.lang or "code"
            yield Tag(label, classes="code-lang")
            yield CopyLink(lambda: self.code, what="code")
        yield Static(self._highlighted(), classes="code-body")

    def _highlighted(self):
        """Return the block as highlighted text, falling back to plain text."""
        body = self.code.rstrip("\n")
        if not body.strip():
            return Text("")
        try:
            return Syntax(body, self.lang or "text", theme=CODE_THEME, word_wrap=True,
                          background_color=PALETTE["card"], padding=(0, 0))
        except Exception:
            return Text(body)


class ArtifactCard(Vertical):
    """A file body or a command result, shown as the thing the person asked for.

    ``prose`` puts the words first and the filename in the border. A proof
    card puts the command in the border and the output in the body. Copy
    always uses the full text, not the clipped preview.
    """

    def __init__(self, title, body, copy_text, prose=False):
        classes = "card artifact letter" if prose else "card artifact"
        super().__init__(classes=classes)
        self.border_title = str(title or "file")
        self._body = str(body or "")
        self._copy_text = str(copy_text or "")

    def compose(self):
        yield Static(Text(self._body), classes="artifact-body")
        yield CopyLink(lambda: self._copy_text, what="file")


class TurnFooter(Horizontal):
    """The row under a finished agent turn: facts on the left, a copy control on the right.

    Two copy controls per reply is deliberate. The one in the header sits where a person
    looks before reading; this one sits where the reading ends, beside the facts about the
    turn (elapsed time, per-turn cost, session cost, local time, event id). ``build`` is a
    zero-argument builder returning Rich ``Text`` rather than finished text, because a
    theme switch repaints every ``Live`` widget and these colors are literal hex values.
    """

    def __init__(self, build, copy_text, event_id=""):
        super().__init__(classes="turnfooter-row")
        self._build = build
        self._copy_text = copy_text
        self._event_id = str(event_id or "")

    def compose(self):
        foot = Live(self._build, classes="turnfooter")
        yield foot
        if self._event_id:
            trace_link = CopyLink(
                lambda: self._event_id,
                what="trace ID",
                label="Trace: %s" % self._event_id,
                classes="tracelink",
            )
            trace_link.tooltip = "Click to copy trace ID %s" % self._event_id
            yield trace_link
        yield CopyLink(lambda: self._copy_text, what="message", label="copy", classes="footcopy")


class AgentTurn(Vertical):
    """One agent turn: a label, a presence line, then whatever the turn produces.

    The turn is a vertical stack that only grows. Background rows collect in
    a ``TraceGroup`` (a summary that opens). Streamed text goes into a
    ``Markdown`` segment. Cards (diffs, letters, proofs, plans, questions)
    are their own widgets and are not members of the group. Adding prose or
    a card ends the current group, so the next tool run starts a new one.
    ``raw_text()`` is the turn's prose plus the latest tool error, which is
    what the copy link copies.

    Reasoning streams into a ``ThoughtGroup`` that sits above the prose and stays
    collapsed, so the answer is never pushed off the fold by the thinking that produced
    it. ``finalize_markdown()`` runs once a turn is over: it splits the finished reply so
    each fenced code block becomes a ``CodeBlockCard`` with its own copy control. During
    streaming the reply stays one ``Markdown`` widget, because re-splitting a growing
    document twelve times a second would cost more than the feature is worth.
    """

    def __init__(self):
        super().__init__(classes="agent")
        self._group = None
        self._thought = None
        self._segment = None
        self._texts = []
        # Every reply widget this turn mounted, parallel to ``_texts``. ``_segment`` points at
        # the one still accepting updates and is cleared when the segment closes; this list
        # survives that, which is what lets ``finalize_markdown`` convert a finished reply
        # after the turn has already closed its segments.
        self._segments = []
        self._error_line = ""
        self._error_widget = None
        # Every trace row of the whole turn in plain text. The visible rows
        # may be collapsed inside a group. Tests and debugging read this log.
        self.trace_log = []
        # The reasoning of the whole turn, whether or not the group is open.
        self.thought_text = ""

    def compose(self):
        with Horizontal(classes="msghead"):
            yield Tag("HOTFIX", classes="who tfctag")
            yield CopyLink(self.raw_text)
        yield Static("", classes="presence blank")

    def raw_text(self):
        """Return the turn's prose, and the latest tool error when one happened."""
        body = "\n\n".join(text.strip() for text in self._texts if text.strip())
        if self._error_line:
            if body:
                return body + "\n\n" + self._error_line
            return self._error_line
        return body

    def close_segment(self):
        """End the current text segment, so the next text starts a fresh one."""
        self._segment = None

    def set_presence(self, text):
        """Show the live one-liner, or hide it when ``text`` is empty."""
        line = self.query(".presence")
        if not line:
            return
        widget = line.first()
        shown = str(text or "").strip()
        widget.update(Text(shown))
        if shown:
            widget.remove_class("blank")
        else:
            widget.add_class("blank")

    def note_error(self, tool, line):
        """Remember the latest tool failure and keep it under the prose.

        Later prose does not clear it. The line is ``tool: first line``.
        """
        first = " ".join(str(line or "").split())
        self._error_line = "%s: %s" % (tool, first) if first else str(tool)
        self._place_error_line()
        if self._segment is not None and self._texts:
            self._segment.update(self._texts[-1])

    # ------------------------------------------------------------------ reasoning

    def append_thinking(self, delta):
        """Add reasoning text to this turn's open thought group, creating it on first use."""
        text = str(delta or "")
        if not text:
            return
        self.thought_text += text
        if self._thought is None:
            self._thought = ThoughtGroup()
            self.mount(self._thought)
        self._thought.append(text)

    def end_thinking(self):
        """Close the thought group, so later reasoning starts a fresh one after the reply."""
        self._thought = None

    # ------------------------------------------------------------------ prose

    def set_text(self, markdown):
        """Show ``markdown`` as the current text segment, creating it when needed."""
        self._group = None
        self._thought = None
        if self._segment is None:
            # A widget must be mounted before ``update`` works, so a new segment is born
            # with its text; only later updates go through ``update``.
            self._segment = Markdown(markdown, classes="reply")
            self._texts.append(markdown)
            self._segments.append(self._segment)
            self.mount(self._segment)
            self._place_error_line()
            return
        self._texts[-1] = markdown
        self._segment.update(markdown)
        self._place_error_line()

    def finalize_markdown(self):
        """Split every finished reply segment so each fenced code block gets a copy control.

        Runs once per turn (and again when history is redrawn). A segment with no fences is
        left exactly as it is, which keeps the common case free of extra widgets. Segments
        are found through ``_segments`` rather than ``_segment``: the turn has already closed
        its last segment by the time this runs, and a turn that used tools has several
        replies, each of which can carry code.

        A converted segment is replaced by its parts, so the widget order (prose, code card,
        prose, ...) matches the reading order of the original Markdown.
        """
        for segment in list(self._segments):
            if segment.parent is not self:
                continue
            index = self._segments.index(segment)
            text = self._texts[index] if index < len(self._texts) else ""
            parts = split_markdown_fences(text)
            if not any(part["kind"] == "code" for part in parts):
                continue
            before = None
            if self._error_widget is not None and self._error_widget.parent is self:
                before = self._error_widget
            for part in parts:
                if part["kind"] == "prose":
                    widget = Markdown(part["text"], classes="reply")
                else:
                    widget = CodeBlockCard(part["code"], part["lang"])
                if before is not None:
                    self.mount(widget, before=before)
                else:
                    self.mount(widget)
            segment.remove()
        # The list is cleared rather than filtered: a converted segment is gone, and leaving a
        # stale reference would let a second call try to convert a widget that no longer has a
        # parent. The turn only needs this once.
        self._segments = []
        self._segment = None

    def add_trace(self, row, kind="tool", error="", title=""):
        """Append one background row to the open trace group.

        ``row`` is a zero-argument builder returning Rich ``Text``. ``kind``
        is ``tool``, ``thought``, or ``delegation``. ``error`` is the first
        error line, empty on success. ``title`` replaces the counted header
        for this group (a forge or a test). The plain text always lands in
        ``trace_log``, including while the group is collapsed.
        """
        self._segment = None
        self._thought = None
        if self._group is None:
            self._group = TraceGroup()
            self.mount(self._group)
        if title:
            self._group.set_title(title)
        self.trace_log.append(row().plain)
        self._group.add_row(row, kind=kind, error=error)

    def add_block(self, widget):
        """Mount a card and end the open trace group and text segment.

        The card stays outside the group. The next background row starts a
        new group after it.
        """
        self._segment = None
        self._group = None
        self._thought = None
        self.mount(widget)

    def _place_error_line(self):
        """Keep the latest tool error mounted at the end of the turn's prose."""
        if not self._error_line:
            return
        # The line quotes a tool result. Brackets in that result are not markup.
        if self._error_widget is None:
            self._error_widget = Static(Text(self._error_line), classes="error-line")
            self.mount(self._error_widget)
            return
        self._error_widget.update(Text(self._error_line))
        if self._error_widget.parent is self:
            self._error_widget.remove()
            self.mount(self._error_widget)


class QuestionCard(Vertical):
    """A question (or plan approval) with one button per choice, answerable by number too.

    Pressing a button answers with that choice's text. A question that is not
    a plan also offers ``Not now``, which submits ``decline_text`` and does
    not pick option 1. The app then disables the card so a stale question
    cannot be answered twice. Plan approval already has its own decline
    choice, so it does not grow a third button.
    """

    def __init__(self, title, options, is_plan, decline_text="", preface=""):
        super().__init__(classes="card question")
        self.border_title = "Plan approval" if is_plan else "Question"
        self._title = title
        self._options = list(options)
        self._is_plan = is_plan
        self.decline_text = decline_text or "Not now. Keep going with what I asked."
        self._preface = str(preface or "")

    def compose(self):
        if self._preface:
            yield Static(Text(self._preface), classes="hint")
        yield Markdown(str(self._title or "Question"), classes="question-text")
        for index, option in enumerate(self._options, start=1):
            label = "%d  %s" % (index, option)
            variant = "primary" if index == 1 else "default"
            yield Button(label, name=str(index - 1), variant=variant, classes="choice")
        if not self._is_plan:
            yield Button("Not now", name="decline", classes="choice decline")
        if self._is_plan:
            hint = "1 or /build builds in agent mode; 2 or any feedback keeps planning"
        elif self._options:
            hint = "press a button, type its number, or answer in your own words. Not now leaves this question and returns to the composer."
        else:
            hint = "type your answer below. Not now leaves this question and returns to the composer."
        yield Static(Text(hint), classes="hint")

    def settle(self):
        """Disable the choices once the question has been answered or superseded."""
        for button in self.query(Button):
            button.disabled = True


class RecoveryCard(Vertical):
    """Structured plain-English card rendered when a model or API call fails for lack of connection.

    Replaces raw ``(No reply: ... HTTP 401: {...})`` error dumps with a readable diagnosis,
    concrete steps, and interactive buttons that open the masked credential / local-server
    setup flow directly in place.
    """

    def __init__(self, failure):
        super().__init__(classes="card errorcard recovery")
        self._failure = dict(failure or {})
        self.border_title = str(self._failure.get("title") or "Model Connection Needed")

    def compose(self):
        summary = str(self._failure.get("summary") or "The model request could not be completed.")
        yield Static(Text(summary, style="bold " + PALETTE["agent_text"]), classes="recovery-summary")
        for step in self._failure.get("steps") or []:
            yield Static(Text("  %s %s" % (GLYPHS["dot"], step), style=PALETTE["muted"]), classes="recovery-step")
        technical = str(self._failure.get("technical") or "").strip()
        if technical:
            yield Static(Text("  " + technical, style=PALETTE["faint"]), classes="recovery-tech")
        actions = list(self._failure.get("actions") or [])
        if actions:
            with Horizontal(classes="recovery-actions"):
                for index, act in enumerate(actions):
                    slot = str(act.get("secret_slot") or "")
                    btn_name = "recovery:%s:%s" % (act.get("id") or "setup", slot)
                    variant = "primary" if index == 0 else "default"
                    yield Button(str(act.get("label") or "Configure"), name=btn_name, variant=variant, classes="recovery-btn")


class ModelPickerModal(DismissibleModal):
    """Modal picker for switching the active model from the catalog or by custom ID.

    Typing in the filter input narrows the catalog list live; typing any custom
    ``provider/model-id`` (or OpenRouter slug) adds a custom top choice so pressing Enter
    switches immediately. Dismisses with ``(provider, model_id)`` or ``None``.
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel", priority=True),
    ]

    def __init__(self, models, current_provider, current_model, parse_target, readiness_by_provider=None):
        super().__init__()
        self._models = list(models)
        self._current_provider = str(current_provider or "")
        self._current_model = str(current_model or "")
        self._parse_target = parse_target
        self._readiness_by_provider = dict(readiness_by_provider or {})
        self._visible_targets = []

    def compose(self):
        with Vertical(id="model-dialog"):
            header = Text()
            header.append(GLYPHS["brand"] + " Switch Model", style="bold " + PALETTE["heading"])
            header.append("   %s/%s" % (self._current_provider, self._current_model), style=PALETTE["muted"])
            yield Static(header, id="model-title")
            yield Input(
                placeholder="Filter catalog or type provider/model-id...",
                id="model-filter",
            )
            yield OptionList(id="model-list")
            with Horizontal(id="model-buttons"):
                yield Button("Close", id="model-close")
            yield Static(
                Text("Up/Down navigate \u00b7 Enter select \u00b7 Esc cancel \u00b7 auto-saved",
                     style=PALETTE["faint"]),
                id="model-hint",
            )

    def on_button_pressed(self, event):
        if event.button.id == "model-close":
            event.stop()
            self.action_cancel()

    def on_mount(self):
        self._rebuild_options("")
        self.query_one("#model-filter", Input).focus()

    def _rebuild_options(self, query):
        """Populate the option list from ``self._models`` filtered by ``query``."""
        option_list = self.query_one("#model-list", OptionList)
        option_list.clear_options()
        self._visible_targets = []
        needle = str(query or "").strip().lower()

        exact_match = False
        for item in self._models:
            full_id = "%s/%s" % (item["provider"], item["id"])
            haystack = "%s %s %s" % (full_id, item["id"], item["name"])
            if needle and needle not in haystack.lower():
                continue
            if needle in (full_id.lower(), item["id"].lower()):
                exact_match = True
            is_active = (item["provider"] == self._current_provider and item["id"] == self._current_model)
            row = Text(no_wrap=True, overflow="ellipsis")
            row.append("* " if is_active else "  ", style=PALETTE["ok"] if is_active else PALETTE["faint"])
            row.append(full_id, style=("bold " + PALETTE["heading"]) if is_active else PALETTE["agent_text"])
            if item["name"] and item["name"] != item["id"]:
                row.append("  " + item["name"], style=PALETTE["muted"])
            prov_info = self._readiness_by_provider.get(item["provider"])
            if prov_info and not prov_info.get("ready"):
                row.append("  [%s]" % prov_info["badge"], style=PALETTE["warn"])
            option_list.add_option(Option(row))
            self._visible_targets.append((item["provider"], item["id"]))

        raw = str(query or "").strip()
        if raw and not exact_match:
            try:
                prov, mod = self._parse_target(raw)
                custom_row = Text()
                custom_row.append("+ ", style=PALETTE["accent"])
                custom_row.append("Use custom: %s/%s" % (prov, mod), style="bold " + PALETTE["accent"])
                option_list.add_option(Option(custom_row))
                self._visible_targets.append((prov, mod))
            except ValueError:
                pass

        if self._visible_targets:
            option_list.highlighted = 0

    def on_input_changed(self, event):
        self._rebuild_options(event.value)

    def on_input_submitted(self, event):
        self._select_highlighted()

    def on_option_list_option_selected(self, event):
        idx = event.option_index
        if 0 <= idx < len(self._visible_targets):
            self.dismiss(self._visible_targets[idx])

    def on_key(self, event):
        option_list = self.query_one("#model-list", OptionList)
        if event.key == "down":
            event.stop()
            event.prevent_default()
            option_list.action_cursor_down()
        elif event.key == "up":
            event.stop()
            event.prevent_default()
            option_list.action_cursor_up()

    def _select_highlighted(self):
        option_list = self.query_one("#model-list", OptionList)
        idx = option_list.highlighted
        if idx is not None and 0 <= idx < len(self._visible_targets):
            self.dismiss(self._visible_targets[idx])
            return
        raw = self.query_one("#model-filter", Input).value.strip()
        if raw:
            try:
                self.dismiss(self._parse_target(raw))
                return
            except ValueError:
                pass
        self.dismiss(None)

    def action_cancel(self):
        self.dismiss(None)


class ThemePickerModal(DismissibleModal):
    """Modal list of the color themes with live preview.

    Moving the highlight applies that theme to the whole app immediately (the app behind
    the dim backdrop repaints); Enter keeps it and Esc restores the theme that was active
    when the picker opened. Dismisses with the chosen theme id, or ``None`` on cancel.
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(self, current_theme):
        super().__init__()
        self._original = normalize_theme(current_theme)
        self._ids = theme_ids()

    def compose(self):
        with Vertical(id="theme-dialog"):
            yield Static(Text(GLYPHS["brand"] + " Color theme"), id="theme-title")
            yield OptionList(id="theme-list")
            with Horizontal(id="theme-buttons"):
                yield Button("Close", id="theme-close")
            yield Static(Text("Up/Down preview \u00b7 Enter keep \u00b7 Esc cancel \u00b7 auto-saved"), id="theme-hint")

    def on_button_pressed(self, event):
        if event.button.id == "theme-close":
            event.stop()
            self.action_cancel()

    def on_mount(self):
        option_list = self.query_one("#theme-list", OptionList)
        for theme_id in self._ids:
            palette = build_palette(theme_id)
            row = Text(no_wrap=True, overflow="ellipsis")
            for key in ("canvas", "user_edge", "agent_label", "accent", "ok", "warn", "err"):
                row.append("\u2588\u2588", style="%s on %s" % (palette[key], palette["canvas"]))
            marker = "* " if theme_id == self._original else "  "
            row.append("  %s%s" % (marker, THEMES[theme_id]["label"]))
            option_list.add_option(Option(row))
        option_list.highlighted = self._ids.index(self._original)
        option_list.focus()

    def on_option_list_option_highlighted(self, event):
        index = event.option_index
        if index is not None and 0 <= index < len(self._ids):
            self.app.preview_theme(self._ids[index])

    def on_option_list_option_selected(self, event):
        self.dismiss(self._ids[event.option_index])

    def action_cancel(self):
        self.app.preview_theme(self._original)
        self.dismiss(None)


class HarnessPickerModal(DismissibleModal):
    """Modal list of the conversational ThoughtFlow Coder builds (``/harness``, Ctrl+O).

    Enter dismisses with the chosen build id (``tfc-v4c``); Esc dismisses with ``None``. The
    app then asks the engine to switch, which saves the session and restarts into that build.
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(self, builds):
        super().__init__()
        self._builds = list(builds)

    def compose(self):
        with Vertical(id="harness-dialog"):
            yield Static(Text(GLYPHS["brand"] + " Hotfix version"), id="harness-title")
            yield OptionList(id="harness-list")
            with Horizontal(id="harness-buttons"):
                yield Button("Close", id="harness-close")
            yield Static(Text("Enter switch \u00b7 Esc cancel \u00b7 the conversation carries over"), id="harness-hint")

    def on_button_pressed(self, event):
        if event.button.id == "harness-close":
            event.stop()
            self.action_cancel()

    def on_mount(self):
        option_list = self.query_one("#harness-list", OptionList)
        active_index = 0
        for index, build in enumerate(self._builds):
            marker = "* " if build["active"] else "  "
            # ``label`` is set by the harness listing: the generation badge for
            # the built-in build, the forged summary for a fork. Falling back to
            # the raw version keeps older harnesses renderable.
            name = build.get("label") or build["version"]
            if build["active"]:
                name = "%s - active" % name
            option_list.add_option(Option(Text("%s%s" % (marker, name), no_wrap=True)))
            if build["active"]:
                active_index = index
        option_list.highlighted = active_index
        option_list.focus()

    def on_option_list_option_selected(self, event):
        self.dismiss(self._builds[event.option_index]["id"])

    def action_cancel(self):
        self.dismiss(None)


class KeyEditModal(DismissibleModal):
    """Masked entry for one credential (or a new custom one when ``name`` is empty).

    Enter saves; Esc cancels. Dismisses with ``{"action": "save", "name", "value"}``,
    ``{"action": "clear", "name"}`` (only offered when the key is in secrets.json), or ``None``.
    The value box is a password field, so the key is never drawn on screen.
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(self, name="", label="", in_file=False):
        super().__init__()
        self._name = name
        self._label = label or name
        self._in_file = in_file

    def compose(self):
        with Vertical(id="keys-dialog"):
            title = "Add custom key" if not self._name else "Set %s" % self._label
            yield Static(Text(GLYPHS["brand"] + " " + title), id="keys-title")
            if not self._name:
                yield Input(placeholder="Name, e.g. BRAVE_API_KEY or MY_MCP_TOKEN", id="keys-name")
            yield Input(placeholder="Value (hidden)", password=True, id="keys-value")
            with Horizontal(id="keys-buttons"):
                yield Button("Save", id="keys-save")
                if self._in_file:
                    yield Button("Clear", id="keys-clear")
                yield Button("Cancel", id="keys-cancel")
            yield Static(Text("Enter save \u00b7 Esc cancel \u00b7 stored in %s (mode 0600)" % secrets_file_path()), id="keys-hint")

    def on_mount(self):
        first = "#keys-name" if not self._name else "#keys-value"
        self.query_one(first, Input).focus()

    def _save(self):
        name = self._name or self.query_one("#keys-name", Input).value.strip()
        value = self.query_one("#keys-value", Input).value
        self.dismiss({"action": "save", "name": name, "value": value})

    def on_input_submitted(self, event):
        if event.input.id == "keys-name":
            self.query_one("#keys-value", Input).focus()
        else:
            self._save()

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "keys-save":
            self._save()
        elif event.button.id == "keys-clear":
            self.dismiss({"action": "clear", "name": self._name})
        else:
            self.dismiss(None)

    def action_cancel(self):
        self.dismiss(None)


class KeysModal(DismissibleModal):
    """List of every credential slot with its status; pick one to set, replace, or clear it.

    Rows come from ``describe_credentials`` (built-in slots, ``$VAR`` placeholders in the MCP
    configs, and anything already in secrets.json). The top row opens guided two-path model
    setup; the last row adds a custom key. Values are only ever typed into ``KeyEditModal``
    and written to secrets.json; this list shows status.
    """

    BINDINGS = [Binding("escape", "cancel", "Close", priority=True)]

    def __init__(self, cwd):
        super().__init__()
        self._cwd = cwd
        self._rows = []
        self._targets = []

    def compose(self):
        with Vertical(id="keys-dialog"):
            yield Static(Text(GLYPHS["brand"] + " API credentials"), id="keys-title")
            yield OptionList(id="keys-list")
            with Horizontal(id="keys-buttons"):
                yield Button("Close", id="keys-close")
            yield Static(
                Text("Enter set/replace \u00b7 Esc close \u00b7 file: %s \u00b7 CLI: hotfix secrets set <NAME>" % secrets_file_path()),
                id="keys-hint",
            )

    def on_button_pressed(self, event):
        if event.button.id == "keys-close":
            event.stop()
            self.action_cancel()

    def on_mount(self):
        self._populate()
        self.query_one("#keys-list", OptionList).focus()

    def _populate(self, keep=0):
        option_list = self.query_one("#keys-list", OptionList)
        option_list.clear_options()
        self._rows = describe_credentials(cwd=self._cwd, trusted=is_repo_trusted(self._cwd))
        self._targets = []
        option_list.add_option(
            Option(Text("  " + GLYPHS["brand"] + " Guided model setup (OpenRouter or Local Server)", style="bold " + PALETTE["accent"]))
        )
        self._targets.append("setup")
        category = None
        for row in self._rows:
            if row["category"] != category:
                category = row["category"]
                option_list.add_option(Option(Text(category, style="bold " + PALETTE["heading"]), disabled=True))
                self._targets.append(None)
            line = Text(no_wrap=True, overflow="ellipsis")
            line.append("  %-24s " % row["name"])
            if row["configured"]:
                line.append("set", style=PALETTE["ok"])
                line.append("  %s %s" % (row["source"], row["masked_hint"]), style=PALETTE["muted"])
            else:
                line.append("not set", style=PALETTE["faint"])
            if row.get("purpose"):
                line.append("  \u00b7 %s" % row["purpose"], style=PALETTE["faint"])
            option_list.add_option(Option(line))
            self._targets.append(row)
        option_list.add_option(Option(Text("  + Add custom key", style=PALETTE["accent"])))
        self._targets.append("add")
        option_list.highlighted = min(keep, len(self._targets) - 1)

    def on_option_list_option_selected(self, event):
        target = self._targets[event.option_index]
        if target is None:
            return
        if target == "setup":
            self.dismiss("open_setup")
            return
        if target == "add":
            modal = KeyEditModal()
        else:
            modal = KeyEditModal(name=target["name"], label=target["label"], in_file=target["in_file"])
        index = event.option_index
        self.app.push_screen(modal, lambda result: self._after_edit(result, index))

    def _after_edit(self, result, index):
        message = ""
        if result:
            try:
                if result["action"] == "save":
                    message = "Saved %s." % save_credential(result["name"], result["value"])
                elif clear_credential(result["name"]):
                    message = "Cleared %s from secrets.json." % result["name"]
                else:
                    message = "%s was not in secrets.json." % result["name"]
            except ValueError as exc:
                message = str(exc)
        self._populate(keep=index)
        if message:
            self.query_one("#keys-hint", Static).update(Text(message, style=PALETTE["accent"]))
        self.query_one("#keys-list", OptionList).focus()

    def action_cancel(self):
        self.dismiss(None)


class SetupModal(DismissibleModal):
    """Two-path Step-0 model onboarding screen: OpenRouter cloud catalog vs. Local Model Server.

    Holds no plaintext secret in transcript memory: API keys are entered in masked ``password=True``
    fields, verified against the target endpoint, and saved straight to mode-0600 ``secrets.json``.
    Dismisses with ``{"configured": True, "provider": str, "model": str}`` or ``None``.
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel", priority=True),
    ]

    def __init__(self, engine, initial_tab="openrouter", pending_message=""):
        super().__init__()
        self._engine = engine
        self._active_tab = "local" if initial_tab == "local" else "openrouter"
        self._queued_user_prompt = str(pending_message or "").strip()
        self._or_models = [
            row for row in engine.list_models()
            if row.get("provider") == "openrouter"
        ]
        self._local_options = list_local_provider_options(
            config=engine.session.config,
            probe=True,
            cwd=engine.session.cwd,
        )
        self._allow_offline_or = False
        self._allow_offline_local = False
        self._clipboard_or_key = detect_clipboard_openrouter_key()
        self._oauth_cancel = threading.Event()
        self._oauth_running = False

    def compose(self):
        any_live = any(opt.get("ready") for opt in self._local_options)
        local_tab_label = "2 \u00b7 Local Model Server (LIVE)" if any_live else "2 \u00b7 Local Model Server"
        with Vertical(id="setup-dialog"):
            yield Static(Text(GLYPHS["brand"] + " Connect an AI Model"), id="setup-title")
            if self._queued_user_prompt:
                yield Static(
                    Text("Once connected, Hotfix will automatically send your queued message.", style=PALETTE["accent"]),
                    id="setup-pending-note",
                )
            if any_live:
                top_live = [opt for opt in self._local_options if opt.get("ready")][0]
                live_model = (", serving %s" % top_live["detected_models"][0]) if top_live["detected_models"] else ""
                yield Static(
                    Text(
                        "%s Live local server detected: %s (%s%s)"
                        % (GLYPHS["ok"], top_live["name"], top_live["base_url"], live_model),
                        style=PALETTE["ok"],
                    ),
                    id="setup-live-banner",
                )

            with Horizontal(id="setup-tabs"):
                yield Button("1 \u00b7 OpenRouter (Cloud API)", id="setup-tab-or", variant="primary")
                yield Button(local_tab_label, id="setup-tab-local")

            with Vertical(id="setup-or-pane"):
                yield Static(
                    Text(
                        "One API key unlocks Qwen 4, DeepSeek, GLM-5.3, Claude, and GPT routes.\n"
                        "Get a key at https://openrouter.ai/keys \u00b7 Saved locally in %s (mode 0600)."
                        % secrets_file_path(),
                        style=PALETTE["muted"],
                    ),
                    classes="setup-lead",
                )
                yield Input(
                    placeholder="Paste OPENROUTER_API_KEY (sk-or-..., hidden)",
                    password=True,
                    id="setup-or-key",
                )
                with Horizontal(classes="setup-buttons"):
                    yield Button("Connect with OpenRouter (1-Click)", id="setup-or-oauth", variant="primary")
                    yield Button("Open openrouter.ai/keys", id="setup-or-open-url")
                    yield Button("Paste from Clipboard", id="setup-or-paste")
                    if self._clipboard_or_key:
                        yield Button("Use sk-or-... from Clipboard", id="setup-or-use-clipboard", variant="primary")
                yield OptionList(id="setup-or-models")
                with Horizontal(classes="setup-buttons"):
                    yield Button("Verify & Connect", id="setup-or-save", variant="primary")
                    yield Button("Use Local Model Instead", id="setup-go-local")
                    yield Button("Cancel", id="setup-or-cancel")

            with Vertical(id="setup-local-pane"):
                yield Static(
                    Text(
                        "Connect directly to a local OpenAI-compatible server (MLX, vLLM, SGLang, llama.cpp, Ollama, or custom URL).",
                        style=PALETTE["muted"],
                    ),
                    classes="setup-lead",
                )
                yield OptionList(id="setup-local-list")
                yield Input(placeholder="Base URL, e.g. http://localhost:8080/v1", id="setup-local-url")
                yield Input(placeholder="Model ID (e.g. default or qwen4)", id="setup-local-model")
                yield Input(
                    placeholder="Optional local API key (leave blank unless server requires auth)",
                    password=True,
                    id="setup-local-key",
                )
                with Horizontal(classes="setup-buttons"):
                    yield Button("Test & Connect", id="setup-local-save", variant="primary")
                    yield Button("Rescan Ports", id="setup-local-rescan")
                    yield Button("Cancel", id="setup-local-cancel")

            yield Static(
                Text("Enter verify & save \u00b7 Up/Down pick model \u00b7 Esc cancel", style=PALETTE["faint"]),
                id="setup-status",
            )

    def on_mount(self):
        self._populate_or_models()
        self._populate_local_list()
        self._set_tab(self._active_tab)

    def _populate_or_models(self):
        option_list = self.query_one("#setup-or-models", OptionList)
        option_list.clear_options()
        current_prov = str(self._engine.session.config.get("default_provider") or "")
        current_mod = str(self._engine.session.config.get("default_model") or "")
        default_mod = recommended_openrouter_model(
            self._or_models,
            current_provider=current_prov,
            current_model=current_mod,
        )
        highlight_idx = 0
        for idx, item in enumerate(self._or_models):
            is_cur = item["id"] == default_mod
            if is_cur:
                highlight_idx = idx
            row = Text(no_wrap=True, overflow="ellipsis")
            row.append("* " if is_cur else "  ", style=PALETTE["ok"] if is_cur else PALETTE["faint"])
            row.append(item["id"], style=("bold " + PALETTE["heading"]) if is_cur else PALETTE["agent_text"])
            if item.get("name") and item["name"] != item["id"]:
                row.append("  " + item["name"], style=PALETTE["muted"])
            option_list.add_option(Option(row))
        if self._or_models:
            option_list.highlighted = highlight_idx

    def _populate_local_list(self):
        option_list = self.query_one("#setup-local-list", OptionList)
        option_list.clear_options()
        for opt in self._local_options:
            row = Text(no_wrap=True, overflow="ellipsis")
            if opt.get("ready"):
                row.append("\u25cf LIVE     ", style="bold " + PALETTE["ok"])
            elif opt.get("auth_required"):
                row.append("\u25cb AUTH     ", style=PALETTE["warn"])
            else:
                row.append("\u25cb offline  ", style=PALETTE["faint"])
            row.append("%-26s " % opt["name"], style=PALETTE["agent_text"])
            row.append(opt["base_url"], style=PALETTE["muted"])
            if opt.get("detected_models"):
                row.append("  (%s)" % opt["detected_models"][0], style=PALETTE["ok"])
            option_list.add_option(Option(row))
        option_list.add_option(
            Option(Text("+ Custom OpenAI-compatible URL (http://host:port/v1)", style="bold " + PALETTE["accent"]))
        )
        option_list.highlighted = 0
        self._sync_local_fields(0)

    def _sync_local_fields(self, index):
        self._allow_offline_local = False
        url_input = self.query_one("#setup-local-url", Input)
        mod_input = self.query_one("#setup-local-model", Input)
        if 0 <= index < len(self._local_options):
            chosen = self._local_options[index]
            url_input.value = chosen["base_url"]
            mod_input.value = chosen["default_model"]
        else:
            url_input.value = ""
            mod_input.value = "default"

    def _set_tab(self, tab_name):
        self._active_tab = "local" if tab_name == "local" else "openrouter"
        or_pane = self.query_one("#setup-or-pane")
        local_pane = self.query_one("#setup-local-pane")
        or_btn = self.query_one("#setup-tab-or", Button)
        local_btn = self.query_one("#setup-tab-local", Button)
        if self._active_tab == "openrouter":
            or_pane.remove_class("hidden")
            local_pane.add_class("hidden")
            or_btn.variant = "primary"
            local_btn.variant = "default"
            self.query_one("#setup-or-key", Input).focus()
        else:
            or_pane.add_class("hidden")
            local_pane.remove_class("hidden")
            or_btn.variant = "default"
            local_btn.variant = "primary"
            self.query_one("#setup-local-list", OptionList).focus()

    def _set_status(self, message, color_key="faint"):
        self.query_one("#setup-status", Static).update(Text(str(message), style=PALETTE.get(color_key, PALETTE["faint"])))

    def on_key(self, event):
        if self._active_tab == "openrouter" and isinstance(self.focused, Input) and self.focused.id == "setup-or-key":
            models_list = self.query_one("#setup-or-models", OptionList)
            if event.key == "down":
                event.stop()
                event.prevent_default()
                models_list.action_cursor_down()
            elif event.key == "up":
                event.stop()
                event.prevent_default()
                models_list.action_cursor_up()

    def on_option_list_option_highlighted(self, event):
        if event.option_list.id == "setup-local-list" and event.option_index is not None:
            self._sync_local_fields(event.option_index)

    def on_option_list_option_selected(self, event):
        if event.option_list.id == "setup-or-models":
            self._save_openrouter()
            return
        if event.option_list.id == "setup-local-list":
            if event.option_index == len(self._local_options):
                self.query_one("#setup-local-url", Input).focus()
            else:
                self._save_local()

    def on_input_changed(self, event):
        if event.input.id == "setup-or-key":
            self._allow_offline_or = False
        elif event.input.id in ("setup-local-url", "setup-local-model", "setup-local-key"):
            self._allow_offline_local = False

    def on_input_submitted(self, event):
        if event.input.id == "setup-or-key":
            self._save_openrouter()
        elif event.input.id == "setup-local-url":
            self.query_one("#setup-local-model", Input).focus()
        elif event.input.id in ("setup-local-model", "setup-local-key"):
            self._save_local()

    def on_button_pressed(self, event):
        event.stop()
        bid = event.button.id
        if bid == "setup-tab-or":
            self._set_tab("openrouter")
        elif bid in ("setup-tab-local", "setup-go-local"):
            self._set_tab("local")
        elif bid == "setup-or-oauth":
            self._start_openrouter_oauth()
        elif bid == "setup-or-open-url":
            opened = False
            try:
                opened = bool(webbrowser.open("https://openrouter.ai/keys"))
            except Exception:
                opened = False
            self._set_status(
                "Opened https://openrouter.ai/keys in your browser. Copy your sk-or-... key and click Paste from Clipboard."
                if opened
                else "Visit https://openrouter.ai/keys in your browser, copy your sk-or-... key, and paste it above.",
                "ok" if opened else "muted",
            )
        elif bid == "setup-or-paste":
            clip = read_clipboard_text()
            if not clip:
                self._set_status("Clipboard is empty. Copy your OpenRouter key (sk-or-...) and try again.", "warn")
                self.query_one("#setup-or-key", Input).focus()
                return
            key_input = self.query_one("#setup-or-key", Input)
            key_input.value = clip
            self._allow_offline_or = False
            self._set_status("Pasted key from clipboard (hidden). Press Enter or Verify & Connect.", "ok")
            key_input.focus()
        elif bid == "setup-or-use-clipboard":
            if not self._clipboard_or_key:
                self._set_status("No sk-or-... key found in clipboard.", "warn")
                return
            self.query_one("#setup-or-key", Input).value = self._clipboard_or_key
            self._save_openrouter()
        elif bid == "setup-or-save":
            self._save_openrouter()
        elif bid == "setup-local-save":
            self._save_local()
        elif bid == "setup-local-rescan":
            self._local_options = list_local_provider_options(
                config=self._engine.session.config,
                probe=True,
                cwd=self._engine.session.cwd,
            )
            self._populate_local_list()
            live_cnt = sum(1 for row in self._local_options if row.get("ready"))
            self._set_status(
                "Rescanned local ports: %d live server(s) detected." % live_cnt,
                "ok" if live_cnt else "muted",
            )
        elif bid in ("setup-or-cancel", "setup-local-cancel"):
            self.dismiss(None)

    def _selected_or_model(self):
        models_list = self.query_one("#setup-or-models", OptionList)
        idx = models_list.highlighted
        if idx is not None and 0 <= idx < len(self._or_models):
            return self._or_models[idx]["id"]
        current_prov = self._engine.session.config.get("default_provider")
        current_mod = self._engine.session.config.get("default_model")
        return recommended_openrouter_model(
            self._or_models,
            current_provider=current_prov,
            current_model=current_mod,
        )

    def _save_openrouter(self):
        raw_key = self.query_one("#setup-or-key", Input).value.strip()
        if not raw_key:
            self._set_status(
                "Paste your OpenRouter API key (sk-or-...) above, or click '2 \u00b7 Local Model Server'.",
                "warn",
            )
            self.query_one("#setup-or-key", Input).focus()
            return

        check = verify_provider_connection("openrouter", api_key=raw_key)
        if not check["ok"]:
            if check["network_error"] and not self._allow_offline_or:
                self._allow_offline_or = True
                self._set_status("%s Press Enter again to save key offline anyway." % check["message"], "warn")
                return
            if not check["network_error"]:
                self._set_status(check["message"], "err")
                self.query_one("#setup-or-key", Input).focus()
                return

        chosen_mod = self._selected_or_model()
        woke = False
        if check.get("ok"):
            self._set_status("Certifying %s and its thinking levels..." % chosen_mod, "muted")
            from hotfix_harness.certification import connect_provider
            probe = connect_provider(
                "openrouter",
                chosen_mod,
                api_key=raw_key,
                api_key_slot="OPENROUTER_API_KEY",
            )
            if not probe.get("ok"):
                self._set_status(probe.get("message") or "The model did not answer.", "err")
                return
            woke = True

        try:
            if not woke:
                save_credential("OPENROUTER_API_KEY", raw_key)
            self._engine.set_model("openrouter", chosen_mod)
        except ValueError as exc:
            self._set_status(str(exc), "err")
            return
        # An offline key save stores the selection. It does not mean the model answered.
        self.dismiss({"configured": woke, "provider": "openrouter", "model": chosen_mod})

    def _save_local(self):
        local_list = self.query_one("#setup-local-list", OptionList)
        idx = local_list.highlighted if local_list.highlighted is not None else 0
        is_custom = idx >= len(self._local_options)
        preset = None if is_custom else self._local_options[idx]

        base_url = self.query_one("#setup-local-url", Input).value.strip()
        model_id = self.query_one("#setup-local-model", Input).value.strip() or "default"
        raw_key = self.query_one("#setup-local-key", Input).value.strip()

        prov_id = "local-custom" if is_custom else preset["provider"]
        if not base_url and preset:
            base_url = preset["base_url"]
        if not base_url:
            self._set_status("Enter the local server Base URL (for example http://localhost:8000/v1).", "warn")
            self.query_one("#setup-local-url", Input).focus()
            return

        try:
            assert_policy_safe_provider(
                prov_id,
                base_url=base_url,
                model_id=model_id,
                config=self._engine.session.config,
            )
        except ValueError as exc:
            self._set_status(str(exc), "err")
            return

        slot = (preset.get("secret_slot") if preset else "") or ""
        check = verify_provider_connection(prov_id, base_url=base_url, api_key=raw_key)
        if check.get("models") and model_id == "default" and prov_id != "mlx":
            model_id = check["models"][0]
            self.query_one("#setup-local-model", Input).value = model_id

        if check["auth_required"]:
            self._set_status(
                "%s Enter the local API key in the masked field above." % check["message"],
                "warn",
            )
            self.query_one("#setup-local-key", Input).focus()
            return

        if not check["ok"] and not self._allow_offline_local:
            self._allow_offline_local = True
            self.query_one("#setup-local-save", Button).label = "Save Anyway (Offline)"
            self._set_status(
                "%s Start the server and click Rescan, or press Enter again to save anyway." % check["message"],
                "warn",
            )
            return

        woke = False
        if check.get("ok"):
            self._set_status("Certifying %s and its thinking levels..." % model_id, "muted")
            from hotfix_harness.certification import connect_provider, provider_label_from_url
            target_slot = slot or ("MLX_API_KEY" if raw_key else "")
            custom_save = is_custom or (preset and base_url.rstrip("/") != preset["base_url"].rstrip("/"))
            probe = connect_provider(
                prov_id if is_custom or not custom_save else (prov_id + "-custom"),
                model_id,
                api_key=raw_key,
                base_url=base_url,
                name=provider_label_from_url(base_url) if custom_save else "",
                api_key_slot=target_slot if raw_key else "",
                local=True,
                config=self._engine.session.config,
            )
            if not probe.get("ok"):
                self._set_status(probe.get("message") or "The model did not answer.", "err")
                return
            woke = True
            prov_id = probe.get("provider") or prov_id
            model_id = probe.get("model") or model_id

        try:
            if raw_key and not woke:
                save_credential(slot or "MLX_API_KEY", raw_key)
            if not woke and (is_custom or (preset and base_url.rstrip("/") != preset["base_url"].rstrip("/"))):
                saved = save_custom_local_provider(
                    prov_id if is_custom else (prov_id + "-custom"),
                    base_url=base_url,
                    model_id=model_id,
                    api_key_slot=(slot or "MLX_API_KEY") if raw_key else "",
                    config=self._engine.session.config,
                )
                prov_id = saved["provider"]
                model_id = saved["model"]
            self._engine.set_model(prov_id, model_id)
        except ValueError as exc:
            self._set_status(str(exc), "err")
            return
        # Saving an unreachable server keeps the selection. It does not say the model is connected.
        self.dismiss({"configured": woke, "provider": prov_id, "model": model_id})

    def _start_openrouter_oauth(self):
        """Open the browser PKCE flow without ever placing the API key in the transcript."""
        if self._oauth_running:
            self._set_status("OpenRouter sign-in is already waiting in your browser.", "muted")
            return
        self._oauth_running = True
        self._oauth_cancel.clear()
        self._set_status("Opening OpenRouter in your browser. Approve Hotfix, then return here.", "ok")

        def _worker():
            result = run_openrouter_oauth_flow(
                timeout=180.0,
                open_browser=True,
                engine=self._engine,
                cancel_event=self._oauth_cancel,
            )

            def _finish():
                self._oauth_running = False
                if result.get("configured"):
                    model_id = result.get("model") or ""
                    provider_id = result.get("provider") or "openrouter"
                    probe = certify_saved_model(provider_id, model_id)
                    if not probe.get("ok"):
                        self._set_status(probe.get("message") or "The model did not answer.", "err")
                        return
                    self.dismiss(result)
                    return
                self._set_status(result.get("message") or "OpenRouter sign-in was not completed.", "warn")

            try:
                self.app.call_from_thread(_finish)
            except Exception:
                self._oauth_running = False

        threading.Thread(target=_worker, daemon=True).start()

    def action_cancel(self):
        self._oauth_cancel.set()
        self.dismiss(None)


class InterfaceApp(App):
    """The Slate & Warm Paper app bound to one ``SessionEngine`` (see module docstring)."""

    TITLE = "Hotfix"
    ENABLE_COMMAND_PALETTE = False
    # Settings and logs get both a chord and a visible button, as asked: the chord is fast for
    # a person who knows it, the button works in a terminal that cannot send the chord at all.
    # ``super+`` bindings are declared because a terminal configured to forward Cmd (iTerm2
    # with "Report modifiers", kitty protocol) sends them; on stock Terminal.app Cmd+S never
    # reaches the process, which is why the buttons exist.
    BINDINGS = [
        Binding("escape", "stop_turn", "Stop", priority=True),
        Binding("ctrl+c", "stop_or_hint", "Copy / Stop", priority=True, show=False),
        Binding("shift+tab", "next_mode", "Next mode", priority=True, show=False),
        Binding("ctrl+t", "next_mode", "Next mode", priority=True, show=False),
        Binding("ctrl+p", "pick_model", "Switch model", priority=True, show=False),
        Binding("ctrl+r", "cycle_thinking", "Cycle thinking", priority=True, show=False),
        Binding("ctrl+y", "pick_theme", "Color theme", priority=True, show=False),
        Binding("ctrl+o", "pick_harness", "Hotfix version", priority=True, show=False),
        Binding("ctrl+k", "pick_keys", "API credentials", priority=True, show=False),
        # Settings is the hub, not a replacement for the fast paths above: Ctrl+P still opens
        # the model picker directly, because a person who knows that key should not have to
        # click through a tab first.
        Binding("ctrl+s", "open_settings('environment')", "Settings", priority=True, show=False),
        Binding("super+s", "open_settings('environment')", "Settings", priority=True, show=False),
        Binding("ctrl+l", "open_logs", "Event log", priority=True, show=False),
        Binding("super+l", "open_logs", "Event log", priority=True, show=False),
        Binding("ctrl+g", "quote_selection", "Quote selection", priority=True, show=False),
        Binding("ctrl+v", "paste_clipboard", "Paste", priority=True, show=False),
        Binding("ctrl+q", "quit_app", "Quit", priority=True, show=False),
    ]

    CSS = """
    Screen { background: $tfc-canvas; color: $tfc-agent-text; }
    Screen > .screen--selection { background: $tfc-selection; color: $tfc-selection-fg; }

    #topbar { dock: top; height: 2; padding: 0 3; background: $tfc-chrome; border-bottom: solid $tfc-hairline; }
    #toprow { height: 1; width: 100%; }
    #brand { width: auto; height: 1; }
    #meta { width: 1fr; height: 1; text-align: right; }
    /* The top-right action buttons: clearly defined, separated controls with icons. */
    #actions { width: auto; height: 1; }
    #actions Button { width: auto; min-width: 0; height: 1; margin: 0 0 0 1; padding: 0 1; border: none; background: $tfc-card; color: $tfc-agent-text; }
    #actions Button:hover { background: $tfc-accent; color: $tfc-ink; text-style: bold; }

    #stream {
        background: $tfc-canvas;
        padding: 0 3;
        align-horizontal: center;
        scrollbar-size-vertical: 1;
        scrollbar-background: $tfc-canvas;
        scrollbar-background-hover: $tfc-canvas;
        scrollbar-background-active: $tfc-canvas;
        scrollbar-color: $tfc-agent-rail;
        scrollbar-color-hover: $tfc-accent;
        scrollbar-color-active: $tfc-accent;
    }
    #stream > * { width: 100%; max-width: $tfc-column; }

    #welcome { height: auto; margin: 2 0; padding: 1 3; background: $tfc-card; border: round $tfc-card-edge; }
    .divider { height: 1; margin: 1 0 0 0; color: $tfc-hairline; }

    UserMessage { height: auto; margin: 1 0; padding: 0 2 1 2; background: $tfc-user-bg; border-left: solid $tfc-user-edge; color: $tfc-user-text; }

    AgentTurn { height: auto; margin: 0 0 1 0; padding: 0 0 0 2; border-left: solid transparent; }
    AgentTurn.streaming { border-left: solid $tfc-accent; }
    .msghead { height: 1; width: 100%; }
    .who { width: 1fr; height: 1; text-style: bold; }
    .youtag { color: $tfc-user-label; }
    .tfctag { color: $tfc-agent-label; }
    AgentTurn > .msghead { margin-bottom: 1; }
    .usertext { height: auto; color: $tfc-user-text; }
    /* The local send time. Small and faint on purpose: it is reference, not content. */
    .msgtime { height: 1; margin-top: 1; color: $tfc-faint; }
    .copylink { width: auto; height: 1; padding: 0 1; color: $tfc-faint; }
    .copylink:hover { color: $tfc-accent; text-style: bold underline; }
    #copychat { margin-left: 2; padding: 0; }
    .trace { height: auto; margin: 0 0 1 0; color: $tfc-muted; }
    .turnfooter { height: 1; color: $tfc-faint; }
    .tracelink { width: auto; height: 1; padding: 0 1; color: $tfc-accent; }
    .tracelink:hover { text-style: bold underline; }

    Markdown.reply { height: auto; margin: 0 0 1 0; padding: 0; background: transparent; color: $tfc-agent-text; }
    Markdown.reply MarkdownBlock { color: $tfc-agent-text; }
    Markdown.reply MarkdownH1, Markdown.reply MarkdownH2, Markdown.reply MarkdownH3,
    Markdown.reply MarkdownH4, Markdown.reply MarkdownH5, Markdown.reply MarkdownH6 {
        color: $tfc-heading; background: transparent; text-style: bold;
    }
    Markdown.reply MarkdownBlock > .code_inline { color: $tfc-code; background: $tfc-code-bg; }
    Markdown.reply MarkdownFence { background: $tfc-card; color: $tfc-agent-text; border: none; padding: 1 2; margin: 1 0; }
    Markdown.reply MarkdownBlockQuote { border-left: outer $tfc-card-edge; background: transparent; color: $tfc-muted; }
    Markdown.reply MarkdownHorizontalRule { color: $tfc-card-edge; }
    Markdown.reply MarkdownBullet { color: $tfc-accent; }

    .presence { height: 1; margin: 0 0 0 0; color: $tfc-accent; }
    .presence.blank { display: none; }
    .error-line { height: auto; margin: 0 0 1 0; color: $tfc-err; }
    /* A run of background rows always ends with one blank line, so the reply that follows
       reads as an answer instead of as another trace row. This is the gap the person asked
       for: trace, breathe, then prose. */
    .trace-group { height: auto; margin: 0 0 1 0; }
    .trace-header { height: auto; color: $tfc-muted; }
    .trace-header:focus { color: $tfc-accent; }
    .trace-body { height: auto; }
    .trace-body.collapsed { display: none; }
    /* Reasoning: quieter than a tool trace (it is context, not action), openable on demand. */
    .thought-group { margin: 0 0 1 0; }
    .thought-header { color: $tfc-faint; }
    .thought-header:focus { color: $tfc-accent; }
    .thought-body { padding: 0 0 0 2; color: $tfc-muted; }
    /* One fenced code block with its own copy control. The border ties it to the code
       rather than to the prose around it. */
    .code-card { height: auto; margin: 1 0 1 0; background: $tfc-card; border: round $tfc-card-edge; }
    .code-head { height: 1; width: 100%; padding: 0 1; background: $tfc-card; }
    .code-lang { width: 1fr; height: 1; color: $tfc-faint; }
    .code-body { height: auto; padding: 0 1 1 1; background: $tfc-card; }
    /* The footer under an agent turn: facts on the left, secondary copy on the right. */
    .turnfooter-row { height: 1; width: 100%; }
    .turnfooter { width: 1fr; height: 1; color: $tfc-faint; }
    .footcopy { width: auto; height: 1; }
    .said-chip { height: 1; width: auto; margin: 0 1 0 0; padding: 0 1; background: $tfc-card; color: $tfc-heading; }
    .card { height: auto; margin: 1 0; padding: 1 2; background: $tfc-card; border: round $tfc-card-edge; border-title-color: $tfc-heading; border-title-style: bold; }
    .card Markdown { height: auto; margin: 0; padding: 0; background: transparent; color: $tfc-agent-text; }
    .plan { border: round $tfc-plan; }
    .question { border: round $tfc-accent; }
    .diff { margin: 0 0 1 0; padding: 0 1; border: round $tfc-card-edge; border-title-color: $tfc-heading; border-title-style: bold; }
    .errorcard { border: round $tfc-err; color: $tfc-errtext; }
    .recovery-summary { height: auto; margin-bottom: 1; }
    .recovery-step { height: auto; }
    .recovery-tech { height: auto; margin-top: 1; }
    .recovery-actions { height: auto; margin-top: 1; }
    .recovery-btn { margin: 0 1 0 0; }
    .hint { height: 1; margin-top: 1; color: $tfc-faint; }
    .notice { height: auto; margin: 1 0; padding: 0 2; border-left: solid $tfc-hairline; color: $tfc-muted; }
    .hidden { display: none; }

    Button { height: 1; min-width: 16; margin: 1 0 0 0; padding: 0 2; border: none; background: $tfc-code-bg; color: $tfc-agent-text; text-style: none; }
    Button:hover { background: $tfc-hover; }
    Button.-primary { background: $tfc-accent; color: $tfc-ink; text-style: bold; }
    Button.-primary:hover { background: $tfc-agent-label; }
    Button:disabled { background: $tfc-chrome; color: $tfc-faint; text-style: none; }

    #selection-bar { display: none; width: 100%; max-width: $tfc-column; height: 1; margin-bottom: 1; padding: 0 1; background: $tfc-card; }
    #selection-bar.shown { display: block; }
    #selection-info { width: 1fr; height: 1; color: $tfc-muted; }
    #selection-bar Button { height: 1; min-width: 14; margin: 0 0 0 1; padding: 0 1; }

    #dock { dock: bottom; height: auto; padding: 1 3 1 3; border-top: solid $tfc-dockline; align-horizontal: center; background: $tfc-canvas; }
    #you-said { width: 100%; max-width: $tfc-column; height: auto; margin-bottom: 1; }
    #you-said.blank { display: none; }
    #composer-row { width: 100%; max-width: $tfc-column; height: auto; }
    #composer {
        width: 1fr; height: auto; min-height: 3; max-height: 10;
        padding: 0 1; background: $tfc-chrome; color: $tfc-agent-text; border: round $tfc-card-edge;
    }
    #send-btn { width: 10; min-width: 10; height: 3; margin: 0 0 0 1; }
    #composer:focus { border: round $tfc-accent; background: $tfc-chrome; }
    #composer > .text-area--cursor-line { background: $tfc-chrome; }
    #composer > .text-area--cursor { background: $tfc-accent; color: $tfc-ink; }
    #composer > .text-area--placeholder { color: $tfc-faint; }
    #composer > .text-area--selection { background: $tfc-selection; }
    /* The bottom strip: clickable mode and thinking chips, then live status. Both chips are
       buttons so the thing that names a setting is also the thing that changes it. */
    #status-bar { width: 100%; max-width: $tfc-column; height: 1; padding: 0 1; background: $tfc-canvas; }
    #mode-chip, #think-chip, #shortcuts-btn { width: auto; height: 1; min-width: 0; margin: 0 1 0 0; padding: 0 1; border: none; text-style: bold; }
    #think-chip, #shortcuts-btn { background: $tfc-code-bg; color: $tfc-faint; }
    #think-chip.on { color: $tfc-accent; }
    #mode-chip:hover, #think-chip:hover, #shortcuts-btn:hover { text-style: bold underline; color: $tfc-accent; }
    #status { width: 1fr; height: 1; padding: 0 0 0 1; background: $tfc-canvas; }
    #attribution { width: auto; height: 1; padding: 0 0 0 1; color: $tfc-faint; text-align: right; }
    #attribution:hover { color: $tfc-accent; }

    ModelPickerModal, SetupModal { align: center middle; background: rgba(11, 15, 25, 0.78); }
    #model-dialog { width: 84; max-width: 92%; height: auto; max-height: 80%; padding: 1 2; background: $tfc-chrome; border: round $tfc-accent; }
    #model-title { height: 1; margin-bottom: 1; }
    #model-filter { margin-bottom: 1; background: $tfc-canvas; color: $tfc-agent-text; border: round $tfc-card-edge; }
    #model-filter:focus { border: round $tfc-accent; }
    #model-list { height: auto; max-height: 16; background: $tfc-canvas; border: round $tfc-hairline; }
    #model-list > .option-list--option-highlighted { background: $tfc-highlight; color: $tfc-selection-fg; }
    #model-hint { height: 1; margin-top: 1; }

    #setup-dialog { width: 92; max-width: 94%; height: auto; max-height: 88%; padding: 1 2; background: $tfc-chrome; border: round $tfc-accent; }
    #setup-title { height: 1; margin-bottom: 1; color: $tfc-heading; text-style: bold; }
    #setup-pending-note, #setup-live-banner { height: auto; margin-bottom: 1; }
    #setup-tabs { height: 1; margin-bottom: 1; }
    #setup-tabs Button { height: 1; margin: 0 1 0 0; }
    .setup-lead { height: auto; margin-bottom: 1; }
    #setup-or-pane, #setup-local-pane { height: auto; }
    #setup-or-pane Input, #setup-local-pane Input { margin-bottom: 1; background: $tfc-canvas; color: $tfc-agent-text; border: round $tfc-card-edge; }
    #setup-or-pane Input:focus, #setup-local-pane Input:focus { border: round $tfc-accent; }
    #setup-or-models, #setup-local-list { height: auto; max-height: 7; margin-bottom: 1; background: $tfc-canvas; border: round $tfc-hairline; }
    #setup-or-models > .option-list--option-highlighted, #setup-local-list > .option-list--option-highlighted { background: $tfc-highlight; color: $tfc-selection-fg; }
    .setup-buttons { height: 1; margin-top: 0; }
    .setup-buttons Button { height: 1; min-width: 12; margin: 0 1 0 0; padding: 0 2; }
    #setup-status { height: auto; margin-top: 1; }

    ThemePickerModal { align: center middle; background: rgba(11, 15, 25, 0.55); }
    #theme-dialog, #harness-dialog, #keys-dialog { width: 72; max-width: 94%; height: auto; max-height: 80%; padding: 1 2; background: $tfc-chrome; border: round $tfc-accent; }
    #theme-title, #harness-title, #keys-title { height: 1; margin-bottom: 1; color: $tfc-heading; text-style: bold; }
    #theme-list, #harness-list, #keys-list { height: auto; max-height: 16; background: $tfc-canvas; border: round $tfc-hairline; }
    #theme-list > .option-list--option-highlighted, #harness-list > .option-list--option-highlighted, #keys-list > .option-list--option-highlighted { background: $tfc-highlight; color: $tfc-selection-fg; }
    #theme-hint, #harness-hint, #keys-hint { height: 1; margin-top: 1; color: $tfc-faint; }
    #keys-buttons { height: 1; margin-top: 1; }
    #keys-buttons Button { height: 1; min-width: 10; margin: 0 1 0 0; padding: 0 1; }
    #keys-dialog Input { margin-top: 1; }

    ModePickerModal, SettingsModal, LogsModal, ShortcutsModal { align: center middle; background: rgba(11, 15, 25, 0.72); }
    #mode-dialog { width: 84; max-width: 94%; height: auto; padding: 1 2; background: $tfc-chrome; border: round $tfc-accent; }
    #mode-title { height: 1; margin-bottom: 1; }
    #mode-list { height: auto; max-height: 8; background: $tfc-canvas; border: round $tfc-hairline; }
    #mode-list > .option-list--option-highlighted { background: $tfc-highlight; color: $tfc-selection-fg; }
    #mode-buttons, #model-buttons, #theme-buttons, #harness-buttons, #shortcuts-buttons { height: 1; margin-top: 1; }
    #mode-buttons Button, #model-buttons Button, #theme-buttons Button, #harness-buttons Button, #shortcuts-buttons Button { height: 1; min-width: 10; margin: 0 1 0 0; padding: 0 2; border: none; }
    #mode-hint { height: 1; margin-top: 1; }
    #shortcuts-dialog { width: 68; max-width: 92%; height: auto; max-height: 84%; padding: 1 2; background: $tfc-chrome; border: round $tfc-accent; }
    #shortcuts-title { height: 1; margin-bottom: 1; color: $tfc-heading; text-style: bold; }
    #shortcuts-body { height: auto; padding: 1 1; background: $tfc-canvas; border: round $tfc-hairline; }

    /* Settings and Logs are the two wide panels: they carry paths and JSON, so they take
       more room than a picker and cap their height so the panes stay scroll-free. */
    #settings-dialog { width: 100; max-width: 94%; height: auto; max-height: 88%; padding: 1 2; background: $tfc-chrome; border: round $tfc-accent; }
    #settings-title { height: 1; margin-bottom: 1; color: $tfc-heading; text-style: bold; }
    #settings-tabs { height: 1; margin-bottom: 1; }
    #settings-tabs Button { height: 1; min-width: 14; margin: 0 1 0 0; padding: 0 2; }
    .settings-pane { height: auto; }
    #settings-env-body, #settings-model-body { height: auto; padding: 0 1; }
    #settings-keys-list, #settings-prefs-list { height: auto; max-height: 14; background: $tfc-canvas; border: round $tfc-hairline; }
    #settings-keys-list > .option-list--option-highlighted, #settings-prefs-list > .option-list--option-highlighted { background: $tfc-highlight; color: $tfc-selection-fg; }
    .settings-buttons { height: 1; margin-top: 1; }
    .settings-buttons Button { height: 1; min-width: 10; margin: 0 1 0 0; padding: 0 2; }
    #settings-hint { height: 1; margin-top: 1; color: $tfc-faint; }

    #logs-dialog { width: 120; max-width: 96%; height: auto; max-height: 90%; padding: 1 2; background: $tfc-chrome; border: round $tfc-accent; }
    #logs-title { height: 1; margin-bottom: 1; color: $tfc-heading; text-style: bold; }
    #logs-filter { margin-bottom: 1; background: $tfc-canvas; color: $tfc-agent-text; border: round $tfc-card-edge; }
    #logs-filter:focus { border: round $tfc-accent; }
    #logs-list { height: auto; max-height: 14; background: $tfc-canvas; border: round $tfc-hairline; }
    #logs-list > .option-list--option-highlighted { background: $tfc-highlight; color: $tfc-selection-fg; }
    #logs-detail { height: auto; max-height: 12; margin-top: 1; padding: 0 1; background: $tfc-canvas; border: round $tfc-hairline; overflow: hidden; }
    #logs-buttons { height: 1; margin-top: 1; }
    #logs-buttons Button { height: 1; min-width: 10; margin: 0 1 0 0; padding: 0 2; }
    #logs-hint { height: 1; margin-top: 1; color: $tfc-faint; }
    """

    def __init__(self, engine, enforce_readiness=None):
        super().__init__()
        # Same permanent one-row wheel rule as Neo V7. Textual's default is two.
        from hotfix_coder.neo_v7.kit import WHEEL_LINES, apply_one_row_scroll

        self.scroll_sensitivity_y = WHEEL_LINES
        apply_one_row_scroll(self)
        self.engine = engine
        self._thread_id = None
        self._tick_timer = None
        self._question = None
        self._meta_dirty = True
        self._pending_options = []
        self._flash_text = ""
        self._flash_until = 0.0
        self._last_copied = ""
        self._version_tag = _resolve_version_tag()
        self._selection_text = ""
        self._stopping = False
        self._last_failed_prompt = ""
        self._you_said_text = ""
        # The mode chip remembers which mode it last painted, so the spinner timer does not
        # restyle it twelve times a second. ``_apply_theme`` clears this because a theme
        # switch changes the mode hue even though the mode itself has not changed.
        self._chip_mode = ""
        if enforce_readiness is None:
            self._enforce_readiness = uses_runtime_llm_builder(engine)
        else:
            self._enforce_readiness = bool(enforce_readiness)
        self._readiness = {"ready": True}
        self._live_locals = []
        if self._enforce_readiness:
            self._refresh_readiness(probe_local=True)
        # The palette must be in place before Textual first parses the CSS, which reads the
        # ``$tfc-*`` variables from ``get_css_variables`` below.
        try:
            self._theme_id = normalize_theme(engine.session.config.get("theme") or DEFAULT_THEME)
        except ValueError:
            self._theme_id = DEFAULT_THEME
        PALETTE.update(build_palette(self._theme_id))
        # Follow-the-tail scrolling: ``_follow`` is true while the person has not scrolled
        # away from the bottom; ``_last_max`` is the bottom we last scrolled to.
        self._follow = True
        self._last_max = 0
        # Per-turn drawing state, reset by ``_begin_turn``. ``buffer`` is the Strategist's
        # streamed text not yet drawn; ``tool_args`` remembers each call's name and
        # arguments by (agent id, tool call id) so the end event can draw edit diffs;
        # ``agent_costs`` holds each agent's latest cumulative cost; ``runs`` and
        # ``seen_runs`` track open specialist trees and de-duplicate dispatch events.
        self._turn = {
            "widget": None,
            "buffer": "",
            "dirty": False,
            "think_buffer": "",
            "think_dirty": False,
            "running": False,
            "started": time.monotonic(),
            "activity": "Thinking",
            "context": "",
            "agent_costs": {},
            "tool_args": {},
            "runs": {},
            "seen_runs": [],
            "streamed": False,
            "saw_tool": False,
            "live_tool": "",
            "live_role": "",
            "error_hold": "",
            "user_text": "",
            "user_stamp": "",
        }

    def get_css_variables(self):
        """Add the live palette to Textual's CSS variables as ``$tfc-<key>`` (``card_edge`` -> ``$tfc-card-edge``)."""
        variables = super().get_css_variables()
        for key, value in PALETTE.items():
            if " " not in value:
                variables["tfc-" + key.replace("_", "-")] = value
        # The reading column width lives in one variable so widening the app again is a
        # one-line change instead of five scattered CSS rules that can drift apart.
        variables["tfc-column"] = str(COLUMN_WIDTH)
        return variables

    # ------------------------------------------------------------------ layout

    async def on_event(self, event):
        """Drop a duplicate wheel notch before any scrollable widget sees it."""
        from hotfix_coder.neo_v7.kit import accept_wheel_event

        if not accept_wheel_event(self, event):
            return
        await super().on_event(event)

    def compose(self):
        # Single minimalist row: HotfixCoder.com on the left, model/cost in the middle,
        # and clearly separated Settings / View Logs / Copy Chat buttons on the right.
        with Vertical(id="topbar"):
            with Horizontal(id="toprow"):
                yield Static("", id="brand")
                yield Static("", id="meta")
                with Horizontal(id="actions"):
                    yield Button("\u2699 Settings", id="opensettings")
                    yield Button("\u2630 View Logs", id="openlogs")
                    yield Button("\u29c9 Copy Chat", id="copychat")
        yield VerticalScroll(id="stream")
        with Vertical(id="dock"):
            with Horizontal(id="selection-bar"):
                yield Static("", id="selection-info")
                yield Button("Copy", id="copy-sel-btn")
                yield Button("Quote & Reply", id="quote-btn", variant="primary")
                yield Button("Clear", id="clear-btn")
            yield Horizontal(id="you-said", classes="blank")
            with Horizontal(id="composer-row"):
                yield Composer(id="composer")
                yield Button("Send", id="send-btn", variant="primary")
            with Horizontal(id="status-bar"):
                yield Button("agent", id="mode-chip")
                yield Button("none", id="think-chip")
                yield Button("Shortcuts", id="shortcuts-btn")
                yield Static("", id="status")
                yield AttributionLink(id="attribution")

    async def on_mount(self):
        from textual.theme import Theme

        for theme_id in theme_ids():
            th = textual_theme(theme_id)
            self.register_theme(th)
            legacy_name = "tfc-" + str(theme_id)
            if legacy_name != th.name:
                self.register_theme(Theme(
                    name=legacy_name,
                    primary=th.primary,
                    secondary=th.secondary,
                    warning=th.warning,
                    error=th.error,
                    success=th.success,
                    accent=th.accent,
                    foreground=th.foreground,
                    background=th.background,
                    surface=th.surface,
                    panel=th.panel,
                    dark=th.dark,
                    variables=dict(th.variables or {}),
                ))
        self._apply_theme(self._theme_id)
        self._thread_id = threading.get_ident()
        self.engine.add_listener(self._on_engine_event)
        # Clear XON/XOFF and ask for modifier-rich key reports before the first key arrives,
        # so Ctrl+S reaches the app instead of freezing the terminal and Shift+Enter is
        # reported as a distinct key rather than a plain Enter.
        self._input_guard = TerminalInputGuard()
        self._input_guard.enable()
        await self._rebuild_history()
        self._tick_timer = self.set_interval(1 / 12, self._tick)
        self.query_one("#composer", Composer).focus()
        self._refresh_chrome()

    async def on_unmount(self):
        if self._tick_timer is not None:
            self._tick_timer.stop()
            self._tick_timer = None
        guard = getattr(self, "_input_guard", None)
        if guard is not None:
            guard.restore()
        self.engine.remove_listener(self._on_engine_event)
        if self.engine.is_running():
            self.engine.abort()
            self.engine.wait_idle(3)

    # ------------------------------------------------------------------ engine bridge

    def _on_engine_event(self, event):
        """Engine listener: runs on whichever thread raised the event (see module docstring).

        Text and reasoning deltas only append to plain buffers, because a widget may only be
        touched on the app thread; the timer drains both. Everything else is handed to the
        app thread whole, which is also what keeps the events in order.
        """
        if event.get("type") == "message_update":
            if int(event.get("hop") or 0) == 0:
                channel = str(event.get("channel") or "text")
                if channel == "thinking":
                    self._turn["think_buffer"] += str(event.get("delta") or "")
                    self._turn["think_dirty"] = True
                    if not self._turn["saw_tool"]:
                        self._turn["activity"] = "Thinking"
                    return
                self._turn["buffer"] += str(event.get("delta") or "")
                self._turn["dirty"] = True
                self._turn["activity"] = "Writing"
            return
        if threading.get_ident() == self._thread_id:
            self._handle_event(event)
            return
        try:
            self.call_from_thread(self._handle_event, event)
        except RuntimeError:
            # The app is shutting down; the turn is being aborted, so drop the drawing.
            pass

    def _handle_event(self, event):
        """Draw one engine event; a drawing bug becomes a notice, never a dead turn."""
        try:
            self._dispatch(event)
        except Exception as exc:  # noqa: BLE001 - the UI must not kill the agent's turn
            self._notice("interface error while drawing %s: %s" % (event.get("type"), exc))
        self.call_after_refresh(self._follow_tail)

    def _dispatch(self, event):
        etype = event.get("type")
        hop = int(event.get("hop") or 0)
        if etype == "hotfix_user_message":
            # The person's message event is the turn's opening stamp: it is what the log
            # records first for this turn, so the time under their message comes from it.
            self._turn["user_stamp"] = str(event.get("local_time") or "")
            from hotfix_coder.environment_notice import strip_environment_notice

            self._begin_turn(strip_environment_notice(str(event.get("text") or "")))
        elif etype == "tool_execution_start":
            self._on_tool_start(event, hop)
        elif etype == "tool_execution_end":
            self._on_tool_end(event, hop)
        elif etype in ("hotfix_delegation_node", "tfc_delegation_node"):
            self._on_delegation(event)
        elif etype in ("hotfix_mmu_telemetry", "tfc_mmu_telemetry"):
            self._turn["agent_costs"][str(event.get("agent_id") or "")] = float(event.get("cost_usd") or 0.0)
            if hop == 0:
                used = event.get("prompt_tokens") or event.get("prompt_tokens_est") or 0
                cap = event.get("cap_tokens") or 0
                self._turn["context"] = "ctx %s/%s" % (format_tokens(used), format_tokens(cap))
                self._meta_dirty = True
        elif etype == "hotfix_plan":
            self._on_plan(event)
        elif etype == "hotfix_decision":
            self._on_decision(event)
        elif etype == "extension_ui_request":
            self._on_question(event)
        elif etype == "hotfix_turn_result":
            self._end_turn(event)
        elif etype == "mode_changed":
            self._refresh_chrome()
        elif etype == "model_changed":
            if self._enforce_readiness:
                self._refresh_readiness(probe_local=True)
            self._refresh_chrome()
        elif etype == "thinking_level_changed":
            self._refresh_chrome()
        elif etype == "harness_switch":
            # The engine already saved the session; leave the app so __main__ can exec the target build.
            self.exit()
        elif etype == "theme_changed":
            self._apply_theme(event.get("theme"))
        elif etype == "workspace_changed":
            # The engine swapped the whole session; every directory-bound surface reads
            # ``engine.session.cwd`` live, so a chrome refresh plus a fresh welcome card is
            # all it takes for the top bar and the empty screen to agree with it.
            self._refresh_chrome()
            if not self.engine.visible_messages():
                self.call_later(self._rebuild_history)
        elif etype == "session_changed":
            self.call_later(self._rebuild_history)

    # ------------------------------------------------------------------ drawing: turns

    def _stream(self):
        return self.query_one("#stream", VerticalScroll)

    def _self_report(self):
        """Return the multi-line answer for ``/self``: badge, versions, source roots, git state.

        This is the same identity the Strategist reads from its Zone 2 block,
        so the person and the agent can never disagree about which build is
        running. The interface version is the coder package; the engine version
        comes from the loaded harness module.
        """
        from hotfix_harness import HARNESS_GENERATION, HARNESS_ID
        from hotfix_harness.tools.introspect import build_self_introspection_report

        engine_root, coder_root = source_roots()
        try:
            report = build_self_introspection_report(self.engine.session, section="summary")
            identity = report.get("identity") or {}
        except Exception as exc:
            identity = {"error": "%s: %s" % (type(exc).__name__, exc)}
        lines = [
            "Harness %s (%s)" % (HARNESS_GENERATION, HARNESS_ID),
            "hotfix-harness %s | hotfix-coder %s" % (identity.get("harness_version", "?"), __version__),
            "Engine %s" % engine_root,
            "Interface %s" % coder_root,
        ]
        git_state = identity.get("git_state") or ""
        if git_state:
            lines.append("Build %s%s" % (git_state, " (uncommitted changes)" if identity.get("git_dirty") else ""))
        if identity.get("error"):
            lines.append("Identity unavailable: %s" % identity["error"])
        return "\n".join(lines)

    def _notice(self, text):
        """Show a quiet system note (slash command output, queue and stop messages)."""
        self._stream().mount(Static(Text(str(text)), classes="notice"))
        self.call_after_refresh(self._follow_tail)

    def _composer_draft(self):
        """Return True when the composer holds text and the person has not sent it."""
        if not self.is_mounted or not self.query("#composer"):
            return False
        return bool(self.query_one("#composer", Composer).text.strip())

    def _show_you_said(self, text):
        """Rebuild the fact strip from the message that was just accepted.

        An empty parse clears the strip. A question or a running turn does
        not call this, so the chips stay up while the person answers.
        """
        self._you_said_text = str(text or "")
        if not self.is_mounted or not self.query("#you-said"):
            return
        strip = self.query_one("#you-said", Horizontal)
        strip.remove_children()
        chips = parse_you_said(self._you_said_text)
        if not chips:
            strip.add_class("blank")
            return
        strip.remove_class("blank")
        for label in chips:
            strip.mount(Static(label, classes="said-chip"))

    def _refresh_presence(self):
        """Copy the open turn's live line into the place the person is reading.

        The dock strip keeps the spinner. This line names the tool, the
        specialist, the wait, or the latest error.
        """
        widget = self._turn.get("widget")
        if widget is None:
            return
        if not self._turn.get("running"):
            widget.set_presence("")
            return
        held = str(self._turn.get("error_hold") or "").strip()
        if held:
            widget.set_presence(held)
            return
        elapsed = int(time.monotonic() - self._turn["started"])
        live_tool = str(self._turn.get("live_tool") or "").strip()
        if live_tool:
            widget.set_presence("Working %ds. %s." % (elapsed, live_tool))
            return
        live_role = str(self._turn.get("live_role") or "").strip()
        if live_role:
            widget.set_presence("Working %ds. %s." % (elapsed, live_role))
            return
        quiet = elapsed >= 15 and not self._turn.get("streamed") and not self._turn.get("saw_tool")
        if quiet:
            widget.set_presence("Working %ds. No tool yet." % elapsed)
            return
        if elapsed >= 1:
            widget.set_presence("Working %ds." % elapsed)
            return
        widget.set_presence("")

    def _mount_write_card(self, path, args):
        """Show a written file when the tool call carried a body."""
        widget = self._turn.get("widget")
        if widget is None or not isinstance(args, dict):
            return
        content = args.get("content")
        if content is None:
            content = args.get("contents")
        if not isinstance(content, str) or not content.strip():
            return
        title = path or str(args.get("path") or "file")
        prose = present_as_prose(title, self._you_said_text)
        preview = first_prose_lines(content, limit=12)
        card = ArtifactCard(title, preview, content, prose=prose)
        widget.add_block(card)

    def _mount_proof(self, command, output):
        """Replace this turn's proof card with the latest successful shell result."""
        widget = self._turn.get("widget")
        if widget is None:
            return
        for old in list(widget.query(".proof")):
            old.remove()
        preview = first_prose_lines(output, limit=20)
        body = command + "\n" + preview if command else preview
        card = ArtifactCard(command or "output", body, str(output or ""), prose=False)
        card.add_class("proof")
        widget.add_block(card)

    def _show_introspect_roots(self, result):
        """Mount the two source roots when ``introspect_self`` returned them."""
        widget = self._turn.get("widget")
        if widget is None:
            return
        try:
            data = json.loads(result)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        identity = data.get("identity") if isinstance(data.get("identity"), dict) else data
        engine = str(identity.get("self_source_root") or "").strip()
        coder = str(identity.get("coder_source_root") or "").strip()
        if not engine and not coder:
            return
        lines = []
        if engine:
            lines.append("Engine  %s" % engine)
        if coder:
            lines.append("Interface  %s" % coder)
        card = Static(Text("\n".join(lines)), classes="card roots")
        card.border_title = "This process"
        widget.add_block(card)

    def _begin_turn(self, text):
        """Open a new user message and agent turn; the engine announces every turn first."""
        self._settle_question()
        self._stopping = False
        stream = self._stream()
        # The welcome card is removed asynchronously, so it still counts as a child here.
        has_history = any(child.id != "welcome" for child in stream.children)
        self.query("#welcome").remove()
        if has_history:
            stream.mount(Rule(line_style="solid", classes="divider"))
        # ``user_stamp`` was set by the event that opened this turn. It is consumed here and
        # cleared so a later turn whose event lacks a stamp cannot inherit this one's time.
        stamp = str(self._turn.get("user_stamp") or "")
        self._turn["user_stamp"] = ""
        stream.mount(UserMessage(text, timestamp=stamp or None))
        turn_widget = AgentTurn()
        turn_widget.add_class("streaming")
        stream.mount(turn_widget)
        self._turn.update(
            widget=turn_widget,
            user_text=text,
            buffer="",
            dirty=False,
            think_buffer="",
            think_dirty=False,
            running=True,
            started=time.monotonic(),
            activity="Thinking",
            agent_costs={},
            tool_args={},
            runs={},
            seen_runs=[],
            streamed=False,
            saw_tool=False,
            live_tool="",
            live_role="",
            error_hold="",
        )
        self._pending_options = []
        self._show_you_said(text)

    def _flush_thinking(self):
        """Draw buffered reasoning into the turn's collapsed thought group.

        Drained separately from the reply so reasoning and prose can stream in
        interleaved order without one clobbering the other's buffer. The group is created on
        the first delta and closed whenever prose or a tool row begins, which is what keeps
        a turn's reasoning attributed to the stretch of work it belonged to.
        """
        widget = self._turn.get("widget")
        if widget is None:
            return
        pending = self._turn.get("think_buffer") or ""
        if not pending or not self._turn.get("think_dirty"):
            return
        widget.append_thinking(pending)
        self._turn["think_buffer"] = ""
        self._turn["think_dirty"] = False

    def _flush_text(self, close=False):
        """Draw buffered Strategist text into the current segment; ``close`` ends the segment."""
        widget = self._turn["widget"]
        if widget is None:
            return
        # A reply that follows reasoning must not appear inside the thought group, and the
        # reasoning must be complete before the reply starts, so the thought group closes
        # here rather than at the end of the turn.
        self._flush_thinking()
        text = self._turn["buffer"]
        if self._turn["dirty"] and text.strip():
            widget.set_text(text)
            self._turn["streamed"] = True
        self._turn["dirty"] = False
        if close:
            self._turn["buffer"] = ""
            widget.close_segment()

    def _tick(self):
        """Timer: draw streamed text and spinner, and refresh the top bar when it changed."""
        if not self.is_running or not self.is_mounted or len(self.screen_stack) > 1:
            return
        if not self.query("#stream"):
            return
        if self._turn["running"]:
            # ``_flush_text`` drains the reasoning buffer first, so reasoning is drawn even
            # on a stretch of turn that never produces reply prose.
            self._flush_text()
            self._refresh_presence()
        if self._meta_dirty:
            self._refresh_chrome()
        elif self._turn["running"] or (self._flash_text and time.monotonic() >= self._flash_until):
            if self._flash_text and time.monotonic() >= self._flash_until:
                self._flash_text = ""
            self._refresh_status()
        self._follow_tail()

    def _follow_tail(self):
        """Keep the newest content in view, unless the person has scrolled up to read.

        Textual's own ``anchor()`` pins even a short conversation to the bottom of the
        screen, which would push the welcome card and the first messages down, so the
        follow logic is explicit: being at the bottom turns following on, and sitting
        above the bottom we last scrolled to (the person scrolled up) turns it off.
        """
        stream = self._stream()
        if stream.scroll_y >= stream.max_scroll_y - 1:
            self._follow = True
        elif stream.scroll_y < self._last_max - 1:
            self._follow = False
        if self._follow:
            stream.scroll_end(animate=False)
            self._last_max = stream.max_scroll_y

    def _on_tool_start(self, event, hop):
        name, args = interface_tool(str(event.get("toolName") or "tool"), event.get("args"))
        role = event.get("role")
        self._turn["tool_args"][(event.get("agent_id"), event.get("toolCallId"))] = (name, args)
        if hop == 0:
            self._flush_text(close=True)
        if name in HIDDEN_TOOLS:
            return
        if hop == 0:
            self._turn["activity"] = "Running %s" % name
        else:
            self._turn["activity"] = "%s %s %s" % (role or "specialist", GLYPHS["dot"], name)
        self._turn["saw_tool"] = True
        self._turn["error_hold"] = ""
        self._turn["live_role"] = ""
        detail = short_args(args)
        self._turn["live_tool"] = name if not detail else "%s %s" % (name, detail)
        self._refresh_presence()
        # Edits and writes are drawn when they finish, so only successful changes show.
        if name in ("edit", "write"):
            return
        widget = self._turn["widget"]
        if widget is None:
            return
        title = _forge_trace_title(name, args)
        if name in SHELL_TOOLS:
            command = str((args or {}).get("command") or "") if isinstance(args, dict) else ""
            body = " ".join(command.split())[:200] or name
            widget.add_trace(trace_row(hop, role, "$", body, "shell"), title=title)
            return
        body = "%s %s" % (name, short_args(args))
        widget.add_trace(trace_row(hop, role, GLYPHS["dot"], body, "muted"), title=title)

    def _on_tool_end(self, event, hop):
        key = (event.get("agent_id"), event.get("toolCallId"))
        name, args = self._turn["tool_args"].pop(key, (str(event.get("toolName") or "tool"), None))
        if args is None:
            args = event.get("args")
        if name in HIDDEN_TOOLS:
            return
        role = event.get("role")
        widget = self._turn["widget"]
        if widget is None:
            return
        self._turn["activity"] = "Thinking" if hop == 0 else "%s working" % (role or "specialist")
        self._turn["live_tool"] = ""
        result = str(event.get("result") or "")
        path = short_args(args)
        if event.get("isError"):
            failed = first_line(result)
            body = "%s %s failed: %s" % (name, path, failed)
            widget.add_trace(trace_row(hop, role, GLYPHS["fail"], body, "err"), error=failed)
            widget.note_error(name, failed)
            self._turn["error_hold"] = "%s %s" % (name, failed)
            self._refresh_presence()
            if name in SHELL_TOOLS:
                for line in result.splitlines()[1:5]:
                    widget.add_trace(trace_row(hop, role, " ", line[:200], "faint"))
            return
        self._turn["error_hold"] = ""
        if name == "introspect_self":
            self._show_introspect_roots(result)
        if name == "edit":
            widget.add_trace(trace_row(hop, role, GLYPHS["edit"], "edited %s" % path, "warn"))
            self._add_diff(hop, path, args)
            return
        if name == "write":
            body = first_line(result) or "wrote %s" % path
            widget.add_trace(trace_row(hop, role, GLYPHS["write"], body, "ok"))
            self._mount_write_card(path, args)
            return
        if name in SHELL_TOOLS:
            command = ""
            if isinstance(args, dict):
                command = str(args.get("command") or "")
            self._mount_proof(command or name, result)
            return

    def _add_diff(self, hop, path, args):
        """Add a red and green diff card for an ``edit`` call, indented under its rail."""
        diff_lines = list(edit_diff_lines(args))
        if not diff_lines:
            return

        def build_rows():
            rows = []
            for kind, text in diff_lines:
                style = {
                    "add": PALETTE["diff_add"],
                    "remove": PALETTE["diff_remove"],
                }.get(kind, PALETTE["muted"])
                rows.append(Text(text, style=style, no_wrap=True, overflow="ellipsis"))
            return Group(*rows)

        card = Live(build_rows, classes="diff")
        card.border_title = "%s %s" % (GLYPHS["edit"], path)
        indent = 2 if hop <= 0 else tree_indent(hop) + 3
        card.styles.margin = (0, 0, 1, indent)
        self._turn["widget"].add_block(card)

    def _on_delegation(self, event):
        run_id = str(event.get("run_id") or "")
        phase = event.get("phase")
        marker = "%s:%s" % (run_id, phase)
        if marker in self._turn["seen_runs"]:
            return
        self._turn["seen_runs"].append(marker)
        role = event.get("role") or "specialist"
        hop = int(event.get("hop") or 1)
        widget = self._turn["widget"]
        if phase == "started":
            self._flush_text(close=True)
            self._turn["runs"][run_id] = {"started": time.monotonic()}
            contract = event.get("contract") or {}
            label = contract_label(contract.get("objective"), limit=100) or event.get("task_id") or run_id
            widget.add_trace(tree_open_row(hop, role, label), kind="delegation")
            self._turn["activity"] = "%s working" % role
            self._turn["live_tool"] = ""
            self._turn["error_hold"] = ""
            self._turn["live_role"] = str(role)
            self._turn["saw_tool"] = True
            self._refresh_presence()
            return
        if phase == "finished":
            opened = self._turn["runs"].pop(run_id, None) or {}
            seconds = int(time.monotonic() - opened.get("started", time.monotonic()))
            status = str((event.get("verdict") or {}).get("status") or "finished")
            failed = status in ("failed", "blocked", "error", "rejected")
            error = status if failed else ""
            widget.add_trace(tree_close_row(hop, role, status, failed, seconds), kind="delegation", error=error)
            self._turn["activity"] = "Thinking"
            self._turn["live_role"] = ""

    def _on_plan(self, event):
        self._flush_text(close=True)
        card = Vertical(Markdown(str(event.get("markdown") or "")), classes="card plan")
        card.border_title = "Plan %s %s" % (GLYPHS["dot"], event.get("path") or "")
        self._turn["widget"].add_block(card)

    def _on_decision(self, event):
        """Draw one thought row from a ``hotfix_decision`` beat."""
        widget = self._turn.get("widget")
        if widget is None:
            return
        choice = str(event.get("choice") or "decision")
        reason = str(event.get("reason") or "")
        body = choice if not reason else "%s: %s" % (choice, reason)
        body = " ".join(body.split())[:200]
        widget.add_trace(trace_row(0, "strategist", GLYPHS["dot"], body, "muted"), kind="thought")

    def _on_question(self, event):
        """Show a question card, or route a secret request to the masked key dialog.

        A ``secret_input`` suspension is not a question with options: it is a request for
        one credential. Routing it to ``KeyEditModal`` (a password field) is what keeps the
        value out of the composer, the transcript, and the draft history. Everything else
        stays a QuestionCard.
        """
        self._flush_text(close=True)
        if str(event.get("kind") or "") == "secret_input":
            self._on_secret_request(event)
            return
        options = list(event.get("options") or [])
        self._pending_options = options
        is_plan = event.get("kind") == "plan_approval"
        kind = str(event.get("kind") or "")
        decline = "Not now. Keep going with what I asked."
        if kind in ("version_activate_approval", "version_revert_approval") and options:
            decline = str(options[-1])
        preface = ""
        widget = self._turn["widget"]
        if widget is None:
            return
        first_turn = len(list(self.query(AgentTurn))) == 1 and not self._turn.get("streamed")
        if first_turn and not list(widget.query(".artifact")):
            preface = "You can try one sentence before you answer this."
        card = QuestionCard(
            event.get("title") or "Question",
            options,
            is_plan,
            decline_text=decline,
            preface=preface,
        )
        artifacts = list(widget.query(".artifact"))
        if artifacts:
            filename = str(artifacts[-1].border_title or "").strip()
            if filename:
                card.border_title = "Question, %s is above" % filename
        self._question = card
        widget.add_block(card)
        self._turn["streamed"] = True

    def _settle_question(self):
        if self._question is not None:
            self._question.settle()
            self._question = None

    def _end_turn(self, event):
        self._flush_text(close=True)
        widget = self._turn["widget"]
        self._turn["running"] = False
        self._stopping = False
        if widget is None:
            return
        widget.remove_class("streaming")
        widget.set_presence("")
        self._turn["error_hold"] = ""
        self._turn["live_tool"] = ""
        self._turn["live_role"] = ""
        failure = None
        if not event.get("aborted"):
            failure = classify_turn_failure(
                reply=event.get("reply") or "",
                error=event.get("error") or "",
                config=self.engine.session.config,
                cwd=self.engine.session.cwd,
            )
        if failure is not None:
            self._last_failed_prompt = str(self._turn.get("user_text") or "")
            widget.add_block(RecoveryCard(failure))
        elif event.get("error"):
            card = Static(Text(str(event["error"])), classes="card errorcard")
            card.border_title = "Error"
            widget.add_block(card)
        elif not self._turn["streamed"] and event.get("reply"):
            widget.set_text(str(event["reply"]))
        # The turn is over, so the reply will not change again: split it now so each fenced
        # code block gets its own copy control. Doing this once at the boundary, never on a
        # delta, is what keeps streaming cheap.
        widget.finalize_markdown()

        mark, color_key = GLYPHS["ok"], "ok"
        if failure is not None or event.get("error"):
            mark, color_key = GLYPHS["fail"], "err"
        elif event.get("aborted"):
            mark, color_key = GLYPHS["stopped"], "warn"
        # Requested order: date/time -> elapsed -> turn cost -> session cost -> Trace: <id>.
        stamp_time = str(event.get("local_time") or "") or local_time()
        parts = [stamp_time]
        if event.get("aborted"):
            parts.append("stopped")
        elif failure is not None:
            parts.append("connection needed")
        parts.append("%ds" % int(time.monotonic() - self._turn["started"]))
        turn_cost = float(event.get("turn_cost_usd") or 0.0)
        session_cost = float(self.engine.session.aggregate_metrics().get("total_cost_usd") or 0.0)
        parts.append("$%.4f turn" % turn_cost)
        parts.append("$%.4f session" % session_cost)
        changed = [
            path for path in (event.get("changed_files") or [])
            if not is_project_meta_path(path)
        ]
        if changed:
            parts.append("changed %s" % ", ".join(changed))
        event_id = str(event.get("event_id") or "")

        def build_footer():
            footer = Text(no_wrap=True, overflow="ellipsis")
            footer.append(mark + " ", style=PALETTE[color_key])
            footer.append(("  %s  " % GLYPHS["dot"]).join(parts), style=PALETTE["faint"])
            if event_id:
                footer.append("  %s " % GLYPHS["dot"], style=PALETTE["faint"])
            return footer

        widget.add_block(TurnFooter(build_footer, widget.raw_text(), event_id))
        self._meta_dirty = True
        self._refresh_status()

    async def _rebuild_history(self):
        """Redraw the stream from the engine's visible messages (start, ``/resume``, ``/new``).

        Timestamps and event ids come from the session's event log rather than from the
        transcript, because the transcript is derived from model memory and carries no
        clock. A turn whose log line is missing (a session recorded before the log existed)
        simply draws without a stamp instead of inventing one.
        """
        stream = self._stream()
        await stream.remove_children()
        self._question = None
        self._follow = True
        messages = self.engine.visible_messages()
        if not messages:
            stream.mount(self._welcome())
            return
        stamps = self._history_stamps()
        turn_index = 0
        for message in messages:
            if message["role"] == "user":
                from hotfix_coder.environment_notice import strip_environment_notice

                visible = strip_environment_notice(str(message["content"] or ""))
                self._last_failed_prompt = visible
                if len(stream.children) > 0:
                    stream.mount(Rule(line_style="solid", classes="divider"))
                turn_index += 1
                stamp = stamps.get(turn_index, {})
                stream.mount(UserMessage(visible, timestamp=stamp.get("user_time") or ""))
            else:
                turn_widget = AgentTurn()
                stream.mount(turn_widget)
                raw_content = str(message.get("content") or "")
                hist_failure = (
                    classify_turn_failure(
                        reply=raw_content,
                        config=self.engine.session.config,
                        cwd=self.engine.session.cwd,
                    )
                    if raw_content.lstrip().startswith("(No reply:")
                    else None
                )
                if hist_failure is not None:
                    turn_widget.add_block(RecoveryCard(hist_failure))
                else:
                    turn_widget.set_text(raw_content)
                    turn_widget.finalize_markdown()
                stamp = stamps.get(turn_index, {})
                if stamp.get("reply_time") or stamp.get("event_id"):
                    turn_widget.add_block(
                        TurnFooter(
                            self._history_footer(stamp, raw_content),
                            raw_content,
                            stamp.get("event_id") or "",
                        )
                    )
        self.call_after_refresh(self._follow_tail)

    def _history_stamps(self):
        """Return ``{turn_index: {"user_time", "reply_time", "event_id", ...}}`` from the log.

        A resumed session has no live turn state, but its log does have one
        ``hotfix_user_message`` and one ``hotfix_turn_result`` per turn in order. Pairing
        them by ``turn_index`` is what lets a redrawn reply keep the exact stamp a person
        may already have copied.
        """
        found = {}
        try:
            events = self.engine.log_events()
        except Exception:
            return found
        for event in events:
            index = int(event.get("turn_index") or 0)
            if index <= 0:
                continue
            slot = found.setdefault(index, {})
            etype = str(event.get("type") or "")
            if etype == "hotfix_user_message":
                slot["user_time"] = str(event.get("local_time") or "")
            elif etype == "hotfix_turn_result":
                slot["reply_time"] = str(event.get("local_time") or "")
                slot["event_id"] = str(event.get("event_id") or "")
                slot["elapsed"] = int(event.get("elapsed_s") or 0)
                slot["turn_cost"] = float(event.get("turn_cost_usd") or 0.0)
                slot["changed"] = [
                    path for path in (event.get("changed_files") or [])
                    if not is_project_meta_path(path)
                ]
        return found

    def _history_footer(self, stamp, reply_text):
        """Return a builder for a redrawn reply's footer, using only what the log recorded.

        Deliberately narrower than a live footer: the session cost at the time of an old
        turn is not recoverable, so the line shows what the log actually knows (turn cost,
        changed files, time) rather than a number that would be today's total dressed up as
        that turn's.
        """
        parts = []
        if stamp.get("reply_time"):
            parts.append(str(stamp["reply_time"]))
        elapsed = int(stamp.get("elapsed") or 0)
        if elapsed:
            parts.append("%ds" % elapsed)
        if stamp.get("turn_cost"):
            parts.append("$%.4f turn" % float(stamp["turn_cost"]))
        for path in stamp.get("changed") or []:
            parts.append("changed %s" % path)
        event_id = str(stamp.get("event_id") or "")

        def build():
            footer = Text(no_wrap=True, overflow="ellipsis")
            footer.append(GLYPHS["ok"] + " ", style=PALETTE["ok"])
            footer.append(("  %s  " % GLYPHS["dot"]).join(parts), style=PALETTE["faint"])
            if event_id:
                footer.append("  %s " % GLYPHS["dot"], style=PALETTE["faint"])
            return footer

        return build

    def _refresh_readiness(self, probe_local=True):
        """Recompute active model readiness and live local server discovery."""
        if not self._enforce_readiness:
            self._readiness = {"ready": True}
            self._live_locals = []
            return self._readiness
        self._readiness = check_model_readiness(self.engine, probe_local=probe_local)
        if not self._readiness.get("ready", True):
            self._live_locals = [
                row for row in list_local_provider_options(
                    config=self.engine.session.config,
                    probe=probe_local,
                    cwd=self.engine.session.cwd,
                )
                if row.get("ready")
            ]
        else:
            self._live_locals = []
        if self.is_running and len(self.screen_stack) >= 1:
            for welcome in self.query("#welcome"):
                if isinstance(welcome, Live):
                    welcome.restyle()
        return self._readiness

    def _welcome(self):
        """Return the empty-session card (rebuilt on theme switches by ``Live``)."""
        return Live(self._welcome_renderable, id="welcome")

    def _web_readiness_line(self):
        """Return one sentence stating whether web search and fetch are ready.

        A person should not have to discover that search is unconfigured by asking a
        question and getting nothing back. The line is built from the live credential
        store, so it updates the moment a key is saved.
        """
        from hotfix_harness.sovereignty.credentials import web_stack_readiness

        try:
            return web_stack_readiness(
                cwd=self.engine.session.cwd,
                trusted=is_repo_trusted(self.engine.session.cwd),
                home_dir=self.engine.session.home_dir,
            )["line"]
        except Exception:
            return "Web: search and fetch are not configured."

    def _workspace_label(self):
        """Return the workspace for the welcome card: a path, or a hint when state cannot live there.

        Printing the raw home path back at a person who launched from home is what made the
        first V7a session read as if the home folder were a project. The hint names the two
        ways forward instead: say which folder, or switch with ``/cd``.

        A directory that cannot hold state (the filesystem root, a read-only mount) gets a
        different hint, because the session does work there but its traces and plans live
        under the Hotfix home. Saying so is the direct alternative to a silent surprise when
        someone goes looking for a ``.hotfix`` folder that was never created.
        """
        from hotfix_harness.config import is_unscoped_home_cwd, is_writable_workspace

        cwd = self.engine.session.cwd
        if is_unscoped_home_cwd(cwd):
            return "~ (home) - name a project folder or use /cd <path>"
        if not is_writable_workspace(cwd):
            return "%s (read-only, session state under ~/.hotfix/workspaces)" % cwd
        return cwd

    def _bar_workspace_name(self):
        """Return the short workspace name for the top bar, never an empty string.

        The bar shows only the last path component, which is right for a repository and
        useless for two cases: the filesystem root, where
        ``"/".rstrip("/").rsplit("/", 1)[-1]`` is empty and the bar drew a trailing dot
        with nothing after it, and the home directory, where the last component is the
        account name rather than anything the person chose. Those two name themselves and
        say home respectively; everything else keeps its folder name.
        """
        from hotfix_harness.config import is_unscoped_home_cwd

        cwd = str(self.engine.session.cwd)
        if is_unscoped_home_cwd(cwd):
            return "home"
        name = cwd.rstrip("/").rsplit("/", 1)[-1]
        return name or "/"

    def _welcome_renderable(self):
        """Return the welcome card's content: what this is, Step-0 readiness if needed, modes, and keys."""
        config = self.engine.session.config
        model = "%s/%s" % (config.get("default_provider") or "?", config.get("default_model") or "?")
        state = self.engine.state()
        title = Text()
        title.append(GLYPHS["brand"] + " Hotfix", style="bold " + PALETTE["accent"])
        title.append("  %s" % self._version_tag, style=PALETTE["muted"])
        lead = Text(
            "Describe what to build, fix, or understand. Every reply comes from the Strategist, "
            "which reads the code itself and hands changes to verified specialists. "
            "Try one sentence of your own.",
            style=PALETTE["agent_text"],
        )
        where = Text("%s  %s  %s  %s  session %s" % (
            self._workspace_label(), GLYPHS["dot"], model, GLYPHS["dot"], state["sessionId"]),
            style=PALETTE["muted"])
        engine_root, coder_root = source_roots()
        rows = [title, Text(""), lead, Text(""), where, Text("")]
        rows.append(Text("Engine  %s" % engine_root, style=PALETTE["muted"]))
        rows.append(Text("Interface  %s" % coder_root, style=PALETTE["muted"]))
        # One line about the web stack, because search is the integration a person is
        # most likely to want and the one that used to fail silently. It states whether
        # search is ready instead of letting a query come back empty.
        rows.append(Text(self._web_readiness_line(), style=PALETTE["muted"]))
        rows.append(Text(""))
        if self._enforce_readiness and not self._readiness.get("ready", True):
            banner = Text()
            banner.append(GLYPHS["brand"] + " Step 0 - Connect an AI Model: ", style="bold " + PALETTE["warn"])
            banner.append(str(self._readiness.get("headline") or ""), style=PALETTE["agent_text"])
            rows.append(banner)
            if self._live_locals:
                top_live = self._live_locals[0]
                served = (", model: %s" % top_live["detected_models"][0]) if top_live.get("detected_models") else ""
                rows.append(
                    Text(
                        "  %s Live local server detected: %s (%s%s)"
                        % (GLYPHS["ok"], top_live["name"], top_live["base_url"], served),
                        style=PALETTE["ok"],
                    )
                )
            rows.append(
                Text(
                    "  Type /setup (or press Ctrl+K) to connect OpenRouter or a local model server, "
                    "or send any message below to open guided setup.",
                    style=PALETTE["muted"],
                )
            )
            rows.append(Text(""))
        rows.append(Text(KEY_HINTS, style=PALETTE["faint"]))
        return Group(*rows)

    # ------------------------------------------------------------------ chrome

    def _harness_badge(self):
        """Return the harness generation badge and its package version, e.g. ``NEO-03A (0.16.0)``.

        Read from the loaded harness module so the bar cannot disagree with the build that is
        actually running. A forged build switched in via ``/harness`` already changes
        ``_version_tag``; the package version stays whatever the loaded module reports.
        """
        try:
            from hotfix_harness import __version__ as harness_version

            harness_version = str(harness_version)
        except Exception:
            harness_version = ""
        tag = str(self._version_tag or "").strip()
        if harness_version and tag:
            return "%s (%s)" % (tag, harness_version)
        return tag or harness_version or "?"

    def _brand_text(self, width=None):
        """Return the top-left identity: ``🔥 HotfixCoder.com`` and the workspace."""
        workspace = self._bar_workspace_name()
        room = int(width or 0)
        brand = Text(no_wrap=True, overflow="ellipsis")
        brand.append("\U0001f525 HotfixCoder.com", style="bold " + PALETTE["accent"])
        if workspace and (not room or len(brand.plain) + len(workspace) + 4 <= room):
            brand.append("  %s  %s" % (GLYPHS["dot"], workspace), style=PALETTE["muted"])
        return brand

    def _versions_text(self, width=None):
        """Return the always-visible version line: both packages and the runtime.

        This is the answer to "which IDE and which harness am I running", and it is the same
        set of facts the Settings Environment tab lists and the export bundle records, so the
        three can never disagree. It degrades in two steps, in this order:

        1. full labels (``hotfix coder 0.16.0   .   harness NEO-03A (0.16.0)`` and so on);
        2. compact labels (``0.16.0   .   NEO-03A (0.16.0)``), which is what keeps both version
           numbers on a phone-width terminal where the full labels alone would fill the row.

        The runtime facts (ThoughtFlow, Python) drop away before either version does, and a
        piece that does not fit is omitted whole so no version is ever clipped mid-number.
        """
        room = int(width or 0)
        coder = str(__version__ or "?")
        harness = str(self._harness_badge() or "?")
        # The bare harness number, used only when even the compact form cannot hold the badge.
        harness_number = harness.rsplit("(", 1)[-1].rstrip(")") if "(" in harness else harness
        runtime = [
            ("thoughtflow", self._package_version("thoughtflow")),
            ("python", self._python_version().replace("cpython ", "")),
        ]
        layouts = [
            [("hotfix coder", coder), ("harness", harness)] + runtime,
            [("", coder), ("", harness)] + runtime,
            [("", coder), ("", harness_number)],
        ]
        chosen = layouts[-1]
        for entries in layouts:
            picked = _fit_pieces(entries, room)
            chosen = picked
            # Accept a layout once it kept both version numbers (the first two entries).
            if len(picked) >= 2 or not room:
                break
        line = Text(no_wrap=True, overflow="ellipsis")
        first = True
        for label, value in chosen:
            if not first:
                line.append("   %s   " % GLYPHS["dot"], style=PALETTE["faint"])
            first = False
            if label:
                line.append(label + " ", style=PALETTE["faint"])
            line.append(str(value), style=PALETTE["muted"])
        return line

    def _refresh_chrome(self):
        """Redraw the top bar and the status strip from the engine's current state."""
        if not self.is_mounted or len(self.screen_stack) > 1:
            self._meta_dirty = True
            return
        self._meta_dirty = False
        config = self.engine.session.config
        # The action links on the right are a fixed, known set, so their width comes from
        # the labels rather than from measuring widgets, which keeps the meta bar from
        # fighting them for the last few columns.
        actions_width = sum(len(label) + 3 for label in ACTION_LABELS)
        brand = self._brand_text(width=max(20, self.size.width - 30 - actions_width))
        self.query_one("#brand", Static).update(brand)

        # The right side keeps what matters most when the window is narrow: cost first, then
        # context use, then the model (shortened to its bare id before being dropped). The
        # mode and thinking chips live in the bottom strip, where the person can also click
        # them, so neither is duplicated here.
        cost = float(self.engine.session.aggregate_metrics().get("total_cost_usd") or 0.0)
        provider = config.get("default_provider") or "?"
        model_id = config.get("default_model") or "?"
        needs_setup = self._enforce_readiness and not self._readiness.get("ready", True)
        by_priority = [
            ("cost", ["$%.4f" % cost]),
            ("setup", ["setup needed"] if needs_setup else []),
            ("ctx", [self._turn["context"]] if self._turn["context"] else []),
            ("model", ["%s/%s" % (provider, model_id), model_id]),
        ]
        room = self.size.width - 6 - len(brand.plain) - actions_width - 2
        separator = 5
        chosen = {}
        used = 0
        for name, options in by_priority:
            for text in options:
                cost_of = len(text) + (separator if chosen else 0)
                if used + cost_of <= room:
                    chosen[name] = text
                    used += cost_of
                    break
        # Shown left to right as model, setup notice, context, cost.
        meta = Text(no_wrap=True)
        first = True
        for name in ("model", "setup", "ctx", "cost"):
            if name not in chosen:
                continue
            if not first:
                meta.append("  %s  " % GLYPHS["dot"], style=PALETTE["faint"])
            first = False
            if name == "model":
                style = PALETTE["agent_text"]
            elif name == "setup":
                style = "bold " + PALETTE["warn"]
            else:
                style = PALETTE["muted"]
            meta.append(chosen[name], style=style)
        self.query_one("#meta", Static).update(meta)
        self._refresh_status()

    def on_resize(self, event):
        self._meta_dirty = True

    def _flash(self, text, seconds=2.0):
        """Show a short status confirmation in the bottom strip for ``seconds``."""
        self._flash_text = str(text)
        self._flash_until = time.monotonic() + float(seconds)
        self._refresh_status()

    def _set_chips(self, mode, thinking):
        """Update the two clickable chips in the bottom strip.

        The chip *is* the setting's name and its control, so it reads like a badge but behaves
        like a button: clicking the mode opens the mode picker, clicking the thinking level
        cycles it. Keeping the labels short (just the value) is what lets them sit beside the
        status text without crowding it. The mode chip keeps the per-mode hue the old solid
        badge used, so the color still tells a person at a glance which mode they are in.
        """
        mode_button = self.query("#mode-chip")
        if mode_button:
            widget = mode_button.first()
            name = str(mode or "agent")
            # This runs on the spinner timer while a turn is streaming, so the label and the
            # hue are only touched when the mode actually changed. ``_apply_theme`` clears the
            # cache, because a theme switch changes every palette hex and the chip has to
            # repaint with the new one even though the mode did not change.
            if self._chip_mode != name:
                widget.label = name
                widget.styles.background = PALETTE.get("mode_" + name, PALETTE["mode_auto"])
                widget.styles.color = PALETTE["ink"]
                self._chip_mode = name
        think_button = self.query("#think-chip")
        if think_button:
            widget = think_button.first()
            level = str(thinking or "none")
            label = "think: %s" % level
            if str(widget.label) != label:
                widget.label = label
            if level == "none":
                widget.remove_class("on")
            else:
                widget.add_class("on")

    def _refresh_status(self):
        """Redraw the strip under the composer: a live status while running, hints when idle."""
        if not self.is_mounted or len(self.screen_stack) > 1:
            return
        config = self.engine.session.config
        mode = self.engine.session.mode
        self._set_chips(mode, config.get("default_thinking_level") or "none")
        line = Text(no_wrap=True, overflow="ellipsis")
        if self._turn["running"]:
            frame = SPINNER_FRAMES[int(time.monotonic() * 10) % len(SPINNER_FRAMES)]
            elapsed = int(time.monotonic() - self._turn["started"])
            line.append(frame + " ", style=PALETTE["accent"])
            line.append("Stopping..." if self._stopping else self._turn["activity"], style=PALETTE["accent"])
            parts = ["%ds" % elapsed]
            live_cost = sum(self._turn["agent_costs"].values())
            if live_cost > 0:
                parts.append("$%.4f" % live_cost)
            line.append("  %s  " % GLYPHS["dot"], style=PALETTE["faint"])
            line.append(("  %s  " % GLYPHS["dot"]).join(parts), style=PALETTE["muted"])
            if not self._stopping:
                line.append("   esc stops", style=PALETTE["faint"])
        elif self._flash_text and time.monotonic() < self._flash_until:
            line.append(" " + GLYPHS["ok"] + " " + self._flash_text, style=PALETTE["ok"])
        elif self.engine.plan_pending():
            line.append(" plan ready: press 1 or type /build to build it, or reply to keep planning",
                        style=PALETTE["warn"])
        elif self._composer_draft():
            line.append(" Draft. Enter sends.", style=PALETTE["accent"])
        self.query_one("#status", Static).update(line)

    # ------------------------------------------------------------------ clipboard & mouse

    def copy_to_clipboard(self, text):
        """Copy ``text`` to the macOS clipboard via ``pbcopy`` as well as OSC 52.

        Textual's built-in ``copy_to_clipboard`` only emits OSC 52, which macOS Terminal
        ignores. Piping to ``pbcopy`` on Darwin makes clipboard copy work reliably in
        every terminal emulator.
        """
        if sys.platform == "darwin" and text:
            try:
                subprocess.run(
                    ["pbcopy"],
                    input=str(text).encode("utf-8"),
                    check=False,
                    timeout=1.5,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except (OSError, subprocess.SubprocessError):
                pass
        super().copy_to_clipboard(text)

    def _current_selection(self):
        """Return any highlighted text on the screen or inside the focused composer."""
        selected = self.screen.get_selected_text()
        if selected:
            return selected
        focused = self.focused
        if isinstance(focused, Composer) and not focused.selection.is_empty:
            return focused.selected_text
        return ""

    def copy_text(self, text, what="text"):
        """Copy ``text`` to the clipboard and confirm in the status strip (used by every copy link)."""
        text = str(text or "")
        if not text.strip():
            self._flash("Nothing to copy")
            return
        self.copy_to_clipboard(text)
        self._flash("Copied %s (%d chars)" % (what, len(text)))

    def _copy_selection_if_new(self):
        """Auto-copy a freshly highlighted passage and offer to quote it in the composer.

        Called after every mouse release. An empty selection is ignored on purpose: pressing
        the Quote or Clear buttons clears the selection first, and hiding the bar then would
        swallow the click.
        """
        selected = self.screen.get_selected_text()
        if not selected:
            return
        if selected == self._last_copied:
            return
        self._last_copied = selected
        self._selection_text = selected
        self.copy_to_clipboard(selected)
        info = "%d chars copied %s  select more, or" % (len(selected), GLYPHS["ok"])
        self.query_one("#selection-info", Static).update(Text(info))
        self.query_one("#selection-bar").add_class("shown")
        self._flash("Copied %d chars" % len(selected))

    def _hide_selection_bar(self):
        self._selection_text = ""
        self._last_copied = ""
        self.query_one("#selection-bar").remove_class("shown")

    def on_mouse_up(self, event):
        # Auto-copy any mouse-dragged text selection on release so Cmd+V works immediately.
        self.call_after_refresh(self._copy_selection_if_new)

    def _read_clipboard(self):
        """Return the system clipboard text (``pbpaste`` on macOS, else Textual's last copy)."""
        if sys.platform == "darwin":
            try:
                done = subprocess.run(["pbpaste"], capture_output=True, timeout=1.5, check=False)
                return done.stdout.decode("utf-8", "replace")
            except (OSError, subprocess.SubprocessError):
                pass
        return self.clipboard or ""

    def _paste_into_composer(self, text):
        """Insert ``text`` at the composer's cursor (replacing a selection) and focus it."""
        composer = self.query_one("#composer", Composer)
        composer.focus()
        if not text:
            return
        start, end = sorted([tuple(composer.selection.start), tuple(composer.selection.end)])
        result = composer.replace(text, start, end)
        composer.move_cursor(result.end_location)

    def on_paste(self, event):
        # A paste with focus anywhere but the composer (or a modal's own input) goes to the composer.
        if len(self.screen_stack) > 1 or isinstance(self.focused, Composer):
            return
        event.stop()
        self._paste_into_composer(event.text)

    def on_click(self, event):
        if event.widget is not None and event.widget.id == "meta":
            if self._enforce_readiness and not self._readiness.get("ready", True):
                self.action_open_setup()
            else:
                self.action_pick_model()

    # ------------------------------------------------------------------ input

    def on_composer_submitted(self, message):
        text = message.text
        if not text:
            return
        composer = self.query_one("#composer", Composer)
        composer.remember(text)
        composer.load_text("")

        # Bare ``/model``, ``/theme``, ``/setup``, and ``/keys`` open interactive modals.
        lowered = text.strip().lower()
        if lowered in ("/setup", "/connect", "/onboard"):
            self.action_open_setup()
            return
        if lowered == "/model":
            self.action_pick_model()
            return
        if lowered == "/theme":
            self.action_pick_theme()
            return
        if lowered in ("/keys", "/secrets"):
            self.action_pick_keys()
            return
        if lowered == "/harness":
            self.action_pick_harness()
            return
        if lowered == "/copy":
            self.action_copy_chat()
            return
        if lowered == "/self":
            self._notice(self._self_report())
            return

        slash = self.engine.handle_slash(text)
        if slash is not None:
            if slash.get("quit"):
                self.action_quit_app()
                return
            if slash.get("output"):
                self._notice(slash["output"])
            return
        self._send(text)

    def on_text_area_changed(self, event):
        """Refresh the draft line while the person is typing and no turn is running."""
        area = getattr(event, "text_area", None)
        if area is None or area.id != "composer":
            return
        if not self._turn["running"]:
            self._refresh_status()

    def on_button_pressed(self, event):
        if event.button.id == "opensettings":
            event.stop()
            self.action_open_settings("environment")
            return
        if event.button.id == "openlogs":
            event.stop()
            self.action_open_logs()
            return
        if event.button.id == "copychat":
            event.stop()
            self.action_copy_chat()
            return
        if event.button.id == "shortcuts-btn":
            event.stop()
            self.action_open_shortcuts()
            return
        if event.button.id == "copy-sel-btn":
            # Explicit copy for the current highlight. Auto-copy on mouse release already
            # happens, but an explicit control is what makes it trustworthy when the
            # selection was made with the keyboard or the auto-copy was skipped.
            self.action_copy_selection()
            return
        if event.button.id == "quote-btn":
            self.action_quote_selection()
            return
        if event.button.id == "clear-btn":
            self.screen.clear_selection()
            self._hide_selection_bar()
            self.query_one("#composer", Composer).focus()
            return
        if event.button.id == "mode-chip":
            self.action_pick_mode()
            return
        if event.button.id == "think-chip":
            self.action_cycle_thinking()
            return
        if event.button.id == "send-btn":
            event.stop()
            composer = self.query_one("#composer", Composer)
            composer.post_message(Composer.Submitted(composer.text.strip()))
            return
        if str(event.button.name or "") == "decline":
            event.stop()
            card = event.button
            while card is not None and not isinstance(card, QuestionCard):
                card = card.parent
            text = card.decline_text if card is not None else "Not now. Keep going with what I asked."
            self._send(text)
            return
        btn_name = str(event.button.name or "")
        if btn_name.startswith("recovery:"):
            event.stop()
            parts = btn_name.split(":", 2)
            action_id = parts[1] if len(parts) > 1 else "setup"
            slot_name = parts[2] if len(parts) > 2 else ""
            self._handle_recovery_action(action_id, slot_name)
            return
        index = int(btn_name or 0)
        options = self._pending_options
        if 0 <= index < len(options):
            self._send(options[index])

    def _handle_recovery_action(self, action_id, slot_name=""):
        """Dispatch an action button clicked inside a ``RecoveryCard``."""
        retry_msg = self._last_failed_prompt
        if action_id == "retry":
            if retry_msg:
                self._send(retry_msg)
            else:
                self._flash("Type a message below to retry")
            return
        if action_id == "local":
            self.action_open_setup(initial_tab="local", pending_message=retry_msg)
            return
        if action_id == "model":
            self.action_pick_model(pending_message=retry_msg)
            return
        if slot_name and slot_name not in ("OPENROUTER_API_KEY", "MLX_API_KEY", "API_KEY"):
            self._prompt_single_secret(slot_name, pending_message=retry_msg)
            return
        self.action_open_setup(initial_tab="openrouter", pending_message=retry_msg)

    def _on_secret_request(self, event):
        """Open the masked key dialog for a ``secret_input`` suspension and resume the turn.

        The value goes into the ``0600`` secret store and is submitted straight to the
        engine, where the harness's suspension interceptor turns it into a scrubbed note
        before anything reaches memory or the transcript. Nothing is echoed in the
        composer, the fact strip, or the draft history, which is the whole point of the
        masked field.
        """
        if len(self.screen_stack) > 1:
            return
        secret_name = str(event.get("secret_name") or "OPENROUTER_API_KEY").strip()
        rows = describe_credentials(
            cwd=self.engine.session.cwd,
            trusted=is_repo_trusted(self.engine.session.cwd),
        )
        in_file = any(row["name"] == secret_name and row.get("in_file") for row in rows)

        def _after(result):
            if not result or result.get("action") != "save":
                # A cancelled prompt still has to clear the suspension, or the session
                # would stay parked forever. The harness treats this text as a cancel.
                self._submit_ready("cancel")
                return
            value = str(result.get("value") or "").strip()
            if not value:
                self._submit_ready("cancel")
                return
            try:
                save_credential(secret_name, value)
            except ValueError as exc:
                self._notice(str(exc))
                return
            self._refresh_readiness(probe_local=True)
            self._refresh_chrome()
            self._flash("Saved %s" % secret_name)
            self._submit_ready(value)

        self.push_screen(KeyEditModal(name=secret_name, label=secret_name, in_file=in_file), _after)

    def _prompt_single_secret(self, slot_name, pending_message=""):
        """Open ``KeyEditModal`` directly for one required secret slot and optionally retry."""
        if len(self.screen_stack) > 1:
            return
        rows = describe_credentials(cwd=self.engine.session.cwd, trusted=is_repo_trusted(self.engine.session.cwd))
        in_file = any(r["name"] == slot_name and r.get("in_file") for r in rows)

        def _after(result):
            if not result or result.get("action") != "save":
                return
            try:
                saved_name = save_credential(result["name"], result["value"])
            except ValueError as exc:
                self._notice(str(exc))
                return
            self._refresh_readiness(probe_local=True)
            self._refresh_chrome()
            self._flash("Saved %s" % saved_name)
            if pending_message:
                self._submit_ready(pending_message)

        self.push_screen(KeyEditModal(name=slot_name, label=slot_name, in_file=in_file), _after)

    def _submit_ready(self, text):
        """Submit ``text`` to the engine once connection readiness is satisfied."""
        self._settle_question()
        self._hide_selection_bar()
        result = self.engine.submit(text)
        if result.get("steered"):
            self._stream().mount(UserMessage(text, timestamp=local_time()))
            self._flash("Steering active turn...")
            self.call_after_refresh(self._follow_tail)
        elif result.get("queued"):
            self._notice("queued as a follow-up; it runs when the current turn ends")

    def _send(self, text):
        """Start a turn with ``text`` (intercepting for Step-0 setup if unconfigured)."""
        options = self._pending_options
        if options and text.isdigit() and 1 <= int(text) <= len(options):
            text = options[int(text) - 1]
        if self._enforce_readiness and not self.engine.is_running():
            cur_prov = str(self.engine.session.config.get("default_provider") or "openrouter")
            cur_mod = str(self.engine.session.config.get("default_model") or "")
            need_probe = (
                not self._readiness.get("ready", True)
                or self._readiness.get("provider") != cur_prov
                or self._readiness.get("model") != cur_mod
            )
            readiness = self._refresh_readiness(probe_local=need_probe)
            if not readiness.get("ready", True):
                tab = "local" if readiness.get("is_local") else "openrouter"
                self.action_open_setup(initial_tab=tab, pending_message=text, restore_on_cancel=True)
                return
        self._submit_ready(text)

    # ------------------------------------------------------------------ actions

    def action_stop_turn(self):
        """Esc: close an open picker, else stop the running turn (once; repeats are ignored)."""
        if isinstance(self.screen, ModalScreen):
            self.screen.action_cancel()
            return
        if self.engine.is_running() and not self._stopping:
            self._stopping = True
            self.engine.abort()
            self._refresh_status()

    def action_stop_or_hint(self):
        selected = self._current_selection()
        if selected:
            self._last_copied = selected
            self.copy_to_clipboard(selected)
            self._flash("Copied %d chars" % len(selected))
            return
        if self.engine.is_running():
            self.action_stop_turn()
        else:
            self.notify("Ctrl+Q quits.", timeout=2)

    def action_next_mode(self):
        current = self.engine.session.mode
        index = MODE_ORDER.index(current) if current in MODE_ORDER else -1
        self.engine.set_mode(MODE_ORDER[(index + 1) % len(MODE_ORDER)])

    def action_open_setup(self, initial_tab=None, pending_message="", restore_on_cancel=False):
        """Open the guided two-path model setup modal (OpenRouter vs. Local Server)."""
        if len(self.screen_stack) > 1:
            return
        tab = initial_tab
        if not tab:
            cur_prov = str(self.engine.session.config.get("default_provider") or "openrouter")
            tab = "local" if cur_prov != "openrouter" and self._readiness.get("is_local") else "openrouter"
        modal = SetupModal(self.engine, initial_tab=tab, pending_message=pending_message)

        def _after(result):
            self._refresh_readiness(probe_local=True)
            self._refresh_chrome()
            if result and result.get("configured"):
                self._flash("Connected: %s/%s" % (result["provider"], result["model"]))
                if pending_message:
                    self._submit_ready(pending_message)
                return
            if restore_on_cancel and pending_message:
                composer = self.query_one("#composer", Composer)
                if not composer.text.strip():
                    composer.load_text(pending_message)
                    composer.move_cursor(composer.document.end)
                self._flash("Setup deferred - type /setup or press Ctrl+K when ready", seconds=3.5)

        self.push_screen(modal, _after)

    def action_pick_model(self, pending_message=""):
        """Open the model picker modal and apply the chosen model to the live engine."""
        if len(self.screen_stack) > 1:
            return
        config = self.engine.session.config
        readiness_map = (
            provider_readiness_map(config=config, cwd=self.engine.session.cwd)
            if self._enforce_readiness
            else None
        )
        modal = ModelPickerModal(
            models=self.engine.list_models(),
            current_provider=config.get("default_provider") or "openrouter",
            current_model=config.get("default_model") or "",
            parse_target=self.engine.parse_model_target,
            readiness_by_provider=readiness_map,
        )

        def _apply(choice):
            if not choice:
                return
            provider, model_id = choice
            try:
                res = self.engine.set_model(provider, model_id)
            except ValueError as exc:
                self._notice("Could not switch model: %s" % exc)
                return
            self._flash("Model: %s/%s" % (res["provider"], res["model"]))
            if self._enforce_readiness:
                readiness = self._refresh_readiness(probe_local=True)
                self._refresh_chrome()
                if not readiness.get("ready", True) and readiness.get("reason") == "missing_api_key":
                    slot = readiness.get("secret_slot")
                    if slot:
                        self._prompt_single_secret(slot, pending_message=pending_message)
                        return
                if pending_message and readiness.get("ready", True):
                    self._submit_ready(pending_message)

        self.push_screen(modal, _apply)

    def preview_theme(self, theme_id):
        """Apply ``theme_id`` for a live preview (the picker calls this as the highlight moves)."""
        self._apply_theme(theme_id)

    def _apply_theme(self, theme_id):
        """Swap the live palette and Textual theme, then redraw everything that embeds colors.

        ``PALETTE`` is updated in place so every renderer that reads it sees the new colors;
        CSS follows through the Textual theme variables, and ``Live`` widgets rebuild their
        Rich content.
        """
        theme_id = normalize_theme(theme_id)
        PALETTE.update(build_palette(theme_id))
        self._theme_id = theme_id
        self.theme = theme_name(theme_id)
        # The mode chip's hue is painted inline from the palette, so a theme switch has to
        # invalidate the cache that normally keeps the timer from restyling it every tick.
        self._chip_mode = ""
        for widget in self.query(Live):
            widget.restyle()
        self._meta_dirty = True
        self._refresh_chrome()

    def action_pick_theme(self):
        """Open the live-preview theme picker; Enter keeps and saves the theme, Esc reverts."""
        if len(self.screen_stack) > 1:
            return
        before = self._theme_id

        def _apply(choice):
            if not choice:
                self._apply_theme(before)
                return
            self.engine.set_theme(choice)
            self._flash("Theme: %s" % choice)

        self.push_screen(ThemePickerModal(before), _apply)

    def action_pick_harness(self):
        """Open the build picker; choosing another build saves the session and restarts into it."""
        if len(self.screen_stack) > 1:
            return

        def _apply(choice):
            if not choice:
                return
            message = self.engine._harness_command(choice)
            # A real switch exits the app (harness_switch event); only report when staying.
            if not self.engine.pending_switch:
                self._notice(message)

        self.push_screen(HarnessPickerModal(list_tfc_harnesses()), _apply)

    def action_pick_keys(self):
        """Open the API credentials screen (status list, masked entry, custom keys)."""
        if len(self.screen_stack) > 1:
            return

        def _after_keys(result):
            if self._enforce_readiness:
                self._refresh_readiness(probe_local=True)
            self._refresh_chrome()
            if result == "open_setup":
                self.action_open_setup()

        self.push_screen(KeysModal(self.engine.session.cwd), _after_keys)

    def action_copy_chat(self):
        """Copy the whole conversation as Markdown."""
        from hotfix_coder.environment_notice import strip_environment_notices_from_transcript

        self.copy_text(strip_environment_notices_from_transcript(self.engine.transcript_markdown()), "conversation")

    def action_export_metadata(self):
        """Copy the full metadata bundle: versions, config, memory, and the stamped log."""
        try:
            text = self.engine.export_metadata_json(client_versions=self._client_versions())
        except Exception as exc:  # noqa: BLE001 - an export must never kill the app
            self._flash("Export failed: %s" % exc, seconds=4)
            return
        self.copy_text(text, "metadata")
        self._flash("Copied metadata (%d chars)" % len(text))

    def action_copy_selection(self):
        """Copy the current highlight explicitly (the ``Copy`` button beside Quote)."""
        text = self._selection_text or self._current_selection()
        if not str(text or "").strip():
            self._flash("Highlight some text first")
            return
        self._last_copied = str(text)
        self.copy_text(str(text), "selection")

    def action_pick_mode(self):
        """Open the mode picker from the mode chip, keeping ``agent`` as the default."""
        if len(self.screen_stack) > 1:
            return
        from hotfix_coder.rich_repl import MODE_HINTS

        modal = ModePickerModal(MODE_ORDER, self.engine.session.mode, hints=MODE_HINTS)

        def _apply(choice):
            if not choice:
                return
            name = self.engine.set_mode(choice)
            self._flash("Mode: %s" % name)

        self.push_screen(modal, _apply)

    # ------------------------------------------------------------------ settings & logs

    def _client_versions(self):
        """Return the facts only this package knows, for the export bundle and Settings.

        The harness cannot import the coder (the coder depends on the harness), so the
        client contributes its own numbers here instead of the export guessing at them.
        """
        facts = {"coder_version": __version__}
        try:
            import textual

            facts["textual_version"] = str(getattr(textual, "__version__", "") or "")
        except Exception:
            facts["textual_version"] = ""
        return facts

    def settings_context(self):
        """Return the plain-data facts the Settings modal draws, built fresh on every open.

        Everything here is read from the live engine and the live credential store, so the
        screen can never show a model, mode, or key status that the run is not actually
        using. Returning one dict also means the modal needs no engine access of its own,
        which keeps it small and makes it testable without a session.
        """
        config = self.engine.session.config
        state = self.engine.state()
        credentials = []
        try:
            credentials = describe_credentials(
                cwd=self.engine.session.cwd,
                trusted=is_repo_trusted(self.engine.session.cwd),
            )
        except Exception:
            credentials = []
        readiness = self._readiness or {}
        model = {
            "provider": config.get("default_provider") or "",
            "model_id": config.get("default_model") or "",
            "endpoint": config.get("default_base_url") or "",
            "thinking": str(config.get("default_thinking_level") or "none"),
            "ready": bool(readiness.get("ready", True)),
            "status": str(readiness.get("headline") or ("ready" if readiness.get("ready", True) else "needs setup")),
        }
        try:
            harnesses = [
                {"id": row.get("id"), "label": row.get("label") or row.get("version"), "active": row.get("active")}
                for row in list_tfc_harnesses()
            ]
        except Exception:
            harnesses = []

        return {
            "title": "%s/%s" % (config.get("default_provider") or "?", config.get("default_model") or "?"),
            "versions": {
                "hotfix coder": __version__,
                "hotfix harness": "%s (%s)" % (self._version_tag, self._harness_package_version()),
                "thoughtflow": self._package_version("thoughtflow"),
                "python": self._python_version().replace("cpython ", ""),
            },
            "session": {
                "session_id": state.get("sessionId") or "",
                "cwd": state.get("cwd") or self.engine.session.cwd,
                "mode": state.get("mode") or "",
                "profile": state.get("profile") or "",
                "turns": state.get("turns") or 0,
                "record_path": self._session_record_path(),
                "events_path": self.engine.events_log_path() if hasattr(self.engine, "events_log_path") else "",
            },
            "model": model,
            "credentials": credentials,
            "modes": list(MODE_ORDER),
            "thinking_levels": list((self.engine.thinking_view() or {}).get("thinking_levels") or []),
            "themes": list(theme_ids()),
            "theme": {"active": self._theme_id},
            "harnesses": harnesses,
            "shortcuts": [
                "Ctrl+S settings  %s  Ctrl+L event log" % GLYPHS["dot"],
                "Ctrl+P model  %s  Ctrl+K keys  %s  Ctrl+Y theme" % (GLYPHS["dot"], GLYPHS["dot"]),
                "Enter send  %s  Shift+Enter newline  %s  Shift+Tab mode" % (GLYPHS["dot"], GLYPHS["dot"]),
                "Terminal.app: map Shift+Return to \\033[13;2u for Shift+Enter;",
                "iTerm2: Settings, Profiles, Keys, add Shift+Return sending \\033[13;2u.",
            ],
        }

    def _package_version(self, name):
        """Return ``name``'s ``__version__`` from the already-imported module, or ``?``."""
        try:
            module = sys.modules.get(name)
            if module is None:
                return "?"
            return str(getattr(module, "__version__", "") or "?")
        except Exception:
            return "?"

    def _python_version(self):
        """Return the running interpreter as ``cpython 3.12.11``."""
        parts = ".".join(str(part) for part in sys.version_info[:3])
        return "%s %s" % (sys.implementation.name, parts)

    def _harness_package_version(self):
        """Return the loaded harness package's version number."""
        try:
            from hotfix_harness import __version__ as harness_version

            return str(harness_version)
        except Exception:
            return "?"

    def _session_record_path(self):
        """Return the saved session record's path, or ``""`` when persistence is off."""
        try:
            hint = getattr(self.engine, "_record_path_hint", None)
            if callable(hint):
                return str(hint() or "")
        except Exception:
            return ""
        return ""

    def settings_apply(self, action, value):
        """Apply one preference chosen in Settings, then repaint the chrome.

        Settings only mutates through this one method, which is what keeps the modal from
        knowing any engine internals and gives tests a single seam to drive.
        """
        try:
            if action == "mode":
                self.engine.set_mode(str(value))
            elif action == "thinking":
                self.engine.set_thinking_level(str(value))
            elif action == "theme":
                self.engine.set_theme(str(value))
                self._apply_theme(str(value))
            else:
                self._flash("Nothing to apply for %s" % action)
                return
        except (ValueError, RuntimeError) as exc:
            self._flash(str(exc), seconds=4)
            return
        self._refresh_chrome()

    def action_open_settings(self, tab="environment"):
        """Ctrl+S, Cmd+S, or the top-bar ``settings`` link: open the tabbed Settings modal."""
        if len(self.screen_stack) > 1:
            return
        modal = SettingsModal(self.settings_context(), initial_tab=tab or "environment")

        def _after(result):
            if not result:
                return
            action = str(result.get("action") or "")
            if action == "open":
                target = str(result.get("target") or "")
                if target == "model":
                    self.action_pick_model()
                elif target == "setup":
                    self.action_open_setup()
                elif target == "harness":
                    self.action_pick_harness()
                return
            if action == "edit_key":
                self._edit_credential(str(result.get("name") or ""))
                return
            if action == "logs":
                self.action_open_logs()
                return
            if action == "export":
                self.action_export_metadata()

        self.push_screen(modal, _after)

    def _edit_credential(self, name):
        """Open the masked key editor for ``name`` (empty means ``add a custom key``)."""
        rows = describe_credentials(cwd=self.engine.session.cwd, trusted=is_repo_trusted(self.engine.session.cwd))
        match = next((row for row in rows if row.get("name") == name), None)
        in_file = bool(match and match.get("in_file"))
        label = str(match.get("label") or name) if match else name

        def _after(result):
            if not result:
                return
            try:
                if result.get("action") == "save":
                    saved = save_credential(result["name"], result["value"])
                    self._flash("Saved %s" % saved)
                elif result.get("action") == "clear":
                    cleared = clear_credential(result["name"])
                    self._flash("Cleared %s" % result["name"] if cleared else "%s was not stored" % result["name"])
            except ValueError as exc:
                self._flash(str(exc), seconds=4)
                return
            self._refresh_readiness(probe_local=True)
            self._refresh_chrome()

        self.push_screen(KeyEditModal(name=name, label=label, in_file=in_file), _after)

    def action_open_shortcuts(self):
        """Open the keyboard shortcuts reference dialog."""
        if len(self.screen_stack) > 1:
            return
        self.push_screen(ShortcutsModal())

    def action_open_logs(self):
        """Ctrl+L, Cmd+L, or the top-bar ``logs`` link: open the stamped event log.

        Named as an action because Textual binds it, and it is also the entry point the
        Settings modal hands off to, so there is one path into the log view.
        """
        if len(self.screen_stack) > 1:
            return
        try:
            events = self.engine.log_events()
        except Exception as exc:  # noqa: BLE001 - the log view must open even if a read fails
            self._flash("Could not read the event log: %s" % exc, seconds=4)
            return
        try:
            export_json = self.engine.export_metadata_json(client_versions=self._client_versions())
        except Exception:
            export_json = ""
        try:
            log_path = self.engine.events_log_path()
        except Exception:
            log_path = ""
        modal = LogsModal(
            events,
            log_path=log_path,
            export_json=export_json,
            title=self.engine.state().get("title") or "",
        )

        def _after(result):
            if not result:
                return
            action = str(result.get("action") or "")
            if action == "copy":
                self.copy_text(str(result.get("text") or ""), str(result.get("what") or "event"))
                return
            if action == "export":
                self.action_export_metadata()
                return
            if action == "save":
                self._save_export(export_json)

        self.push_screen(modal, _after)

    def _save_export(self, export_json):
        """Write the metadata bundle beside the session record and copy the path.

        Writing next to the session is what makes the file findable later: it sits with the
        conversation it describes, under the same workspace folder, and its name says which
        session it belongs to.
        """
        events_path = ""
        try:
            events_path = self.engine.events_log_path()
        except Exception:
            events_path = ""
        if not events_path or not export_json:
            self._flash("Nothing to save (session persistence is off)", seconds=4)
            return
        target = events_path[: -len(".events.jsonl")] + ".export.json" if events_path.endswith(".events.jsonl") else ""
        if not target:
            self._flash("Nothing to save (no session path)", seconds=4)
            return
        try:
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(export_json)
        except OSError as exc:
            self._flash("Could not write %s: %s" % (target, exc), seconds=4)
            return
        self.copy_text(target, "export path")
        self._flash("Saved %s" % os.path.basename(target), seconds=3)

    def action_quote_selection(self):
        """Put the highlighted passage in the composer as a Markdown blockquote, ready for a comment."""
        text = self._selection_text or self._current_selection()
        if not text.strip():
            self._flash("Highlight some text first")
            return
        lines = [("> " + line) if line.strip() else ">" for line in text.strip().splitlines()]
        quoted = "\n".join(lines) + "\n\n"
        composer = self.query_one("#composer", Composer)
        existing = composer.text
        joiner = "\n" if existing and not existing.endswith("\n") else ""
        composer.load_text(existing + joiner + quoted)
        composer.move_cursor(composer.document.end)
        composer.focus()
        self.screen.clear_selection()
        self._hide_selection_bar()

    def action_paste_clipboard(self):
        """Ctrl+V: paste the system clipboard into the composer, whatever has focus."""
        if len(self.screen_stack) > 1:
            return
        self._paste_into_composer(self._read_clipboard())

    def action_cycle_thinking(self):
        """Cycle through the certified thinking levels of the active model."""
        view = self.engine.thinking_view() if hasattr(self.engine, "thinking_view") else {}
        levels = list(view.get("thinking_levels") or [])
        if not levels:
            self._flash("Thinking: NA")
            return
        current = str(view.get("thinking_effective") or "")
        index = levels.index(current) if current in levels else -1
        nxt = levels[(index + 1) % len(levels)]
        level = self.engine.set_thinking_level(nxt)
        self._flash("Thinking: %s" % level)

    def action_quit_app(self):
        if self.engine.is_running():
            self.engine.abort()
        self.exit()


def launch_interface(engine):
    """Run the full-screen conversation interface bound to ``engine`` until the person quits."""
    InterfaceApp(engine).run()
