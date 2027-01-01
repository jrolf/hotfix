"""Transcript widgets for Neo V7: left-aligned nested trees, streamed code/diffs, slim footer."""

from datetime import datetime
import os
import re
import time

from rich.cells import cell_len
from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.strip import Strip
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.neo_v7.i18n import localized, mark, t
from hotfix_coder.neo_v7.kit import NeoInput, full_file_path, restore_button_label, secret_service_entry
from hotfix_coder.neo_v7.markdown import NeoMarkdown
from hotfix_coder.neo_v7.model import (
    clone_group_label,
    collapse_text,
    next_step_action,
    should_collapse_work,
    split_markdown_blocks,
    work_group_summary,
)
from hotfix_coder.neo_v7.syntax import code_content, diff_content
from hotfix_coder.neo_v7.tokens import (
    COLLAPSE_TRIGGER_CHARS,
    COLLAPSE_VIEW_CHARS,
    GLYPHS,
    OUTER_PIPE_COLOR_KEY,
    STREAM_TICK_SECONDS,
    cyclic_gradient,
    get_palette,
    role_color,
    status_glyph,
)


def local_hhmmss_cc():
    """Return local ``HH:MM:SS.cc`` (seconds and hundredths, no calendar date)."""
    now = datetime.now()
    return "%s.%02d" % (now.strftime("%H:%M:%S"), now.microsecond // 10000)


def user_message_action_buttons(allow_undo):
    """Return the user-card action buttons: Edit as a word, Copy as a glyph.

    Undo lives on the rail, not on the card. Edit appears only when
    ``allow_undo`` is true, because a question-card answer is not rewritten.
    Copy keeps its glyph and the Copy Msg tooltip.

    Example::

        buttons = user_message_action_buttons(True)
        [str(button.label) for button in buttons]  # Edit, copy glyph
    """
    buttons = []
    if allow_undo:
        edit = Button(t("Edit"), classes="neo-inline-btn neo-edit-msg")
        edit.tooltip = t("Edit")
        edit.i18n_tooltip = "Edit"
        buttons.append(edit)
    copy = Button(GLYPHS["copy"], classes="neo-inline-btn neo-icon-btn neo-copy-msg")
    copy.tooltip = t("Copy Msg")
    copy.i18n_tooltip = "Copy Msg"
    buttons.append(copy)
    return buttons


def sync_user_message_tooltips(root):
    """Refresh Undo, Edit, and Copy Msg hover names under ``root`` after a language change."""
    for widget in root.query(".neo-icon-btn"):
        source = getattr(widget, "i18n_tooltip", None)
        if source:
            widget.tooltip = t(source)


class UserMessage(Vertical):
    """Rounded brass user message card: one ``YOU  hh:mm:ss`` header row, action icons, body.

    The header row is the only place the speaker and time appear (no border title or
    subtitle), so the card never says "YOU" twice. The top-right actions are icons:
    a reverse circular arrow for Undo, a pencil for Edit, and the same two-squares
    copy glyph as the header. Hover names each icon. Undo asks the app to remove this
    message and everything after it (``app.undo_from``). Edit puts the message back in
    the composer (``app.begin_edit``) and changes nothing until it is sent. Both appear
    only on messages the engine can rewind to (``allow_undo``).

    The rounded border is drawn here (``render_line``) rather than by CSS, because a
    CSS border is one color. Each perimeter cell is numbered clockwise from the top-left
    corner and colored at ``index / perimeter - phase`` on the closed loop
    ``app.user_border_stops()`` (brass, dark red, dark yellow, back to brass). The app
    advances ``app.user_border_phase`` on a timer and repaints only visible cards, so
    the colors travel clockwise; with motion off the phase stays 0 and it is static.
    ``neo.tcss`` gives this card no padding and gives its children the margins that
    keep their text where the old border and padding put it.
    """

    def __init__(self, text, turn_id=0, stamp="", allow_undo=False, attachments=None, **kwargs):
        super().__init__(classes="neo-user-msg", **kwargs)
        self._text = str(text or "")
        self.turn_id = turn_id
        self._stamp = str(stamp or local_hhmmss_cc())
        self._allow_undo = bool(allow_undo)
        # Chip dicts from the attachment block: label, name, and kind. The card
        # shows them under the body. They are not clickable in this version.
        self._attachments = list(attachments or [])
        # Collapsed long messages start closed. Rebuild sets this from the segment.
        self._expanded = False

    def on_mount(self):
        """Register this card so the border clock can find it without a tree query."""
        register = getattr(self.app, "register_animated", None)
        if callable(register):
            register(self)

    def on_unmount(self):
        """Drop this card from the animation registry."""
        unregister = getattr(self.app, "unregister_animated", None)
        if callable(unregister):
            unregister(self)

    @property
    def text(self):
        """The original prompt text (used by Undo to report what was removed)."""
        return self._text

    def compose(self):
        """Compose the single header row (YOU, time, action icons) and the body."""
        with Horizontal(classes="neo-msg-head"):
            yield Static(t("YOU"), classes="neo-who-user")
            yield Static(self._stamp, classes="neo-time")
            with Horizontal(classes="neo-inline-actions"):
                for button in user_message_action_buttons(self._allow_undo):
                    yield button
        shown, collapsed = collapse_text(self._text, COLLAPSE_TRIGGER_CHARS, COLLAPSE_VIEW_CHARS)
        if self._text:
            if collapsed and not self._expanded:
                yield Static(shown, classes="neo-user-body")
                yield Button(t("expand to see more"), classes="neo-inline-btn neo-collapse-toggle")
            else:
                yield Static(self._text, classes="neo-user-body")
                if collapsed:
                    yield Button(t("show less"), classes="neo-inline-btn neo-collapse-toggle")
        if self._attachments:
            parts = []
            for chip in self._attachments:
                parts.append("%s %s" % (chip.get("label") or "", chip.get("name") or ""))
            yield Static("  ".join(parts), classes="neo-user-attachments")

    def border_color_at(self, x, y):
        """Return the perimeter color for cell ``(x, y)``, or None off the perimeter."""
        width = int(self.size.width)
        height = int(self.size.height)
        if width < 2 or height < 2:
            return None
        right = width - 1
        bottom = height - 1
        # Clockwise index: top edge, right edge, bottom edge (right to left), left edge.
        if y == 0:
            index = x
        elif x == right:
            index = right + y
        elif y == bottom:
            index = right + bottom + (right - x)
        elif x == 0:
            index = 2 * right + bottom + (bottom - y)
        else:
            return None
        perimeter = 2 * right + 2 * bottom
        phase = float(getattr(self.app, "user_border_phase", 0.0) or 0.0)
        stops = self.app.user_border_stops()
        return cyclic_gradient(index / perimeter - phase, stops)

    def render_line(self, y):
        """Draw row ``y`` of the rounded gradient perimeter; children paint over the inside."""
        width = int(self.size.width)
        height = int(self.size.height)
        base = self.rich_style
        if width < 2 or height < 2:
            return Strip([Segment(" " * width, base)], width)
        if y == 0:
            glyphs = "\u256d" + "\u2500" * (width - 2) + "\u256e"
        elif y == height - 1:
            glyphs = "\u2570" + "\u2500" * (width - 2) + "\u256f"
        else:
            glyphs = "\u2502" + " " * (width - 2) + "\u2502"
        segments = []
        for x, glyph in enumerate(glyphs):
            color = self.border_color_at(x, y)
            style = base if color is None else base + Style(color=color)
            segments.append(Segment(glyph, style))
        return Strip(Segment.simplify(segments), width)

    def on_button_pressed(self, event):
        """Handle Copy Msg, Edit, and Undo buttons."""
        if event.button.has_class("neo-copy-msg"):
            event.stop()
            copy = getattr(self.app, "copy_user_message", None)
            if callable(copy):
                copy(getattr(self, "segment_id", ""))
        elif event.button.has_class("neo-edit-msg"):
            event.stop()
            edit = getattr(self.app, "begin_edit", None)
            if callable(edit):
                edit(self.turn_id)
        elif event.button.has_class("neo-undo-msg"):
            event.stop()
            undo = getattr(self.app, "undo_from", None)
            if callable(undo):
                undo(self.turn_id)
        elif event.button.has_class("neo-collapse-toggle"):
            event.stop()
            self._expanded = not self._expanded
            noter = getattr(self.app, "note_collapse_open", None)
            if callable(noter):
                noter(getattr(self, "segment_id", ""), self._expanded)
            self.refresh(layout=True)
            body = list(self.query(".neo-user-body"))
            toggle = list(self.query(".neo-collapse-toggle"))
            shown, collapsed = collapse_text(self._text, COLLAPSE_TRIGGER_CHARS, COLLAPSE_VIEW_CHARS)
            if body:
                body[0].update(self._text if self._expanded or not collapsed else shown)
            if toggle:
                toggle[0].label = t("show less") if self._expanded else t("expand to see more")


# A closing "Next steps" line (heading marks and a colon allowed) and one list item.
# The heading in each language the interface speaks, with or without "optional".
_NEXT_STEPS_NAMES = (
    r"(?:optional\s+)?next\s+steps",
    r"(?:optionale\s+)?n\u00e4chste\s+schritte",
    r"pr\u00f3ximos\s+pasos(?:\s+opcionales)?",
    r"pr\u00f3ximos\s+passos(?:\s+opcionais)?",
    r"prochaines\s+\u00e9tapes(?:\s+facultatives)?",
    r"(?:\u53ef\u9009\u7684)?(?:\u540e\u7eed\u6b65\u9aa4|\u4e0b\u4e00\u6b65)",
    r"\u6b21\u306e\u30b9\u30c6\u30c3\u30d7(?:\s*[(\uff08]\u4efb\u610f[)\uff09])?",
)
_NEXT_STEPS_HEAD = re.compile(
    r"^\s*#*\s*\**\s*(?:%s)\s*\**\s*[:\uff1a]?\s*\**\s*$" % "|".join(_NEXT_STEPS_NAMES), re.IGNORECASE
)
_LIST_ITEM = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+(\S.*)$")


def split_trailing_next_steps(text):
    """Split a reply that ends in a written next-steps list into ``(body, steps)``.

    Models sometimes write the list into the reply when it should have been offered
    with ``suggest_next_steps``. Only a list at the very end counts: a ``Next steps``
    line followed by two to five bullet or numbered lines and nothing else. Anything
    else returns ``(text, [])`` unchanged.

    Example::

        >>> split_trailing_next_steps("Done.\n\nNext steps:\n- Run tests\n- Ship it")
        ('Done.', ['Run tests', 'Ship it'])
    """
    source = str(text or "")
    lines = source.rstrip().split("\n")
    steps = []
    index = len(lines) - 1
    while index >= 0:
        line = lines[index]
        item = _LIST_ITEM.match(line)
        if item:
            steps.append(item.group(1).replace("**", "").strip())
        elif line.strip():
            break
        index -= 1
    if not 2 <= len(steps) <= 5 or index < 0 or not _NEXT_STEPS_HEAD.match(lines[index]):
        return source, []
    steps.reverse()
    body = "\n".join(lines[:index]).rstrip()
    return body, steps


class ProseBlock(Vertical):
    """Agent prose block: bright text, streaming rail, Copy Msg, and the laser-etch edge.

    Text streams in through ``NeoMarkdown.feed`` (append-only; earlier blocks are never
    remounted). While motion is on, every new visible cell is stamped by the document's
    etch clock and ages through the gradient (background, primary, its own final color)
    over ``ETCH_SECONDS``. A timer ticks while anything is young or still being
    appended and stops, clearing every tint, once all has settled, so a finished reply
    is exactly the plain render. Text added before the block mounts (a restored
    session) never etches. Colors come from ``app.etch_colors()``, None when motion is off.
    """

    def __init__(self, turn_id=0, **kwargs):
        super().__init__(classes="neo-prose-wrap streaming", **kwargs)
        self.turn_id = turn_id
        self._buffer = ""
        self._stream = None
        self._mounted = False
        self._finished = False
        self._settled = False
        self._collapse_expanded = False
        # Set by ``set_text``: the widget still shows the older, longer source.
        self._rewritten = False
        self._etch_timer = None

    def compose(self):
        """Compose subtle always-visible actions and the Markdown body."""
        with Horizontal(classes="neo-msg-head"):
            yield Static("", classes="neo-time")
            with Horizontal(classes="neo-inline-actions"):
                yield Button(t("Copy Msg"), classes="neo-inline-btn neo-copy-prose")
        with Vertical(classes="neo-prose-blocks"):
            yield NeoMarkdown("", classes="neo-prose-md")

    def _markdown_blocks(self):
        """Return this reply's Markdown widgets, streaming or finished."""
        return list(self.query(NeoMarkdown))

    def on_mount(self):
        """Render any buffered markdown text on mount (without etching it)."""
        self._mounted = True
        if self._buffer:
            self._markdown_blocks()[0].feed(self._buffer)
        if self._finished:
            self.call_later(self._show_finished_blocks)
            self.call_later(self.apply_collapse)

    def append_delta(self, delta):
        """Append streamed text to the Markdown widget and etch its newest cells."""
        chunk = str(delta or "")
        self._buffer += chunk
        if not self._mounted or not chunk:
            return
        md = self._markdown_blocks()[0]
        # ``feed`` only queues (the append runs on the event loop), so the tick below
        # still counts the cells already on screen: it fixes the watermark there, every
        # cell the append is about to mount renders at t = 0 (never white first), and
        # the queued append keeps the etch alive until those cells are stamped.
        md.feed(chunk)
        colors = self._etch_colors()
        if colors is not None:
            md.etch_tick(colors)
            if self._etch_timer is None:
                self._etch_timer = self.set_interval(STREAM_TICK_SECONDS, self._paint_etch)

    def set_text(self, text):
        """Replace the reply's source. Call before ``finish``, which repaints it."""
        self._buffer = str(text or "")
        self._rewritten = True

    def finish(self):
        """Stop the streaming rail and show one Markdown widget per finished block.

        Streaming stays one document so the etch can append in place. After the reply
        is complete the settled text is split at Markdown block boundaries. Each block
        is its own widget, built from the same source the model stores.
        """
        self._finished = True
        self._settled = False
        self.remove_class("streaming")
        self.clear_etch()
        self.call_later(self._show_finished_blocks)
        split = getattr(self.app, "split_finished_prose", None)
        if callable(split):
            split(getattr(self, "segment_id", ""), self._buffer)
        self.call_later(self.apply_collapse)

    def apply_collapse(self):
        """Collapse a finished reply that is older than the last seven turns."""
        if not self._finished or not self.is_attached:
            return
        from hotfix_coder.neo_v7.tokens import COLLAPSE_RECENT_TURNS

        current = int(getattr(self.app, "_turn_counter", 0) or 0)
        recent = current - int(COLLAPSE_RECENT_TURNS) + 1
        if int(self.turn_id or 0) >= recent:
            if list(self.query(".neo-collapse-toggle")):
                self._show_full_prose()
            return
        shown, collapsed = collapse_text(self._buffer, COLLAPSE_TRIGGER_CHARS, COLLAPSE_VIEW_CHARS)
        if not collapsed:
            if list(self.query(".neo-collapse-toggle")):
                self._show_full_prose()
            return
        blocks = list(self.query(".neo-prose-blocks"))
        if not blocks:
            return
        host = blocks[0]
        host.remove_children()
        if self._collapse_expanded:
            host.mount(NeoMarkdown(self._buffer, classes="neo-prose-md"))
            host.mount(Button(t("show less"), classes="neo-inline-btn neo-collapse-toggle"))
        else:
            host.mount(NeoMarkdown(shown, classes="neo-prose-md"))
            host.mount(Button(t("expand to see more"), classes="neo-inline-btn neo-collapse-toggle"))

    def _show_full_prose(self):
        """Restore the finished Markdown blocks after a collapse no longer applies."""
        if not self._finished:
            return
        # Force the settled remount: a one-block reply would otherwise keep the
        # collapsed Markdown and the expand button.
        self._rewritten = True
        self.call_later(self._show_finished_blocks)

    def is_settled(self):
        """Return True when the finished blocks are mounted and the reply will not change.

        The transcript window asks before it releases a turn: recording the height of a
        reply that is still being split would leave its spacer wrong for the session.
        A block with no split to do is settled as soon as ``finish`` runs.
        """
        if not self._finished:
            return False
        if len(split_markdown_blocks(self._buffer)) <= 1:
            return True
        return bool(self._settled)

    def restore_finished(self, text):
        """Show ``text`` as an already finished reply, for a turn the window rebuilt.

        A rebuilt turn must not stream and must not etch, and it must not re-split the
        model: the segments it was built from are the split blocks already. This sets
        the buffer and the finished flag directly, so ``on_mount`` renders one Markdown
        widget per block from the joined text, exactly as the live turn did.
        """
        self._buffer = str(text or "")
        self._finished = True
        self._settled = False
        self.remove_class("streaming")
        self.clear_etch()
        if self._mounted:
            self.call_later(self._show_finished_blocks)
            self.call_later(self.apply_collapse)

    async def _show_finished_blocks(self):
        """Replace the streaming document with one settled Markdown widget per block."""
        if not self._mounted or not self.is_attached:
            return
        blocks = split_markdown_blocks(self._buffer)
        if len(blocks) <= 1 and not self._rewritten:
            self._settled = True
            return
        host = self.query_one(".neo-prose-blocks")
        current = self._markdown_blocks()
        if len(current) == len(blocks) and not self._rewritten:
            self._settled = True
            return
        # Wait out any append still in flight, then give the streaming widget the
        # first block and mount the rest beside it.
        md = current[0]
        while md.feeding():
            await md._drain_feed()
        await md.update(blocks[0] if blocks else "")
        self._rewritten = False
        for block in blocks[1:]:
            await host.mount(NeoMarkdown(block, classes="neo-prose-md"))
        self._settled = True
        self.apply_collapse()

    def _etch_colors(self):
        """Return ``(background, primary, text)`` from the app, or None (motion off)."""
        getter = getattr(self.app, "etch_colors", None)
        return getter() if callable(getter) else None

    def _paint_etch(self):
        """Advance the etch one tick; stop the timer once everything has settled."""
        colors = self._etch_colors()
        blocks = self._markdown_blocks()
        if not blocks:
            self.clear_etch()
            return
        md = blocks[0]
        if colors is None or not md.etch_tick(colors):
            self.clear_etch()

    def clear_etch(self):
        """Stop the etch timer and remove every tint now."""
        if self._etch_timer is not None:
            self._etch_timer.stop()
            self._etch_timer = None
        if self._mounted:
            for md in self._markdown_blocks():
                md.clear_etch()

    def plain_text(self):
        """Return the accumulated markdown prose."""
        return self._buffer

    def on_button_pressed(self, event):
        """Handle Copy Msg, or toggle a collapsed long reply."""
        if event.button.has_class("neo-copy-prose"):
            event.stop()
            copy = getattr(self.app, "copy_prose_segment", None)
            if callable(copy):
                copy(getattr(self, "segment_id", ""))
            return
        if event.button.has_class("neo-collapse-toggle"):
            event.stop()
            self._collapse_expanded = not self._collapse_expanded
            noter = getattr(self.app, "note_collapse_open", None)
            if callable(noter):
                noter(getattr(self, "segment_id", ""), self._collapse_expanded)
            self.apply_collapse()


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

    def __init__(self, palette_name="flame", frame_classes="", **kwargs):
        """Initialize an open (not yet closed) pipe frame."""
        classes = ("neo-pipe-frame " + str(frame_classes or "")).strip()
        super().__init__(classes=classes, **kwargs)
        self._palette_name = palette_name
        self._mounted = False
        self._pending = []
        self._pending_tail = None
        self._pipe_closed = False
        # A "live row" (the thinking pulse) always stays the last line of the body:
        # ``mount_block`` inserts new children above it.
        self._live_row = None

    def compose(self):
        """Compose the head label row, the body container, and the hidden tail row."""
        yield _PipeHead("", classes="neo-pipe-head")
        yield Vertical(classes="neo-pipe-body")
        yield Vertical(classes="neo-pipe-tail")

    def on_mount(self):
        """Attach buffered children, paint the head, and hide the tail until close."""
        self._mounted = True
        try:
            body = self.pipe_body()
        except NoMatches:
            # The frame was removed between mount and this message, which the transcript
            # window does when it releases a turn it had just restored. Nothing to attach.
            return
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
        """Mount ``widget`` at the end of the body, above the live row if one is shown.

        Widgets added before the frame mounts are buffered (in order) and attached in
        ``on_mount``.
        """
        live = self._live_row
        if not self._mounted:
            if live is not None and live in self._pending:
                self._pending.insert(self._pending.index(live), widget)
            else:
                self._pending.append(widget)
            return
        body = self.pipe_body()
        if live is not None and live.parent is body:
            body.mount(widget, before=live)
        else:
            body.mount(widget)

    def set_live_row(self, widget):
        """Show ``widget`` as the body's last line until ``clear_live_row`` (replaces any old one)."""
        self.clear_live_row()
        self.mount_block(widget)
        self._live_row = widget

    def clear_live_row(self):
        """Remove the live row, if any."""
        live = self._live_row
        self._live_row = None
        if live is None:
            return
        if live in self._pending:
            self._pending.remove(live)
        elif live.parent is not None:
            live.remove()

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

    def __init__(self, turn_id=0, palette_name="flame", **kwargs):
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
            line.append(turn_status_label(status), style=pal["ok"] if ok else pal["warn"])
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

    def __init__(self, group_id, label="", palette_name="flame", turn_id=0, **kwargs):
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
        count = len(self.lanes)
        running = sum(1 for lane in self.lanes if not lane.closed)
        clones = count and all(str(getattr(lane, "role", "") or "").lower() == "clone" for lane in self.lanes)
        if clones:
            line.append(clone_group_label(count, running), style="bold " + pal["muted"])
        else:
            line.append("Parallel", style="bold " + pal["muted"])
            if count:
                noun = "specialist" if count == 1 else "specialists"
                line.append(" %s %d %s" % (GLYPHS["dot"], count, noun), style=pal["faint"])
                progress = t("%(count)d running", count=running) if running else t("all done")
                line.append(" %s %s" % (GLYPHS["dot"], progress), style=pal["faint"])
            elif self._label:
                line.append(" %s %s" % (GLYPHS["dot"], self._label), style=pal["faint"])
        return line

    def add_lane(self, lane):
        """Mount ``lane`` inside the group and refresh the specialist count."""
        self.lanes.append(lane)
        self.mount_block(lane)
        self.paint_head()

    def render_line(self, y):
        """Skip the group gutter while a single clone is still solo."""
        if self.has_class("-solo"):
            width = int(self.size.width)
            return Strip([Segment(" " * width, self.rich_style)], width)
        return super().render_line(y)

    def finish_group(self):
        """Close the group pipe once every lane has reported back."""
        if self.has_class("-solo"):
            # A lone clone already shows its own receipt; the group stays quiet.
            self.close_pipe()
            return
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

    Head row: a one-cell status glyph (a spinner in the role color while running, a
    check in the ok color when done, a square in the warn color when it failed or was
    stopped), the role, the objective, and a seconds clock while running. Body: one row
    per tool call and a dim streamed text block for the specialist's own words. Tail
    row (once finished): ``summary  3s``. When folded, only the head and tail rows
    show, which still reads as one closed curve. The app's animation clock calls
    ``paint_head`` on running, on-screen lanes so the spinner turns.
    """

    def __init__(
        self,
        lane_id,
        role,
        label,
        depth=0,
        palette_name="flame",
        density="live",
        motion="full",
        turn_id=0,
        pending=False,
        **kwargs
    ):
        super().__init__(palette_name=palette_name, frame_classes="neo-lane", **kwargs)
        self.lane_id = lane_id
        self.role = role
        self.label = objective_label(label) or str(label or "")[:100]
        self.summary = "done"
        self.ok = True
        self.depth = int(depth)
        self.actions = 0
        self.elapsed = 0
        self.closed = False
        self.pending = bool(pending)
        self.turn_id = turn_id
        self._density = density
        self._motion = motion
        self._clock = None
        self._text_block = None
        self._text_buffer = ""
        # Live density keeps a running lane compact: only the current step shows
        # until the person opens the lane.
        self._steps_open = density == "expanded"
        # Each entry is ``{text, toolCallId, toolName, widget, spill}`` so a later
        # observation spill can find the command that produced it.
        self._steps = []

    def on_mount(self):
        """Attach buffered children, apply fold state, and start the live clock."""
        super().on_mount()
        self.set_folded(self.closed if self._density == "live" else self._density == "folded")
        self._apply_step_visibility()
        if not self.pending:
            self._clock = self.set_interval(1.0, self._tick_clock)
        register = getattr(self.app, "register_animated", None)
        if callable(register) and not self.closed:
            register(self)

    def on_unmount(self):
        """Stop the lane clock from tracking a card that left the tree."""
        unregister = getattr(self.app, "unregister_animated", None)
        if callable(unregister):
            unregister(self)

    def pipe_color(self):
        """Each lane uses its role color."""
        return role_color(self.role)

    def status(self):
        """Return ``pending``, ``running``, ``ok``, or ``failed`` for the status glyph."""
        if self.pending and not self.closed:
            return "pending"
        if not self.closed:
            return "running"
        return "ok" if self.ok else "failed"

    def mark_started(self):
        """Leave the pending state once the harness reports that the lane started."""
        self.pending = False
        if self._mounted and self._clock is None and not self.closed:
            self._clock = self.set_interval(1.0, self._tick_clock)
        self.paint_head()

    def head_text(self):
        """Return ``<status glyph> Role  objective`` plus the seconds clock while running."""
        pal = get_palette(self._palette_name)
        rc = role_color(self.role)
        status = self.status()
        glyph_color = {"running": rc, "ok": pal["ok"], "pending": pal["muted"]}.get(status, pal["warn"])
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append(status_glyph(status, motion=self._motion) + " ", style=glyph_color)
        role_name = "Clone" if str(self.role or "").strip().lower() == "clone" else self.role.capitalize()
        line.append(role_name, style="bold " + rc)
        if self.label:
            line.append("  " + self.label, style=pal["body"] if self.closed else pal["paper"])
        if not self.closed:
            line.append("  %ds" % self.elapsed, style=pal["faint"])
        return line

    def _tick_clock(self):
        """Increment the live clock while the specialist is still running."""
        if self.closed:
            return
        self.elapsed += 1
        self.paint_head()

    def add_step(self, text):
        """Append one tool-call row; later specialist text starts a fresh text block.

        ``text`` may be a plain string (live steps and older traces) or a dict
        with ``text``, ``toolCallId``, ``toolName``, and an optional ``spill``.
        A step that already carries a spill is drawn as an expandable row so a
        resumed session restores the line count and the preview.
        """
        self.actions += 1
        self._text_block = None
        self._text_buffer = ""
        record = _lane_step_record(text)
        widget = _lane_step_widget(record, self.role, self._palette_name)
        record["widget"] = widget
        self._steps.append(record)
        self.mount_block(widget)
        self._apply_step_visibility()

    def attach_spill(self, spill, tool_call_id="", tool_name=""):
        """Attach a spilled observation to the matching command row.

        Prefer ``tool_call_id`` when the event named one. Older traces without
        that id attach to the latest step whose text starts with ``tool_name``.
        Returns the updated step record, or ``None`` when no step can take it.
        """
        step = self._match_step(tool_call_id, tool_name)
        if step is None:
            return None
        step["spill"] = dict(spill or {})
        old = step.get("widget")
        new = _lane_step_widget(step, self.role, self._palette_name)
        step["widget"] = new
        if old is not None and old.parent is not None:
            old.parent.mount(new, after=old)
            old.remove()
        elif old is not None and old in self._pending:
            self._pending[self._pending.index(old)] = new
        else:
            self.mount_block(new)
        return step

    def _match_step(self, tool_call_id, tool_name):
        """Return the latest step that belongs to this tool call, or ``None``."""
        wanted_id = str(tool_call_id or "")
        if wanted_id:
            for step in reversed(self._steps):
                if str(step.get("toolCallId") or "") == wanted_id:
                    return step
        prefix = str(tool_name or "").strip()
        if prefix:
            for step in reversed(self._steps):
                text = str(step.get("text") or "")
                if text == prefix or text.startswith(prefix + " ") or text.startswith("FAIL " + prefix):
                    return step
        return None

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

    def finish_lane(self, summary=None, duration=None, actions=None, ok=True):
        """Mark the lane complete (``ok`` False for failed or stopped), draw the tail row,
        and fold unless ``expanded``.

        Named ``finish_lane`` (not ``close``) because ``close`` would shadow Textual's
        ``MessagePump.close`` and hang app shutdown.
        """
        if self._clock is not None:
            self._clock.stop()
            self._clock = None
        self.closed = True
        unregister = getattr(self.app, "unregister_animated", None)
        if callable(unregister):
            unregister(self)
        self.ok = bool(ok)
        if summary:
            self.summary = str(summary)
        if duration is not None:
            self.elapsed = int(duration)
        if actions is not None:
            self.actions = int(actions)
        pal = get_palette(self._palette_name)
        # The head row carries the status glyph, so the tail is just the outcome.
        tail = Text(no_wrap=True, overflow="ellipsis")
        tail.append(self.summary, style=pal["body"])
        tail.append("  %ds" % self.elapsed, style=pal["faint"])
        self.set_tail_text(tail)
        self.close_pipe()
        if self._density != "expanded":
            self.set_folded(True)
        self.pending = False
        self.paint_head()
        group = self.parent
        while group is not None and not isinstance(group, DelegationGroup):
            group = group.parent
        if group is not None:
            group.paint_head()

    def toggle_fold(self):
        """Open or close this lane.

        A running live lane starts compact, so the first click shows every step.
        A finished lane toggles between the head-and-receipt fold and the full body.
        """
        if not self._mounted:
            return
        if not self.closed and self._density == "live":
            self._steps_open = not self._steps_open
            self._apply_step_visibility()
            note = getattr(self.app, "note_segment_expanded", None)
            if callable(note):
                note(getattr(self, "segment_id", ""), self._steps_open)
            return
        self.set_folded(self.pipe_body().display)

    def set_folded(self, folded):
        """Collapse or expand the lane body (head and tail rows always stay)."""
        if not self._mounted:
            return
        self.pipe_body().display = not folded
        if not folded:
            self._steps_open = True
            self._apply_step_visibility()
        note = getattr(self.app, "note_segment_expanded", None)
        if callable(note):
            note(getattr(self, "segment_id", ""), not folded)

    def _apply_step_visibility(self):
        """Show every step when the lane is open, otherwise only the current step."""
        if not self._mounted:
            return
        show_all = self._steps_open or self._density == "expanded" or self.closed
        last = len(self._steps) - 1
        for index, record in enumerate(self._steps):
            widget = record.get("widget")
            if widget is None:
                continue
            widget.display = bool(show_all or index == last)

    def set_density(self, density, palette_name):
        """Update display density and palette."""
        self._density = density
        self.restyle(palette_name)
        if density == "folded":
            self.set_folded(True)
        elif density == "expanded":
            self._steps_open = True
            self.set_folded(False)
        else:
            self._steps_open = False
            self.set_folded(self.closed)
            self._apply_step_visibility()


class DiffCard(Vertical):
    """Rounded diff card that streams lines incrementally with tinted bands.

    Each hunk line is a plain string such as ``"+ new"`` or ``"- old"`` (see
    ``syntax.diff_content`` for the shared contract).
    """

    def __init__(self, path, added, removed, hunks=None, palette_name="flame", turn_id=0, **kwargs):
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

    def append_line(self, line):
        """Append one streamed diff line string such as ``"+ new"``."""
        self.hunks.append(line)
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
        self.query_one(".neo-diff-lines", Static).update(diff_content(shown, self.path))
        more_btn = self.query_one(".neo-diff-more", Button)
        if len(self.hunks) > 8:
            more_btn.display = True
            more_btn.label = t("Show less") if self._expanded else t("Show %(count)d more lines", count=len(self.hunks) - 8)
        else:
            more_btn.display = False

    def on_button_pressed(self, event):
        """Expand hidden lines or open the Review modal."""
        if event.button.has_class("neo-diff-more"):
            event.stop()
            self._expanded = not self._expanded
            note = getattr(self.app, "note_segment_expanded", None)
            if callable(note):
                note(getattr(self, "segment_id", ""), self._expanded)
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
        """Compose language header, top-right Copy Snip button, and syntax body."""
        with Horizontal(classes="neo-code-head"):
            # The 1fr language label pushes Copy Snip to the card's top-right corner.
            yield Static(self.lang, classes="neo-code-lang")
            yield Button(t("Copy Snip"), classes="neo-inline-btn neo-code-copy")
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
        """Render the accumulated code with the active theme's colors."""
        body = self.query_one(".neo-code-body", Static)
        body.update(code_content(self.code or " ", self.lang))

    def on_button_pressed(self, event):
        """Copy the code block text."""
        if event.button.has_class("neo-code-copy"):
            event.stop()
            self.app.copy_text_with_toast(self.code, "Snippet copied")


class QuestionCard(Vertical):
    """Rounded multiple-choice question card backed by keyboard-navigable ``OptionList``."""

    def __init__(self, prompt, options, on_answer, turn_id=0, answer_with_id=False, secret=False, secret_name="", **kwargs):
        super().__init__(classes="neo-question-card", **kwargs)
        # ``secret`` is a key prompt: one masked field and nothing to choose from.
        self._secret = bool(secret)
        self._secret_name = str(secret_name or "")
        self._prompt = prompt
        self._answer_with_id = bool(answer_with_id)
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
        """Compose the prompt, an ``OptionList`` when there are options, and the text field."""
        yield Static(self._prompt, classes="neo-question-prompt")
        if self._options:
            yield OptionList(classes="neo-question-list")
        if self._secret:
            placeholder = t("Paste the key and press Enter")
        elif self._options:
            placeholder = t("Or type a custom answer and press Enter...")
        else:
            placeholder = t("Type your answer and press Enter")
        yield NeoInput(placeholder=placeholder, password=self._secret, classes="neo-question-custom")
        if self._secret:
            # Skip never types into the masked field. Get a key opens the
            # service's own page when the registry knows this secret name.
            # These are yielded as siblings so compose() stays usable without
            # an active Textual app, the same way the masked field is.
            yield Button(t("Skip"), id="neo-key-skip", classes="rail-mini-btn neo-question-action")
            entry = secret_service_entry(self._secret_name)
            if entry and entry.get("key_url"):
                yield Button(t("Get a key"), id="neo-key-get", classes="onb-link-btn neo-question-action")

    def on_mount(self):
        """Fill and focus the option list, or focus the field when there is none."""
        if not self._options:
            self.query_one(NeoInput).focus()
            return
        olist = self.query_one(OptionList)
        for opt in self._options:
            olist.add_option(Option(opt["label"], id=opt["id"]))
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
                chosen = self._options[idx]
                self._finish_with(chosen["id"] if self._answer_with_id else chosen["label"])

    def on_option_list_option_selected(self, event):
        """Submit the chosen option."""
        if self._answered:
            return
        event.stop()
        opt = next((o for o in self._options if o["id"] == event.option.id), None)
        if opt and self._answer_with_id:
            self._finish_with(opt["id"])
        else:
            self._finish_with(opt["label"] if opt else str(event.option.id))

    def on_input_submitted(self, event):
        """Submit a custom answer from the text input."""
        if self._answered:
            return
        text = event.value.strip()
        if text:
            event.stop()
            self._finish_with(text)

    def on_button_pressed(self, event):
        """Skip a key card, or open the service's key page."""
        if not self._secret or self._answered:
            return
        bid = event.button.id or ""
        if bid == "neo-key-skip":
            event.stop()
            # Same path as typing a normal message while the card is open.
            # The masked field never sees this sentence.
            self.close()
            send = getattr(self.app, "_send_from_composer", None)
            if callable(send):
                send("Continue without that key.")
            return
        if bid == "neo-key-get":
            event.stop()
            entry = secret_service_entry(self._secret_name)
            url = str((entry or {}).get("key_url") or "")
            opener = getattr(self.app, "open_url", None)
            if url and callable(opener):
                opener(url)

    def _finish_with(self, answer):
        """Disable inputs and notify the app so the scenario continues."""
        self.close()
        if callable(self._on_answer):
            self._on_answer(answer)

    def close(self):
        """Stop taking answers (one was given, or a typed message replaced the question)."""
        self._answered = True
        for olist in self.query(OptionList):
            olist.disabled = True
        for inp in self.query(".neo-question-custom"):
            if self._secret:
                inp.value = ""
            inp.disabled = True
        for button in self.query(".neo-question-action"):
            button.disabled = True


class ModeSwitchCard(Vertical):
    """One-sentence mode offer with two buttons and no text field.

    Enter or 1 switches. Esc or 2 stays. A new message typed in the composer
    also counts as staying; the app answers the card before sending that message.
    The click sends the choice id (``switch`` or ``stay``), not the drawn label.
    """

    can_focus = True

    def __init__(self, prompt, switch_label, stay_label, on_answer, turn_id=0, **kwargs):
        super().__init__(classes="neo-mode-switch-card", **kwargs)
        self._prompt = prompt
        self._switch_label = switch_label
        self._stay_label = stay_label
        self._on_answer = on_answer
        self.turn_id = turn_id
        self._answered = False

    def compose(self):
        """Compose the sentence and the two buttons."""
        yield Static(self._prompt, classes="neo-question-prompt")
        with Horizontal(classes="neo-mode-switch-actions"):
            yield Button(self._switch_label, id="mode-switch-yes", classes="neo-mode-switch-yes")
            yield Button(self._stay_label, id="mode-switch-no", classes="neo-mode-switch-no")

    def on_mount(self):
        """Focus the switch button so Enter accepts."""
        self.query_one("#mode-switch-yes", Button).focus()

    def on_key(self, event):
        """1 switches, 2 stays, Enter switches, Esc stays."""
        if self._answered:
            return
        if event.key in ("1", "enter"):
            event.stop()
            self.answer("switch")
        elif event.key in ("2", "escape"):
            event.stop()
            self.answer("stay")

    def on_button_pressed(self, event):
        """Switch or stay from the matching button."""
        event.stop()
        if event.button.id == "mode-switch-yes":
            self.answer("switch")
        elif event.button.id == "mode-switch-no":
            self.answer("stay")

    def answer(self, choice_id):
        """Disable the buttons and report ``switch`` or ``stay`` once."""
        if self._answered:
            return
        self._answered = True
        for button in self.query(Button):
            button.disabled = True
        if callable(self._on_answer):
            self._on_answer(choice_id)


def turn_status_label(status):
    """Return the translated footer word for a turn status.

    The English status stays the stored value. Only the painted word changes.
    """
    word = str(status or "Done")
    labels = {
        "Done": t("Done"),
        "Stopped": t("Stopped"),
        "Interrupted": t("Interrupted"),
        "Error": t("Error"),
        "Restored": t("Restored"),
    }
    return labels.get(word, word)


class FileLinksLine(Horizontal):
    """One quiet line of file names above a turn footer. Each name reveals that file."""

    def __init__(self, files, cwd=".", **kwargs):
        super().__init__(classes="neo-file-links", **kwargs)
        self._files = [str(path) for path in (files or []) if str(path or "").strip()]
        self._cwd = str(cwd or ".")

    def compose(self):
        """Compose the Files label and one link per changed file."""
        yield Static(t("Files:"), classes="neo-file-links-label")
        for path in self._files:
            name = os.path.basename(path.rstrip("/\\")) or path
            button = Button(name, classes="neo-footer-link neo-file-link")
            button.tooltip = full_file_path(path, self._cwd)
            button._file_path = path
            yield button

    def on_button_pressed(self, event):
        """Reveal the clicked file in the system file manager."""
        button = event.button
        if not button.has_class("neo-file-link"):
            return
        event.stop()
        reveal = getattr(self.app, "reveal_file", None)
        if callable(reveal):
            reveal(getattr(button, "_file_path", "") or "")


class TurnFooter(Horizontal):
    """One-row, subdued turn summary that doubles as the strategist pipe's tail row.

    Left: status glyph, status and duration, turn cost, and session cost. Right:
    ``Trace: abcd...`` (copies the full id), ``Copy Msg``
    (copies the agent's reply), and, when ``allow_fork`` (a live engine), the fork icon
    that opens the conversation through this exchange in a new terminal window
    (``app.fork_from``). Mounted via ``TurnPipe.close_turn`` so the rounded bottom
    corner of the pipe sits on this exact row.
    """

    def __init__(
        self,
        status,
        duration,
        turn_cost,
        session_cost,
        trace_id,
        ok=True,
        palette_name="flame",
        turn_id=0,
        allow_fork=False,
        turn_cost_known=True,
        session_cost_known=True,
        checkpoint_id="",
        files=None,
        **kwargs
    ):
        super().__init__(classes="neo-turn-footer", **kwargs)
        # Set when this turn changed files, so they can be put back.
        self._checkpoint_id = str(checkpoint_id or "")
        self._files = list(files or [])
        self._allow_fork = bool(allow_fork)
        self._status = status
        self._duration = int(duration)
        self._turn_cost = float(turn_cost)
        self._session_cost = float(session_cost)
        self._turn_cost_known = bool(turn_cost_known)
        self._session_cost_known = bool(session_cost_known)
        self._trace_id = trace_id
        self._ok = bool(ok)
        self._palette_name = palette_name
        self.turn_id = turn_id

    def compose(self):
        """Compose meta text, a spacer, Trace, Copy Msg, and the fork icon."""
        yield Static("", classes="neo-footer-meta")
        yield Static("", classes="neo-footer-spacer")
        if self._trace_id:
            yield Button("Trace: " + self._trace_id[:4] + "...", classes="neo-footer-trace")
        yield Button(t("Copy Msg"), classes="neo-footer-link neo-rec-copy")
        if self._checkpoint_id:
            yield Button(restore_button_label(self._files), classes="neo-footer-link neo-footer-restore")
        if self._allow_fork:
            fork = Button(GLYPHS["fork"], classes="neo-footer-link neo-footer-fork")
            fork.tooltip = t("Fork chat from here")
            yield fork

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
        meta.append("%s %ds" % (turn_status_label(self._status), self._duration), style=pal["muted"])
        if self._turn_cost_known:
            meta.append(dot + "$%.4f" % self._turn_cost, style=pal["faint"])
        if self._session_cost_known:
            meta.append(dot + t("Session") + " $%.4f" % self._session_cost, style=pal["faint"])
        meta.append(dot, style=pal["faint"])
        for m in self.query(".neo-footer-meta"):
            m.update(meta)

    def on_button_pressed(self, event):
        """Handle trace copy, reply copy, and fork."""
        btn = event.button
        if btn.has_class("neo-footer-trace"):
            event.stop()
            self.app.copy_text_with_toast(self._trace_id, t("Trace %(id)s copied", id=self._trace_id[:8]))
        elif btn.has_class("neo-rec-copy"):
            event.stop()
            self.app.copy_turn_reply(self.turn_id)
        elif btn.has_class("neo-footer-restore"):
            event.stop()
            self.app.restore_files_dialog(self._checkpoint_id)
        elif btn.has_class("neo-footer-fork"):
            event.stop()
            self.app.fork_from(self.turn_id)


class LaunchOfferCard(Vertical):
    """The command that opens a custom version Hotfix just made, with Copy and Open buttons."""

    def __init__(self, command, turn_id=0, **kwargs):
        super().__init__(classes="neo-question-card neo-launch-card", **kwargs)
        self._command = str(command or "")
        self.turn_id = turn_id

    def compose(self):
        """Compose the sentence, the command, and the two buttons."""
        yield Static(t("Your custom version is ready. Open it with:"), classes="neo-question-prompt")
        yield Static(Text(self._command), classes="neo-question-prompt neo-launch-command")
        with Horizontal(classes="neo-mode-switch-actions"):
            yield Button(t("Copy command"), classes="neo-mode-switch-yes neo-launch-copy")
            yield Button(t("Open in new window"), classes="neo-mode-switch-no neo-launch-open")

    def on_button_pressed(self, event):
        """Copy the command or open it in a new terminal window."""
        event.stop()
        if event.button.has_class("neo-launch-copy"):
            self.app.copy_text_with_toast(self._command, t("Copied"))
        else:
            self.app.open_launch_command(self._command)


class NextStepChips(Vertical):
    """Clickable next-step chips shown under a finished turn (new in Neo V7).

    The harness tool ``suggest_next_steps`` emits ``hotfix_next_steps {steps}`` during a
    turn; the app holds the steps until ``turn_end`` and mounts this row right below the
    closed turn pipe. Clicking a chip sends its label as the person's next message
    through ``on_pick``. The app removes the row when the next message starts or on Undo,
    so ignored suggestions simply disappear ("silence means drop it" from the identity
    layer's ``SOUL.md``).

    Each step is one full-width bulleted row under a muted ``Optional Next Steps:`` line,
    left-aligned with the reply text. A label that does not fit the row is shown
    truncated with ``...``; the click still sends the full original text.
    """

    def __init__(self, steps, on_pick, turn_id=0, **kwargs):
        super().__init__(classes="neo-next-steps", **kwargs)
        self._steps = list(steps or [])
        self._on_pick = on_pick
        self._drawn_width = None
        self._picked = False
        self.turn_id = turn_id

    def on_mount(self):
        """Draw one row per step for the current width."""
        self._layout_rows()

    def on_resize(self):
        """Redraw truncated labels when the stage width changes."""
        self._layout_rows()

    def _step_label(self, step):
        """Return the chip label from a string step or a ``{label, mode}`` step."""
        if isinstance(step, dict):
            return str(step.get("label") or "")
        return str(step)

    def _visible_label(self, step, width):
        """Return the on-screen chip text: bolt or bullet, then the label or a ``...`` cut.

        ``width`` is the row's cell count. The full step is what a click sends;
        this string is only what the person sees. A direct app action keeps its
        bolt even when the visible label is not one of the exact fallback phrases.
        """
        action, _arg = next_step_action(step)
        label = self._step_label(step)
        prefix = (GLYPHS["bolt"] + " ") if action else (GLYPHS["bullet_done"] + " ")
        room = int(width) - cell_len(prefix)
        if room < 1:
            room = 1
        if cell_len(label) <= room:
            return prefix + label
        # Keep as many cells of the label as fit beside the ellipsis.
        ellipsis = "..."
        keep = room - cell_len(ellipsis)
        if keep < 1:
            return prefix + ellipsis[:room]
        clipped = ""
        used = 0
        for char in label:
            next_used = used + cell_len(char)
            if next_used > keep:
                break
            clipped += char
            used = next_used
        return prefix + clipped + ellipsis

    def _layout_rows(self):
        """Rebuild the header and one full-width button per step when the width changes.

        With no steps nothing is mounted, so neither the header nor a row is drawn.
        """
        if not self.is_attached or not self._steps:
            return
        # A Button keeps one blank cell on each side of its label, so the label has two
        # cells less than the row.
        available = max(int(self.content_size.width or self.size.width or 80) - 2, 1)
        if available == self._drawn_width and list(self.children):
            return
        self._drawn_width = available
        self.remove_children()
        # ``localized`` tags the header so a language switch relabels it in place.
        self.mount(localized(Static("", classes="neo-next-steps-head"), "Optional Next Steps:"))
        for idx, step in enumerate(self._steps):
            label = self._visible_label(step, available)
            self.mount(Button(label, name="next-%d" % idx, classes="neo-next-step"))

    def on_button_pressed(self, event):
        """Send the clicked step once; later clicks are ignored."""
        name = str(event.button.name or "")
        if not name.startswith("next-"):
            return
        event.stop()
        if self._picked:
            return
        self._picked = True
        step = self._steps[int(name[len("next-"):])]
        if callable(self._on_pick):
            self._on_pick(step)


def read_spill_preview(path, limit=40):
    """Return the first ``limit`` lines of a spilled observation file.

    A missing or unreadable path returns an empty string so the preview can
    still open and Copy Text can report the miss.
    """
    target = str(path or "")
    if not target or not os.path.isfile(target):
        return ""
    lines = []
    try:
        with open(target, "r", encoding="utf-8", errors="replace") as handle:
            for index, line in enumerate(handle):
                if index >= int(limit or 40):
                    break
                lines.append(line.rstrip("\n"))
    except OSError:
        return ""
    return "\n".join(lines)


def read_spill_text(path):
    """Return the full spilled file text, or an empty string when unreadable."""
    target = str(path or "")
    if not target or not os.path.isfile(target):
        return ""
    try:
        with open(target, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def spill_size_label(line_count):
    """Return the short size suffix drawn on a command row, for example ``393 lines``."""
    try:
        count = int(line_count or 0)
    except (TypeError, ValueError):
        count = 0
    return t("%(count)d lines", count=count)


def _lane_step_record(text):
    """Normalize a lane step argument into a mutable record dict."""
    if isinstance(text, dict):
        record = {
            "text": str(text.get("text") or ""),
            "toolCallId": str(text.get("toolCallId") or ""),
            "toolName": str(text.get("toolName") or ""),
            "spill": dict(text.get("spill") or {}) if text.get("spill") else None,
            "widget": None,
        }
        return record
    return {
        "text": str(text or ""),
        "toolCallId": "",
        "toolName": "",
        "spill": None,
        "widget": None,
    }


def _lane_step_line(text, role, palette_name, spill=None):
    """Paint one muted lane-step line, adding the spill size when present."""
    pal = get_palette(palette_name)
    line = Text(no_wrap=True, overflow="ellipsis")
    line.append(GLYPHS["dot"] + " ", style=role_color(role))
    line.append(str(text or ""), style=pal["muted"])
    if spill:
        line.append("  " + spill_size_label(spill.get("line_count")), style=pal["faint"])
    return line


def _lane_step_widget(record, role, palette_name):
    """Build the widget for one lane step: a plain line, or an expandable spill row."""
    spill = record.get("spill")
    if spill:
        return LaneSpillStep(
            record.get("text") or "",
            spill,
            role=role,
            palette_name=palette_name,
        )
    return Static(
        _lane_step_line(record.get("text") or "", role, palette_name),
        classes="neo-lane-step",
    )


class SpillPreview(Vertical):
    """First 40 lines of a spilled command result, plus Copy Text for the full file."""

    def __init__(self, path, **kwargs):
        """Remember the saved file; the body is filled on mount."""
        super().__init__(classes="neo-spill-preview", **kwargs)
        self._path = str(path or "")

    def compose(self):
        """Compose the preview body and the Copy Text action."""
        preview = read_spill_preview(self._path, limit=40)
        if not preview and not os.path.isfile(self._path):
            preview = t("Saved output is no longer on disk.")
        with Horizontal(classes="neo-msg-head neo-quiet"):
            yield Static(t("Output"), classes="neo-time")
            yield Button(t("Copy Text"), classes="neo-inline-btn neo-copy-spill")
        yield Static(preview, classes="neo-spill-preview-body")

    def on_button_pressed(self, event):
        """Copy the full saved file, not just the 40-line preview."""
        if event.button.has_class("neo-copy-spill"):
            event.stop()
            self.app.copy_text_with_toast(read_spill_text(self._path), t("Output copied"))


class LaneSpillStep(Vertical):
    """One specialist command whose long output spilled; click opens the preview.

    The collapsed row stays one line: the command text plus the line count.
    Clicking the head opens the first 40 lines under it. Clicking again closes it.
    """

    def __init__(self, text, spill, role="builder", palette_name="flame", **kwargs):
        """Store the command text and the spill metadata used by the preview."""
        super().__init__(classes="neo-lane-spill", **kwargs)
        self._text = str(text or "")
        self._spill = dict(spill or {})
        self._role = role
        self._palette_name = palette_name
        self._open = False

    def compose(self):
        """Compose the one-line head; the preview mounts on the first click."""
        yield Static(
            _lane_step_line(self._text, self._role, self._palette_name, spill=self._spill),
            classes="neo-lane-step neo-lane-spill-head",
        )

    def on_click(self, event):
        """Toggle the preview under this command."""
        if isinstance(event.widget, Button):
            return
        event.stop()
        self.toggle()

    def toggle(self):
        """Open or close the preview under the command line."""
        existing = list(self.query(SpillPreview))
        if existing:
            existing[0].remove()
            self._open = False
            return
        self.mount(SpillPreview(self._spill.get("path") or ""))
        self._open = True


class _WorkHead(Static):
    """Clickable summary row of a ``WorkGroup``."""

    def on_click(self, event):
        """Toggle the owning work group."""
        event.stop()
        toggle = getattr(self.parent, "toggle", None)
        if callable(toggle):
            toggle()


class WorkGroup(Vertical):
    """One live stretch of hop-0 thoughts and tools inside a strategist turn.

    While the stretch is running, every child row stays visible so each command
    can be watched. After the agent sends user-facing text, a stretch of two or
    more rows folds to one summary line. Clicking that line expands the rows
    again; each thought stays independently expandable. A singleton stretch
    never grows a header, because the one row is already the smallest view.
    """

    def __init__(self, palette_name="flame", turn_id=0, expanded=True, **kwargs):
        """Start expanded so a live stretch shows every command as it happens."""
        super().__init__(classes="neo-work-group", **kwargs)
        self._palette_name = palette_name
        self.turn_id = turn_id
        self._expanded = bool(expanded)
        self._user_set = False
        self._rows = []
        self._pending = []
        self._mounted = False

    def compose(self):
        """Compose the summary header and the body that holds the live rows."""
        yield _WorkHead("", classes="neo-work-head neo-quiet")
        yield Vertical(classes="neo-work-body")

    def on_mount(self):
        """Attach any rows that arrived before the group was mounted."""
        self._mounted = True
        body = self.query_one(".neo-work-body", Vertical)
        for widget in self._pending:
            body.mount(widget)
        self._pending = []
        self._sync()

    def add_row(self, widget, row):
        """Mount ``widget`` as the next live row and remember ``row`` for the summary.

        ``row`` is a dict with ``kind`` (``thought`` or ``tool``) and optional
        ``error``. The group stays expanded while the stretch is live.
        """
        self._rows.append(dict(row or {}))
        if self._mounted:
            self.query_one(".neo-work-body", Vertical).mount(widget)
        else:
            self._pending.append(widget)
        self._sync()
        return widget

    def update_last_tool(self, summary="", ok=True):
        """Refresh the last tool row's error state after the tool reports back."""
        for row in reversed(self._rows):
            if row.get("kind") == "tool":
                row["error"] = "" if ok else str(summary or "failed")
                break
        self._sync()

    def row_count(self):
        """Return how many thought and tool rows this stretch holds."""
        return len(self._rows)

    def toggle(self):
        """Expand or collapse because the person clicked the summary."""
        if not should_collapse_work(self.row_count()):
            return
        self._user_set = True
        self._expanded = not self._expanded
        note = getattr(self.app, "note_segment_expanded", None)
        if callable(note):
            note(getattr(self, "segment_id", ""), self._expanded)
        self._sync()

    def auto_collapse(self):
        """Fold a finished stretch unless the person already chose a fold state."""
        if self._user_set:
            self._sync()
            return
        if should_collapse_work(self.row_count()):
            self._expanded = False
        self._sync()

    def set_expanded(self, expanded, user_set=False):
        """Restore fold state from the transcript model."""
        self._expanded = bool(expanded)
        self._user_set = bool(user_set)
        self._sync()

    def restyle(self, palette_name):
        """Repaint the summary for ``palette_name``."""
        self._palette_name = palette_name
        self._sync()

    def _sync(self):
        """Show or hide the header and body for the current row count and fold."""
        if not self._mounted:
            return
        foldable = should_collapse_work(self.row_count())
        head = self.query_one(".neo-work-head", _WorkHead)
        body = self.query_one(".neo-work-body", Vertical)
        head.display = foldable
        if not foldable:
            body.display = True
            body.remove_class("collapsed")
            return
        pal = get_palette(self._palette_name)
        glyph = GLYPHS["caret"] if self._expanded else GLYPHS["chevron"]
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append(glyph + " ", style=pal["muted"])
        line.append(work_group_summary(self._rows), style=pal["muted"])
        head.update(line)
        if self._expanded:
            body.display = True
            body.remove_class("collapsed")
        else:
            body.display = False
            body.add_class("collapsed")


class ToolRow(Static):
    """Single-line top-level tool execution indicator that updates on completion."""

    def __init__(self, tool_id, name, detail="", palette_name="flame", motion="full", **kwargs):
        super().__init__("", classes="neo-tool-row neo-quiet", **kwargs)
        self.tool_id = tool_id
        self._motion = motion
        self._name = str(name or "tool")
        self._detail = str(detail or "")
        self._palette_name = palette_name
        self._status = "running"
        self._summary = ""
        self._spill = None
        self._preview = None

    def on_mount(self):
        """Render initial running state and join the animation registry."""
        self._paint()
        register = getattr(self.app, "register_animated", None)
        if callable(register):
            register(self)

    def on_unmount(self):
        """Leave the animation registry when the row is removed."""
        unregister = getattr(self.app, "unregister_animated", None)
        if callable(unregister):
            unregister(self)

    def running(self):
        """Return True while the tool has not reported back (its spinner is turning)."""
        return self._status == "running"

    def refresh_spinner(self):
        """Repaint for the current spinner frame (called by the app's animation clock)."""
        self._paint()

    def finish(self, summary="", ok=True):
        """Mark tool execution finished with optional summary."""
        self._status = "ok" if ok else "err"
        self._summary = str(summary or "")
        self._paint()
        unregister = getattr(self.app, "unregister_animated", None)
        if callable(unregister):
            unregister(self)

    def _paint(self):
        """Draw the tool line with glyph, name, and detail or summary."""
        pal = get_palette(self._palette_name)
        line = Text(no_wrap=True, overflow="ellipsis")
        glyph_color = {"running": pal["heat"][2], "ok": pal["ok"]}.get(self._status, pal["error"])
        line.append(status_glyph(self._status, motion=self._motion) + " ", style=glyph_color)
        line.append(self._name, style="bold " + pal["body"])
        if self._detail:
            line.append("  " + self._detail, style=pal["muted"])
        if self._summary and self._status != "running":
            line.append("  " + GLYPHS["dot"] + "  " + self._summary, style=pal["faint"])
        if self._spill:
            line.append("  " + spill_size_label(self._spill.get("line_count")), style=pal["faint"])
        self.update(line)

    def attach_spill(self, spill):
        """Remember a spilled observation and add its line count to this row."""
        self._spill = dict(spill or {})
        self._paint()

    def on_click(self):
        """Open or close the spilled-output preview under this row."""
        if not self._spill:
            return
        parent = self.parent
        if parent is None:
            return
        if self._preview is not None and self._preview.parent is parent:
            self._preview.remove()
            self._preview = None
            return
        preview = SpillPreview(self._spill.get("path") or "")
        parent.mount(preview, after=self)
        self._preview = preview


class NoticeLine(Static):
    """Subtle system notice for slash commands, queueing, and status messages."""

    def __init__(self, text, **kwargs):
        super().__init__(str(text or ""), classes="neo-notice-line neo-quiet", **kwargs)


class SteerCard(Vertical):
    """A message the person sent while the turn was running, its delivery status, and the reply.

    Lives inside the running ``TurnPipe`` (above the live row), so a steer reads as part
    of the turn it changes rather than as a new turn. Layout:

        Steer  keep runner.py untouched
        Received
        <the strategist's side reply, streamed into a ProseBlock>

    The faint status line walks the delivery in order:
    - ``Waiting for the agent``, or ``Delivered when scout, builder report back`` when
      specialists are running, from the moment the engine queues the steer;
    - ``Received`` once the strategist has the steer (``steering_applied``);
    - ``Received - specialists recalled`` when the side reply chose to stop the running
      specialists so the strategist can replan (the turn keeps going).
    """

    STATUS_WAITING = mark("Waiting for the agent")
    STATUS_RECEIVED = mark("Received")
    STATUS_RECALLED = mark("Received - specialists recalled")

    def __init__(self, text, running_roles=None, turn_id=0, **kwargs):
        """Build a queued steer card; ``running_roles`` names specialists still at work."""
        super().__init__(classes="neo-steer-card", **kwargs)
        self.text = str(text or "")
        self.turn_id = turn_id
        self.received = False
        self.reply_done = False
        roles = [str(r) for r in (running_roles or []) if str(r).strip()]
        if roles:
            self.status = t("Delivered when %(roles)s report back", roles=", ".join(roles))
        else:
            self.status = t(self.STATUS_WAITING)
        self._reply = None

    def compose(self):
        """Compose the steer line and the status line (the reply block mounts on demand)."""
        line = Text()
        line.append(t("Steer") + "  ", style="bold")
        line.append(self.text)
        yield Static(line, classes="neo-steer-text")
        yield Static(self.status, classes="neo-steer-status")
        if self._reply is not None:
            yield self._reply

    def _paint_status(self, status):
        """Show ``status`` on the faint status line."""
        self.status = status
        for widget in self.query(".neo-steer-status"):
            widget.update(status)

    def mark_received(self):
        """The strategist has the steer."""
        self.received = True
        if self.status != t(self.STATUS_RECALLED):
            self._paint_status(t(self.STATUS_RECEIVED))

    def reply_block(self):
        """Return the side-reply ``ProseBlock``, mounting it on first use.

        The first reply delta can arrive in the same tick as ``steer_open``, before this
        card is mounted; the block is then yielded by ``compose`` instead (ProseBlock
        buffers text until it mounts, so nothing streamed early is lost).
        """
        if self._reply is None:
            self._reply = ProseBlock(turn_id=self.turn_id)
            if self.is_mounted:
                self.mount(self._reply)
        return self._reply

    def finish_reply(self, decision="continue", text=""):
        """Close the side reply; ``decision == "recall"`` notes the specialists were stopped.

        ``text`` is the full reply from the engine: it is written when nothing streamed
        (for example a non-streaming model), so the reply is never lost.
        """
        self.received = True
        self.reply_done = True
        block = self.reply_block() if (self._reply is not None or str(text or "").strip()) else None
        if block is not None:
            if not block.plain_text().strip() and str(text or "").strip():
                block.append_delta(str(text))
            block.finish()
        self._paint_status(self.STATUS_RECALLED if decision == "recall" else self.STATUS_RECEIVED)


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

    def __init__(self, role="strategist", hop=0, palette_name="flame", turn_id=0, **kwargs):
        """Initialize the collapsed thought trace."""
        super().__init__(classes="neo-thought-block", **kwargs)
        self.role = str(role or "strategist")
        self.hop = int(hop or 0)
        self._palette_name = palette_name
        self.turn_id = turn_id
        self._buffer = ""
        self._collapsed = True
        self._started = time.monotonic()
        # Seconds are measured to the last received delta, so the count stops when
        # the thought ends instead of growing every time the header is repainted.
        self._last_delta = self._started
        self._mounted = False
        # Text last handed to the Markdown body, so repaints that change only the
        # header (elapsed seconds, palette) do not re-parse the whole trace.
        self._rendered = None

    def compose(self):
        """Compose the quiet toggle header and the hidden, dimmed Markdown body.

        The body is a ``NeoMarkdown`` so tables, lists, and fences in a reasoning trace
        read the way they do in a reply; ``neo.tcss`` keeps it muted and italic so it
        still sits visually below the answer. It is only parsed while expanded.
        """
        yield _ThoughtHead("", classes="neo-thought-head neo-quiet")
        with Vertical(classes="neo-thought-blocks collapsed"):
            yield NeoMarkdown("", classes="neo-thought-body collapsed")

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
        note = getattr(self.app, "note_segment_expanded", None)
        if callable(note):
            note(getattr(self, "segment_id", ""), not self._collapsed)
        if self._mounted:
            for body in self.query(".neo-thought-body, .neo-thought-blocks"):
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
        head.append(t("Thought"), style="bold " + hue)
        if self.hop > 0:
            head.append(" (%s)" % self.role.capitalize(), style=hue)
        head.append(dot + t("%(count)d chars", count=len(self._buffer)), style=pal["muted"])
        head.append(dot + "%ds" % elapsed, style=pal["faint"])
        for h in self.query(".neo-thought-head"):
            h.update(head)
        if self._collapsed or self._rendered == self._buffer:
            return
        self._rendered = self._buffer
        self._show_thought_blocks()

    def _show_thought_blocks(self):
        """Render the thought as one Markdown widget per block.

        Thoughts stay Markdown. A collapsed thought does not parse its body. An
        expanded thought mounts one ``NeoMarkdown`` per block, from the same split
        the model uses.
        """
        blocks = split_markdown_blocks(self._buffer) or [self._buffer]
        host = self.query_one(".neo-thought-blocks")
        current = list(host.query(NeoMarkdown))
        if not current:
            return
        self.call_later(self._mount_thought_blocks, blocks)

    async def _mount_thought_blocks(self, blocks):
        """Await the thought block widgets into place."""
        if not self._mounted or not self.is_attached:
            return
        host = self.query_one(".neo-thought-blocks")
        current = list(host.query(NeoMarkdown))
        if not current:
            return
        await current[0].update(blocks[0] if blocks else "")
        for extra in current[1:]:
            await extra.remove()
        for block in blocks[1:]:
            widget = NeoMarkdown(block, classes="neo-thought-body")
            if self._collapsed:
                widget.add_class("collapsed")
            await host.mount(widget)


class PlanCard(Vertical):
    """Bordered Markdown plan card titled with the plan path."""

    def __init__(self, path, markdown, palette_name="flame", turn_id=0, **kwargs):
        """Initialize the plan card."""
        super().__init__(classes="neo-plan-card", **kwargs)
        self._path = str(path or "plan")
        self._markdown = str(markdown or "")
        self._palette_name = palette_name
        self.turn_id = turn_id

    def compose(self):
        """Compose the Markdown body."""
        yield NeoMarkdown(self._markdown, classes="neo-prose-md")

    def on_mount(self):
        """Set border title with plan path."""
        self.border_title = t("Plan") + " " + GLYPHS["dot"] + " " + self._path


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
        self._title = str(title or t("Artifact"))
        self._content = str(content or "")
        self.turn_id = turn_id
        self._collapsed = True

    def compose(self):
        """Compose the header bar with Copy Text button and collapsed body."""
        with Horizontal(classes="neo-msg-head neo-quiet"):
            yield _ArtifactHead(GLYPHS["chevron"] + " " + self._title, classes="neo-time")
            yield Button(t("Copy Text"), classes="neo-inline-btn neo-copy-artifact")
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
            self.app.copy_text_with_toast(self._content, t("Artifact copied"))


def recovery_can_retry(reason):
    """Return False when Retry Last cannot succeed for this readiness reason.

    A missing key and an unreachable local server stay unready until the
    person connects a model. Any other reason may succeed on a retry.
    """
    return str(reason or "") not in ("missing_api_key", "local_unreachable")


class RecoveryCard(Vertical):
    """Structured readiness or turn-failure card with one-click setup and retry actions."""

    def __init__(self, failure, can_retry=False, **kwargs):
        super().__init__(classes="neo-recovery-card", **kwargs)
        self._failure = dict(failure or {})
        self._can_retry = bool(can_retry)

    def compose(self):
        """Compose headline, summary, concrete steps, and action buttons."""
        yield Static(str(self._failure.get("title") or t("Model Connection Needed")), classes="neo-recovery-title")
        yield Static(
            str(self._failure.get("summary") or t("No model is connected yet. Connect one to start chatting.")),
            classes="neo-recovery-summary",
        )
        for step in self._failure.get("steps") or []:
            yield Static("  " + GLYPHS["dot"] + " " + str(step), classes="neo-recovery-step")
        with Horizontal(classes="neo-recovery-actions"):
            yield Button(t("Connect Model"), id="neo-rec-connect", classes="rail-mini-btn")
            if self._can_retry:
                yield Button(t("Retry Last"), id="neo-rec-retry", classes="rail-mini-btn")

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
