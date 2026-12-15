"""Transcript widgets for Neo V6: left-aligned nested trees, streamed code/diffs, slim footer."""

from datetime import datetime
import time

from rich.segment import Segment
from rich.style import Style
from rich.syntax import Syntax
from rich.text import Text
from textual.containers import Horizontal, Vertical
from textual.strip import Strip
from textual.widgets import Button, Input, Markdown, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.neo_v6.tokens import (
    GLYPHS,
    OUTER_PIPE_COLOR_KEY,
    get_palette,
    role_color,
)


def local_hhmmss_cc():
    """Return local ``HH:MM:SS.cc`` (seconds and hundredths, no calendar date)."""
    now = datetime.now()
    return "%s.%02d" % (now.strftime("%H:%M:%S"), now.microsecond // 10000)


class UserMessage(Vertical):
    """Rounded brass user message card: one ``YOU  hh:mm:ss`` header row, Undo, Copy Msg, body.

    The header row is the only place the speaker and time appear (no border title or
    subtitle), so the card never says "YOU" twice. Undo asks the app to remove this
    message and everything after it (``app.undo_from``).
    """

    def __init__(self, text, turn_id=0, stamp="", allow_undo=False, **kwargs):
        super().__init__(classes="neo-user-msg", **kwargs)
        self._text = str(text or "")
        self.turn_id = turn_id
        self._stamp = str(stamp or local_hhmmss_cc())
        self._allow_undo = bool(allow_undo)

    @property
    def text(self):
        """The original prompt text (used by Undo to report what was removed)."""
        return self._text

    def compose(self):
        """Compose the single header row (YOU, time, actions) and the body."""
        with Horizontal(classes="neo-msg-head"):
            yield Static("YOU", classes="neo-who-user")
            yield Static(self._stamp, classes="neo-time")
            with Horizontal(classes="neo-inline-actions"):
                if self._allow_undo:
                    yield Button("Undo", classes="neo-inline-btn neo-undo-msg")
                yield Button("Copy Msg", classes="neo-inline-btn neo-copy-msg")
        yield Static(self._text, classes="neo-user-body")

    def on_button_pressed(self, event):
        """Handle Copy Msg and Undo buttons."""
        if event.button.has_class("neo-copy-msg"):
            event.stop()
            self.app.copy_text_with_toast(self._text, "Message copied")
        elif event.button.has_class("neo-undo-msg"):
            event.stop()
            undo = getattr(self.app, "undo_from", None)
            if callable(undo):
                undo(self.turn_id)


class ProseBlock(Vertical):
    """Agent prose block: bright text, streaming rail, and always-visible Copy / Quote."""

    def __init__(self, turn_id=0, **kwargs):
        super().__init__(classes="neo-prose-wrap streaming", **kwargs)
        self.turn_id = turn_id
        self._buffer = ""
        self._stream = None
        self._mounted = False
        self._finished = False

    def compose(self):
        """Compose subtle always-visible actions and the Markdown body."""
        with Horizontal(classes="neo-msg-head"):
            yield Static("", classes="neo-time")
            with Horizontal(classes="neo-inline-actions"):
                yield Button("Copy Msg", classes="neo-inline-btn neo-copy-prose")
        yield Markdown("", classes="neo-prose-md")

    def on_mount(self):
        """Render any buffered markdown text on mount."""
        self._mounted = True
        if self._buffer:
            self.query_one(Markdown).update(self._buffer)

    def append_delta(self, delta):
        """Append streamed text to the Markdown widget."""
        chunk = str(delta or "")
        self._buffer += chunk
        if not self._mounted:
            return
        self.query_one(Markdown).update(self._buffer)

    def finish(self):
        """Stop the streaming rail and finalize the Markdown block."""
        self._finished = True
        self.remove_class("streaming")
        if self._mounted and self._buffer:
            self.query_one(Markdown).update(self._buffer)

    def plain_text(self):
        """Return the accumulated markdown prose."""
        return self._buffer

    def on_button_pressed(self, event):
        """Handle Copy Msg button."""
        if event.button.has_class("neo-copy-prose"):
            event.stop()
            self.app.copy_text_with_toast(self._buffer, "Reply copied")


class PipeFrame(Vertical):
    """A container that draws its own curved left pipe, so children can never misalign it.

    The frame paints a three-column gutter in ``render_line``: a rounded top corner and
    dash on the first row, a vertical pipe on every middle row, and a rounded bottom
    corner on the last row once the frame is closed. Every child (head label, body,
    tail) carries ``margin-left: 3`` from ``neo.tcss``, so children start exactly at
    column 3 and never cover the gutter. Alignment is therefore a property of the
    layout itself rather than of each child's padding or border:

        \u256d\u2500 Strategist          <- head label child at column 3
        \u2502  body child...       <- body children at column 3
        \u2570\u2500 Done 2s . $0.0006  <- tail child at column 3, on the last row

    Nested frames sit inside the body, so their own corner lands on column 3 of the
    parent and their children on column 6, and so on for any depth.

    Subclasses override ``pipe_color`` and ``head_text``. Widgets mounted before the
    frame itself is mounted are buffered and attached in ``on_mount`` (Textual cannot
    mount into an unmounted parent).
    """

    def __init__(self, palette_name="crimson", frame_classes="", **kwargs):
        """Initialize an open (not yet closed) pipe frame."""
        classes = ("neo-pipe-frame " + str(frame_classes or "")).strip()
        super().__init__(classes=classes, **kwargs)
        self._palette_name = palette_name
        self._mounted = False
        self._pending = []
        self._pending_tail = None
        self._pipe_closed = False

    def compose(self):
        """Compose the head label row, the body container, and the hidden tail row."""
        yield _PipeHead("", classes="neo-pipe-head")
        yield Vertical(classes="neo-pipe-body")
        yield Vertical(classes="neo-pipe-tail")

    def on_mount(self):
        """Attach buffered children, paint the head, and hide the tail until close."""
        self._mounted = True
        body = self.pipe_body()
        for widget in self._pending:
            body.mount(widget)
        self._pending = []
        if self._pending_tail is not None:
            tail_widget = self._pending_tail
            self._pending_tail = None
            self.set_tail(tail_widget)
        self._sync_tail()
        self.paint_head()

    def pipe_color(self):
        """Return the hex color of this frame's pipe (subclasses override)."""
        return get_palette(self._palette_name)["faint"]

    def head_text(self):
        """Return the Rich ``Text`` shown on the head row after the corner (override)."""
        return Text("")

    def pipe_body(self):
        """Return the inner body container that holds this frame's children."""
        return self.query_one(".neo-pipe-body", Vertical)

    def pipe_tail(self):
        """Return the tail container that sits on the frame's last row once closed."""
        return self.query_one(".neo-pipe-tail", Vertical)

    def mount_block(self, widget):
        """Mount ``widget`` at the end of the body (buffered until the frame mounts)."""
        if not self._mounted:
            self._pending.append(widget)
            return
        self.pipe_body().mount(widget)

    def set_tail(self, widget):
        """Replace the tail row content with ``widget`` (for example a ``TurnFooter``)."""
        if not self._mounted:
            self._pending_tail = widget
            return
        tail = self.pipe_tail()
        for child in list(tail.children):
            child.remove()
        tail.mount(widget)
        self._sync_tail()

    def set_tail_text(self, text):
        """Show ``text`` (a Rich ``Text`` or string) as a one-row quiet tail."""
        self.set_tail(Static(text, classes="neo-pipe-tail-text"))

    def close_pipe(self):
        """Mark the frame closed so the last row draws the rounded bottom corner."""
        self._pipe_closed = True
        if self._mounted:
            self._sync_tail()
            self.refresh()

    def restyle(self, palette_name):
        """Repaint the gutter and head for ``palette_name``."""
        self._palette_name = palette_name
        if self._mounted:
            self.paint_head()
            self.refresh()

    def paint_head(self):
        """Render ``head_text`` into the head row."""
        if not self._mounted:
            return
        for head in self.query(".neo-pipe-head"):
            if head.parent is self:
                head.update(self.head_text())

    def _sync_tail(self):
        """Show the tail row only when the frame is closed and has tail content."""
        if not self._mounted:
            return
        tail = self.pipe_tail()
        tail.display = self._pipe_closed and len(tail.children) > 0

    def _gutter_glyphs(self, y, height):
        """Return the three gutter characters for row ``y`` of a frame ``height`` rows tall."""
        if y == 0:
            return GLYPHS["pipe_tl"] + GLYPHS["pipe_h"] + " "
        if self._pipe_closed and y == height - 1:
            return GLYPHS["pipe_bl"] + GLYPHS["pipe_h"] + " "
        return GLYPHS["pipe_v"] + "  "

    def render_line(self, y):
        """Draw the gutter for row ``y``; children are composited over columns 3+."""
        width = int(self.size.width)
        height = int(self.size.height)
        base = self.rich_style
        glyphs = self._gutter_glyphs(y, height)
        pipe_style = base + Style(color=self.pipe_color())
        segments = [
            Segment(glyphs[:width], pipe_style),
            Segment(" " * max(width - len(glyphs), 0), base),
        ]
        return Strip(segments, width)


class _PipeHead(Static):
    """Head label row of a ``PipeFrame``; a click toggles the owning frame when foldable."""

    def on_click(self):
        """Toggle the owning frame's body if it supports folding."""
        toggle = getattr(self.parent, "toggle_fold", None)
        if callable(toggle):
            toggle()


class TurnPipe(PipeFrame):
    """Outer strategist pipe wrapping all activities, lanes, prose, and footer of one turn."""

    def __init__(self, turn_id=0, palette_name="crimson", **kwargs):
        """Initialize the strategist pipe for ``turn_id``."""
        super().__init__(palette_name=palette_name, frame_classes="neo-turn-pipe", **kwargs)
        self.turn_id = turn_id

    def pipe_color(self):
        """The strategist pipe uses the palette's ``ice`` so it never collides with a role."""
        return get_palette(self._palette_name)[OUTER_PIPE_COLOR_KEY]

    def head_text(self):
        """Return the bold ``Strategist`` label."""
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append("Strategist", style="bold " + self.pipe_color())
        return line

    def close_turn(self, status="Done", ok=True, footer=None):
        """Close the pipe with ``footer`` as the tail row, or a plain status when absent."""
        if footer is not None:
            self.set_tail(footer)
        elif not self._has_tail():
            pal = get_palette(self._palette_name)
            line = Text(no_wrap=True)
            line.append(str(status or "Done"), style=pal["ok"] if ok else pal["warn"])
            self.set_tail_text(line)
        self.close_pipe()

    def _has_tail(self):
        """Return True when a tail widget is already set or pending."""
        if self._pending_tail is not None:
            return True
        if not self._mounted:
            return False
        return len(self.pipe_tail().children) > 0


class DelegationGroup(PipeFrame):
    """Muted pipe grouping lanes that run in parallel (``Parallel . 5 specialists``)."""

    def __init__(self, group_id, label="", palette_name="crimson", turn_id=0, **kwargs):
        """Initialize the group frame; ``label`` overrides the computed specialist count."""
        super().__init__(palette_name=palette_name, frame_classes="neo-delegation-group", **kwargs)
        self.group_id = group_id
        self.turn_id = turn_id
        self._label = str(label or "")
        self.lanes = []

    def pipe_color(self):
        """Groups use the muted palette tone so role colors stay the focus."""
        return get_palette(self._palette_name)["muted"]

    def head_text(self):
        """Return ``Parallel . N specialists`` (or the explicit label)."""
        pal = get_palette(self._palette_name)
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append("Parallel", style="bold " + pal["muted"])
        count = len(self.lanes)
        if count:
            noun = "specialist" if count == 1 else "specialists"
            line.append(" %s %d %s" % (GLYPHS["dot"], count, noun), style=pal["faint"])
        elif self._label:
            line.append(" %s %s" % (GLYPHS["dot"], self._label), style=pal["faint"])
        return line

    def add_lane(self, lane):
        """Mount ``lane`` inside the group and refresh the specialist count."""
        self.lanes.append(lane)
        self.mount_block(lane)
        self.paint_head()

    def finish_group(self):
        """Close the group pipe once every lane has reported back."""
        pal = get_palette(self._palette_name)
        line = Text(no_wrap=True)
        line.append(GLYPHS["check"] + " ", style=pal["ok"])
        line.append("all back", style=pal["faint"])
        self.set_tail_text(line)
        self.close_pipe()


def objective_label(text, limit=100):
    """Return the first meaningful line of a contract objective, markdown stripped.

    Contract objectives often open with scaffolding such as ``## Task (verbatim)``;
    those heading lines, blank lines, and fence markers are skipped so the lane head
    shows the actual instruction. Example::

        >>> objective_label("## Task (verbatim)\\n\\n**Read** one file: `a.py`")
        'Read one file: a.py'
    """
    for raw in str(text or "").splitlines():
        clean = raw.strip()
        if not clean or clean.startswith("#") or clean.startswith("```"):
            continue
        for mark in ("**", "__", "`"):
            clean = clean.replace(mark, "")
        clean = clean.lstrip("-*> ").strip()
        if clean:
            return clean[:limit]
    return ""


class LaneCard(PipeFrame):
    """One specialist lane drawn as a role-colored curved pipe.

    Head row: role and objective (plus a live clock while running). Body: one row per
    tool call and a dim streamed text block for the specialist's own words. Tail row
    (once finished): ``check done 3s . summary``. When folded, only the head and tail
    rows show, which still reads as one closed curve.
    """

    def __init__(
        self,
        lane_id,
        role,
        label,
        depth=0,
        palette_name="crimson",
        density="live",
        motion="full",
        turn_id=0,
        **kwargs
    ):
        super().__init__(palette_name=palette_name, frame_classes="neo-lane", **kwargs)
        self.lane_id = lane_id
        self.role = role
        self.label = objective_label(label) or str(label or "")[:100]
        self.summary = "done"
        self.depth = int(depth)
        self.actions = 0
        self.elapsed = 0
        self.closed = False
        self.turn_id = turn_id
        self._density = density
        self._motion = motion
        self._clock = None
        self._text_block = None
        self._text_buffer = ""

    def on_mount(self):
        """Attach buffered children, apply fold state, and start the live clock."""
        super().on_mount()
        self.set_folded(self.closed if self._density == "live" else self._density == "folded")
        self._clock = self.set_interval(1.0, self._tick_clock)

    def pipe_color(self):
        """Each lane uses its role color."""
        return role_color(self.role)

    def head_text(self):
        """Return ``Role  objective`` plus the live clock while running."""
        pal = get_palette(self._palette_name)
        rc = role_color(self.role)
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append(self.role.capitalize(), style="bold " + rc)
        if self.label:
            line.append("  " + self.label, style=pal["body"] if self.closed else pal["paper"])
        if not self.closed:
            line.append("  live %ds" % self.elapsed, style=pal["heat"][2])
        return line

    def _tick_clock(self):
        """Increment the live clock while the specialist is still running."""
        if self.closed:
            return
        self.elapsed += 1
        self.paint_head()

    def add_step(self, text):
        """Append one tool-call row; later specialist text starts a fresh text block."""
        self.actions += 1
        self._text_block = None
        self._text_buffer = ""
        pal = get_palette(self._palette_name)
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append(GLYPHS["dot"] + " ", style=role_color(self.role))
        line.append(str(text or ""), style=pal["muted"])
        self.mount_block(Static(line, classes="neo-lane-step"))

    def append_text(self, delta):
        """Stream the specialist's own words into one dim, wrapping text block."""
        chunk = str(delta or "")
        if not chunk:
            return
        if self._text_block is None:
            self._text_block = Static("", classes="neo-lane-text")
            self._text_buffer = ""
            self.mount_block(self._text_block)
        self._text_buffer += chunk
        self._text_block.update(Text(self._text_buffer.strip("\n"), style=get_palette(self._palette_name)["muted"]))

    def mount_child(self, widget):
        """Mount a nested widget (subagent ``ThoughtBlock`` or nested ``LaneCard``)."""
        self._text_block = None
        self.mount_block(widget)

    def finish_lane(self, summary=None, duration=None, actions=None):
        """Mark the lane complete, draw the tail row, and fold unless ``expanded``.

        Named ``finish_lane`` (not ``close``) because ``close`` would shadow Textual's
        ``MessagePump.close`` and hang app shutdown.
        """
        if self._clock is not None:
            self._clock.stop()
            self._clock = None
        self.closed = True
        if summary:
            self.summary = str(summary)
        if duration is not None:
            self.elapsed = int(duration)
        if actions is not None:
            self.actions = int(actions)
        pal = get_palette(self._palette_name)
        tail = Text(no_wrap=True, overflow="ellipsis")
        tail.append(GLYPHS["check"] + " ", style=pal["ok"])
        tail.append(self.summary, style=pal["body"])
        tail.append("  %ds" % self.elapsed, style=pal["faint"])
        self.set_tail_text(tail)
        self.close_pipe()
        if self._density != "expanded":
            self.set_folded(True)
        self.paint_head()

    def toggle_fold(self):
        """Toggle visibility of this lane's body."""
        if not self._mounted:
            return
        self.set_folded(self.pipe_body().display)

    def set_folded(self, folded):
        """Collapse or expand the lane body (head and tail rows always stay)."""
        if not self._mounted:
            return
        self.pipe_body().display = not folded

    def set_density(self, density, palette_name):
        """Update display density and palette."""
        self._density = density
        self.restyle(palette_name)
        if density == "folded":
            self.set_folded(True)
        elif density == "expanded":
            self.set_folded(False)
        else:
            self.set_folded(self.closed)


class DiffCard(Vertical):
    """Rounded diff card that streams lines incrementally with tinted bands."""

    def __init__(self, path, added, removed, hunks=None, palette_name="crimson", turn_id=0, **kwargs):
        super().__init__(classes="neo-diff-card", **kwargs)
        self.path = path
        self.added = int(added)
        self.removed = int(removed)
        self.hunks = list(hunks or [])
        self._palette_name = palette_name
        self.turn_id = turn_id
        self._expanded = False
        self._mounted = False

    def compose(self):
        """Compose the file header, tinted diff lines, and optional expand button."""
        with Horizontal(classes="neo-diff-head"):
            yield Static("", classes="neo-diff-title")
            yield Button("Open", classes="neo-inline-btn neo-diff-open")
        yield Static("", classes="neo-diff-lines")
        yield Button("", classes="neo-diff-more")

    def on_mount(self):
        """Paint the header and any initial lines."""
        self._mounted = True
        self.restyle(self._palette_name)

    def append_line(self, line_tuple):
        """Append one streamed diff line ``(lineno, sign, code)``."""
        self.hunks.append(line_tuple)
        if self._mounted:
            self.restyle(self._palette_name)

    def finish(self):
        """Finalize the diff card after all lines stream."""
        if self._mounted:
            self.restyle(self._palette_name)

    def restyle(self, palette_name):
        """Repaint title and diff bands with ``palette_name``."""
        self._palette_name = palette_name
        if not self._mounted:
            return
        pal = get_palette(palette_name)
        head = Text(no_wrap=True)
        head.append(self.path, style="bold " + pal["paper"])
        head.append("   +%d " % self.added, style=pal["ok"])
        head.append("-%d" % self.removed, style=pal["error"])
        self.query_one(".neo-diff-title", Static).update(head)
        shown = self.hunks if self._expanded else self.hunks[:8]
        lines = Text()
        for idx, (lineno, sign, code) in enumerate(shown):
            if idx:
                lines.append("\n")
            lines.append("%4s " % lineno, style=pal["faint"])
            if sign == "+":
                lines.append("+ " + code, style="%s on %s" % (pal["diff_add_fg"], pal["diff_add_bg"]))
            else:
                lines.append("- " + code, style="%s on %s" % (pal["diff_del_fg"], pal["diff_del_bg"]))
        self.query_one(".neo-diff-lines", Static).update(lines)
        more_btn = self.query_one(".neo-diff-more", Button)
        if len(self.hunks) > 8:
            more_btn.display = True
            more_btn.label = "Show less" if self._expanded else "Show %d more lines" % (len(self.hunks) - 8)
        else:
            more_btn.display = False

    def on_button_pressed(self, event):
        """Expand hidden lines or open the Review modal."""
        if event.button.has_class("neo-diff-more"):
            event.stop()
            self._expanded = not self._expanded
            self.restyle(self._palette_name)
        elif event.button.has_class("neo-diff-open"):
            event.stop()
            self.app.open_review_modal(self.path)


class CodeBlockCard(Vertical):
    """Rounded code block that streams syntax-highlighted chunks progressively."""

    def __init__(self, lang, code="", turn_id=0, **kwargs):
        super().__init__(classes="neo-code-card", **kwargs)
        self.lang = lang or "text"
        self.code = str(code or "")
        self.turn_id = turn_id
        self._mounted = False

    def compose(self):
        """Compose language header, always-visible Copy button, and syntax body."""
        with Horizontal(classes="neo-code-head"):
            yield Static(self.lang, classes="neo-code-lang")
            yield Button("Copy Text", classes="neo-inline-btn neo-code-copy")
        yield Static("", classes="neo-code-body")

    def on_mount(self):
        """Render any initial buffered code."""
        self._mounted = True
        self._paint()

    def append_delta(self, chunk):
        """Append a streamed code chunk and re-render syntax highlighting."""
        self.code += str(chunk or "")
        if self._mounted:
            self._paint()

    def finish(self):
        """Finalize the streamed code block."""
        if self._mounted:
            self._paint()

    def _paint(self):
        """Render Rich ``Syntax`` for the accumulated code."""
        body = self.query_one(".neo-code-body", Static)
        body.update(Syntax(self.code or " ", self.lang, theme="monokai", background_color="default"))

    def on_button_pressed(self, event):
        """Copy the code block text."""
        if event.button.has_class("neo-code-copy"):
            event.stop()
            self.app.copy_text_with_toast(self.code, "Code copied")


class QuestionCard(Vertical):
    """Rounded multiple-choice question card backed by keyboard-navigable ``OptionList``."""

    def __init__(self, prompt, options, on_answer, turn_id=0, **kwargs):
        super().__init__(classes="neo-question-card", **kwargs)
        self._prompt = prompt
        norm = []
        for idx, opt in enumerate(options or []):
            if isinstance(opt, dict):
                norm.append({"id": str(opt.get("id") or idx), "label": str(opt.get("label") or opt.get("id") or "")})
            else:
                norm.append({"id": str(idx), "label": str(opt)})
        self._options = norm
        self._on_answer = on_answer
        self.turn_id = turn_id
        self._answered = False

    def compose(self):
        """Compose prompt, ``OptionList``, and custom input."""
        yield Static(self._prompt, classes="neo-question-prompt")
        yield OptionList(classes="neo-question-list")
        yield Input(placeholder="Or type a custom answer and press Enter...", classes="neo-question-custom")

    def on_mount(self):
        """Populate options and highlight the first one."""
        olist = self.query_one(OptionList)
        for opt in self._options:
            olist.add_option(Option(opt["label"], id=opt["id"]))
        if self._options:
            olist.highlighted = 0
        olist.focus()

    def on_key(self, event):
        """Allow digit keys 1-9 to pick an option when not typing in custom input."""
        if self._answered or isinstance(self.app.focused, Input):
            return
        if event.key in ("1", "2", "3", "4", "5", "6", "7", "8", "9"):
            idx = int(event.key) - 1
            if 0 <= idx < len(self._options):
                event.stop()
                self._finish_with(self._options[idx]["label"])

    def on_option_list_option_selected(self, event):
        """Submit the chosen option."""
        if self._answered:
            return
        event.stop()
        opt = next((o for o in self._options if o["id"] == event.option.id), None)
        self._finish_with(opt["label"] if opt else str(event.option.id))

    def on_input_submitted(self, event):
        """Submit a custom answer from the text input."""
        if self._answered:
            return
        text = event.value.strip()
        if text:
            event.stop()
            self._finish_with(text)

    def _finish_with(self, answer):
        """Disable inputs and notify the app so the scenario continues."""
        self._answered = True
        for olist in self.query(OptionList):
            olist.disabled = True
        for inp in self.query(".neo-question-custom"):
            inp.disabled = True
        if callable(self._on_answer):
            self._on_answer(answer)


class TurnFooter(Horizontal):
    """One-row, subdued turn summary that doubles as the strategist pipe's tail row.

    Left: status glyph, status and duration, turn cost, session cost, and a
    ``Review changes`` link. Right: ``Trace: abcd...`` (copies the full id) and
    ``Copy Msg`` (copies the agent's reply). Mounted via ``TurnPipe.close_turn`` so the
    rounded bottom corner of the pipe sits on this exact row.
    """

    def __init__(
        self,
        status,
        duration,
        turn_cost,
        session_cost,
        trace_id,
        ok=True,
        palette_name="crimson",
        turn_id=0,
        **kwargs
    ):
        super().__init__(classes="neo-turn-footer", **kwargs)
        self._status = status
        self._duration = int(duration)
        self._turn_cost = float(turn_cost)
        self._session_cost = float(session_cost)
        self._trace_id = trace_id
        self._ok = bool(ok)
        self._palette_name = palette_name
        self.turn_id = turn_id

    def compose(self):
        """Compose meta text, Review changes, a spacer, Trace, and Copy Msg on one row."""
        yield Static("", classes="neo-footer-meta")
        yield Button("Review changes", classes="neo-footer-link neo-footer-review neo-rec-review")
        yield Static("", classes="neo-footer-spacer")
        if self._trace_id:
            yield Button("Trace: " + self._trace_id[:4] + "...", classes="neo-footer-trace")
        yield Button("Copy Msg", classes="neo-footer-link neo-rec-copy")

    def on_mount(self):
        """Paint the subdued footer text."""
        self.restyle(self._palette_name)

    def restyle(self, palette_name):
        """Repaint the meta text with ``palette_name``."""
        self._palette_name = palette_name
        pal = get_palette(palette_name)
        glyph = GLYPHS["check"] if self._ok else GLYPHS["stop"]
        color = pal["ok"] if self._ok else pal["warn"]
        dot = " " + GLYPHS["dot"] + " "
        meta = Text(no_wrap=True, overflow="ellipsis")
        meta.append(glyph + " ", style=color)
        meta.append("%s %ds" % (self._status, self._duration), style=pal["muted"])
        meta.append(dot + "$%.4f" % self._turn_cost, style=pal["faint"])
        meta.append(dot + "Session $%.4f" % self._session_cost, style=pal["faint"])
        meta.append(dot, style=pal["faint"])
        for m in self.query(".neo-footer-meta"):
            m.update(meta)

    def on_button_pressed(self, event):
        """Handle trace copy, review, and reply copy."""
        btn = event.button
        if btn.has_class("neo-footer-trace"):
            event.stop()
            self.app.copy_text_with_toast(self._trace_id, "Trace %s copied" % self._trace_id[:8])
        elif btn.has_class("neo-rec-review"):
            event.stop()
            self.app.open_review_modal()
        elif btn.has_class("neo-rec-copy"):
            event.stop()
            self.app.copy_turn_reply(self.turn_id)


class ToolRow(Static):
    """Single-line top-level tool execution indicator that updates on completion."""

    def __init__(self, tool_id, name, detail="", palette_name="crimson", **kwargs):
        super().__init__("", classes="neo-tool-row neo-quiet", **kwargs)
        self.tool_id = tool_id
        self._name = str(name or "tool")
        self._detail = str(detail or "")
        self._palette_name = palette_name
        self._status = "running"
        self._summary = ""

    def on_mount(self):
        """Render initial running state."""
        self._paint()

    def finish(self, summary="", ok=True):
        """Mark tool execution finished with optional summary."""
        self._status = "ok" if ok else "err"
        self._summary = str(summary or "")
        self._paint()

    def _paint(self):
        """Draw the tool line with glyph, name, and detail or summary."""
        pal = get_palette(self._palette_name)
        line = Text(no_wrap=True, overflow="ellipsis")
        if self._status == "running":
            line.append(GLYPHS["bullet_live"] + " ", style=pal["heat"][2])
        elif self._status == "ok":
            line.append(GLYPHS["check"] + " ", style=pal["ok"])
        else:
            line.append(GLYPHS["stop"] + " ", style=pal["error"])
        line.append(self._name, style="bold " + pal["body"])
        if self._detail:
            line.append("  " + self._detail, style=pal["muted"])
        if self._summary and self._status != "running":
            line.append("  " + GLYPHS["dot"] + "  " + self._summary, style=pal["faint"])
        self.update(line)


class NoticeLine(Static):
    """Subtle system notice for slash commands, queueing, and status messages."""

    def __init__(self, text, **kwargs):
        super().__init__(str(text or ""), classes="neo-notice-line neo-quiet", **kwargs)


class _ThoughtHead(Static):
    """Clickable/focusable header row that toggles a ``ThoughtBlock``."""

    can_focus = True

    def on_click(self):
        """Toggle the owning ``ThoughtBlock`` on click."""
        if isinstance(self.parent, ThoughtBlock):
            self.parent.toggle()

    def on_key(self, event):
        """Toggle the owning ``ThoughtBlock`` on Enter or Space."""
        if event.key in ("enter", "space") and isinstance(self.parent, ThoughtBlock):
            event.stop()
            self.parent.toggle()


class ThoughtBlock(Vertical):
    """Collapsed-by-default reasoning trace for strategist (hop 0) or subagents (hop > 0)."""

    def __init__(self, role="strategist", hop=0, palette_name="crimson", turn_id=0, **kwargs):
        """Initialize the collapsed thought trace."""
        super().__init__(classes="neo-thought-block", **kwargs)
        self.role = str(role or "strategist")
        self.hop = int(hop or 0)
        self._palette_name = palette_name
        self.turn_id = turn_id
        self._buffer = ""
        self._collapsed = True
        self._started = time.monotonic()
        # Seconds are measured to the last received delta, so the count freezes when
        # the thought ends instead of growing every time the header is repainted.
        self._last_delta = self._started
        self._mounted = False

    def compose(self):
        """Compose the quiet toggle header and hidden italic body."""
        yield _ThoughtHead("", classes="neo-thought-head neo-quiet")
        yield Static("", classes="neo-thought-body collapsed")

    def on_mount(self):
        """Paint the header and any buffered text."""
        self._mounted = True
        self._paint()

    def append_delta(self, delta):
        """Append reasoning text and refresh header counters."""
        chunk = str(delta or "")
        if not chunk:
            return
        self._buffer += chunk
        self._last_delta = time.monotonic()
        if self._mounted:
            self._paint()

    def toggle(self):
        """Expand or collapse the thought body."""
        self._collapsed = not self._collapsed
        if self._mounted:
            for body in self.query(".neo-thought-body"):
                if self._collapsed:
                    body.add_class("collapsed")
                else:
                    body.remove_class("collapsed")
            self._paint()

    def restyle(self, palette_name):
        """Repaint with ``palette_name``."""
        self._palette_name = palette_name
        if self._mounted:
            self._paint()

    def _paint(self):
        """Update the header label and body text."""
        pal = get_palette(self._palette_name)
        hue = pal[OUTER_PIPE_COLOR_KEY] if self.hop == 0 else role_color(self.role)
        glyph = GLYPHS["chevron"] if self._collapsed else GLYPHS["caret"]
        elapsed = max(int(self._last_delta - self._started), 0)
        dot = " " + GLYPHS["dot"] + " "
        head = Text(no_wrap=True, overflow="ellipsis")
        head.append(glyph + " ", style=hue)
        head.append("Thought", style="bold " + hue)
        if self.hop > 0:
            head.append(" (%s)" % self.role.capitalize(), style=hue)
        head.append(dot + "%d chars" % len(self._buffer), style=pal["muted"])
        head.append(dot + "%ds" % elapsed, style=pal["faint"])
        for h in self.query(".neo-thought-head"):
            h.update(head)
        for body in self.query(".neo-thought-body"):
            if not self._collapsed:
                body.update(self._buffer)


class PlanCard(Vertical):
    """Bordered Markdown plan card titled with the plan path."""

    def __init__(self, path, markdown, palette_name="crimson", turn_id=0, **kwargs):
        """Initialize the plan card."""
        super().__init__(classes="neo-plan-card", **kwargs)
        self._path = str(path or "plan")
        self._markdown = str(markdown or "")
        self._palette_name = palette_name
        self.turn_id = turn_id

    def compose(self):
        """Compose the Markdown body."""
        yield Markdown(self._markdown, classes="neo-prose-md")

    def on_mount(self):
        """Set border title with plan path."""
        self.border_title = "Plan " + GLYPHS["dot"] + " " + self._path


class _ArtifactHead(Static):
    """Clickable header row for a collapsed ``ArtifactCard``."""

    def on_click(self):
        """Toggle the owning ``ArtifactCard`` body."""
        if isinstance(self.parent, ArtifactCard):
            self.parent.toggle()


class ArtifactCard(Vertical):
    """Collapsed-by-default artifact card with title and Copy Text action."""

    def __init__(self, title, content, turn_id=0, **kwargs):
        """Initialize the artifact card."""
        super().__init__(classes="neo-artifact-card", **kwargs)
        self._title = str(title or "Artifact")
        self._content = str(content or "")
        self.turn_id = turn_id
        self._collapsed = True

    def compose(self):
        """Compose the header bar with Copy Text button and collapsed body."""
        with Horizontal(classes="neo-msg-head neo-quiet"):
            yield _ArtifactHead(GLYPHS["chevron"] + " " + self._title, classes="neo-time")
            yield Button("Copy Text", classes="neo-inline-btn neo-copy-artifact")
        yield Static(self._content, classes="neo-artifact-body collapsed")

    def toggle(self):
        """Toggle visibility of the artifact body."""
        self._collapsed = not self._collapsed
        for body in self.query(".neo-artifact-body"):
            if self._collapsed:
                body.add_class("collapsed")
            else:
                body.remove_class("collapsed")

    def on_button_pressed(self, event):
        """Copy the artifact content on Copy Text click."""
        if event.button.has_class("neo-copy-artifact"):
            event.stop()
            self.app.copy_text_with_toast(self._content, "Artifact copied")


class RecoveryCard(Vertical):
    """Structured readiness or turn-failure card with one-click setup and retry actions."""

    def __init__(self, failure, **kwargs):
        super().__init__(classes="neo-recovery-card", **kwargs)
        self._failure = dict(failure or {})

    def compose(self):
        """Compose headline, summary, concrete steps, and action buttons."""
        yield Static(str(self._failure.get("title") or "Model Connection Needed"), classes="neo-recovery-title")
        yield Static(str(self._failure.get("summary") or "A model connection is required to run turns."), classes="neo-recovery-summary")
        for step in self._failure.get("steps") or []:
            yield Static("  " + GLYPHS["dot"] + " " + str(step), classes="neo-recovery-step")
        with Horizontal(classes="neo-recovery-actions"):
            yield Button("Connect Model", id="neo-rec-connect", classes="rail-mini-btn")
            yield Button("Retry Last", id="neo-rec-retry", classes="rail-mini-btn")

    def on_button_pressed(self, event):
        """Route Connect Model and Retry Last buttons."""
        bid = event.button.id or ""
        if bid == "neo-rec-connect":
            event.stop()
            self.app.open_add_connection()
        elif bid == "neo-rec-retry":
            event.stop()
            retry_fn = getattr(self.app, "retry_last_prompt", None)
            if callable(retry_fn):
                retry_fn()
