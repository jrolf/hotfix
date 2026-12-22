"""Neo V7 Markdown: Copy Snip on every code fence and the laser-etch leading gradient.

``NeoMarkdown`` is Textual's ``Markdown`` with two block substitutions (through the
``BLOCKS`` table Textual exposes for exactly this):

- ``fence`` / ``code_block`` render as ``SnipFence``: the normal highlighted fence with
  a right-aligned ``Copy Snip`` text button on its top row that copies the snippet.
- Paragraphs and headings render through ``EtchMixin`` subclasses that can recolor
  individual cells. While prose is being revealed, the newest visible characters age
  through a three-stop gradient so the words look burnt in:

      newest character -> stage background (almost invisible)
                       -> the theme's primary hue (about 40% of the way)
                       -> the cell's own final color (body text, or a heading tint)

Streaming is append-only. ``NeoMarkdown.feed`` routes chunks through Textual's
``Markdown.append``, which updates only the last block in place, instead of
``Markdown.update``, which removes and remounts every block on every call (20 times a
second during a stream: a full relayout each tick, and a frame where the etch was
painted on blocks that were about to be replaced).

Etch cells are indexed forward from the start of the document, counting only visible
(non-space) characters of etch-capable blocks. Appending never changes the index of an
existing cell, so the etch obeys one invariant: **every cell's gradient position only
moves forward in time; once a cell settles it is never tinted again.** (The earlier
design counted source characters back from the end; Markdown syntax, list bullets, and
tables are source characters with no etch cell, so the young window spilled onto
settled text and flashed it from white back to red.) Tables and code fences are left
alone: they read as whole objects, not as a stream of words.

``clear_etch`` removes every tint, so a finished reply is exactly the plain render.
"""

import time

from rich.cells import cell_len
from rich.segment import Segment
from rich.style import Style
from textual.containers import Horizontal
from textual.strip import Strip
from textual.widgets import Button, Markdown, Static
from textual.widgets._markdown import (
    MarkdownBlock,
    MarkdownFence,
    MarkdownH1,
    MarkdownH2,
    MarkdownH3,
    MarkdownH4,
    MarkdownH5,
    MarkdownH6,
    MarkdownParagraph,
)

from hotfix_coder.neo_v7.syntax import code_content
from hotfix_coder.neo_v7.tokens import STREAM_CHARS_PER_TICK, STREAM_TICK_SECONDS, lerp_hex

# Visible characters covered by the etch tail at the steady reveal rate, and where the
# primary hue peaks along it (0 is the newest character, 1 a settled one).
ETCH_TAIL_CELLS = 50
ETCH_PRIMARY_AT = 0.4

# Each character fades from background to its final color over the time the reveal
# takes to write ``ETCH_TAIL_CELLS`` characters (0.25 s at 10 chars per 0.05 s). Aging
# by time means a stream that stutters lets its edge settle, and the next words etch
# fresh without re-tinting old ones.
ETCH_SECONDS = ETCH_TAIL_CELLS * STREAM_TICK_SECONDS / STREAM_CHARS_PER_TICK


def etch_color(t, background, primary, text):
    """Return the etch color at position ``t`` (0 newest .. 1 settled) as ``#rrggbb``.

    Example: ``etch_color(0.0, bg, red, white)`` is ``bg``; ``etch_color(0.4, ...)`` is
    ``red``; ``etch_color(1.0, ...)`` is ``white``.
    """
    t = max(0.0, min(1.0, float(t)))
    if t <= ETCH_PRIMARY_AT:
        return lerp_hex(background, primary, t / ETCH_PRIMARY_AT)
    return lerp_hex(primary, text, (t - ETCH_PRIMARY_AT) / (1.0 - ETCH_PRIMARY_AT))


def _style_hex(style, fallback):
    """Return the foreground of rich ``style`` as ``#rrggbb``, or ``fallback`` when unset."""
    color = style.color if style is not None else None
    if color is None or color.is_default:
        return fallback
    return color.get_truecolor().hex


class EtchMixin:
    """Lets a Static-based Markdown block recolor its newest cells on top of its normal render.

    The block owns no etch timing. While rendering it asks the owning ``NeoMarkdown``
    for the gradient position of each of its visible cells (by forward document index),
    so a block mounted between etch ticks is etched from its very first frame. The
    tint blends toward the cell's own rendered color, so a heading lands on its heading
    tint and body text on paper with no final color pop.
    """

    _etch_cache_key = None
    _etch_cache = None
    _cell_count_key = None
    _cell_count = 0

    def etch_cell_count(self):
        """Return the number of visible (non-space) cells this block renders.

        Wrapping never adds or removes visible characters, so the count comes from the
        block's plain text (no rendering) and is cached against that text. Example: a
        paragraph ``"Hello  world"`` has 10 etch cells at any width.
        """
        plain = self._content.plain
        if plain is not self._cell_count_key and plain != self._cell_count_key:
            self._cell_count_key = plain
            self._cell_count = sum(1 for char in plain if not char.isspace())
        return self._cell_count

    def plain_cells(self, y):
        """Return the columns of row ``y`` that hold visible (non-space) characters."""
        strip = super().render_line(y)
        columns = []
        x = 0
        for segment in strip:
            for char in segment.text:
                if not char.isspace():
                    columns.append(x)
                x += cell_len(char)
        return columns

    def _etch_owner(self):
        """Return the enclosing ``NeoMarkdown`` (or None outside one)."""
        node = self.parent
        while node is not None and not isinstance(node, NeoMarkdown):
            node = node.parent
        return node

    def etch_tints(self):
        """Return ``{row: {column: t}}`` gradient positions for this block's young cells.

        Empty when nothing is etched or when every cell of this block has settled.
        Cached per etch generation, size, and text.
        """
        owner = self._etch_owner()
        state = owner.etch_state if owner is not None else None
        if state is None:
            return {}
        key = (state["generation"], tuple(self.size), self._content.plain)
        if key == self._etch_cache_key:
            return self._etch_cache
        start = owner.etch_start(self)
        tints = {}
        # Blocks wholly before the young window cost nothing beyond the start lookup.
        if start + self.etch_cell_count() > state["young_from"]:
            index = start
            for y in range(int(self.size.height)):
                for x in self.plain_cells(y):
                    t = owner.etch_position(index)
                    index += 1
                    if t is not None:
                        tints.setdefault(y, {})[x] = t
        self._etch_cache_key = key
        self._etch_cache = tints
        return tints

    def render_line(self, y):
        """Render row ``y`` normally, then recolor the cells named in ``etch_tints``."""
        strip = super().render_line(y)
        tints = self.etch_tints().get(y)
        if not tints:
            return strip
        owner = self._etch_owner()
        background, primary, text = owner.etch_state["colors"]
        segments = []
        x = 0
        for segment in strip:
            if segment.control:
                segments.append(segment)
                continue
            for char in segment.text:
                t = tints.get(x)
                style = segment.style
                if t is not None:
                    final = _style_hex(style, text)
                    style = (style or Style()) + Style(color=etch_color(t, background, primary, final))
                segments.append(Segment(char, style))
                x += cell_len(char)
        return Strip(Segment.simplify(segments), strip.cell_length)


def _etchable(base):
    """Return a subclass of Markdown block class ``base`` that supports etch tinting."""
    return type("Etch" + base.__name__, (EtchMixin, base), {})


class SnipFence(MarkdownFence):
    """A highlighted code fence with a ``Copy Snip`` text button in its top-right corner."""

    DEFAULT_CSS = """
    SnipFence > .neo-snip-head {
        height: 1;
        width: 100%;
        align-horizontal: right;
    }
    """

    def compose(self):
        """Compose the right-aligned Copy Snip row above the fence's normal code label."""
        with Horizontal(classes="neo-snip-head"):
            yield Button("Copy Snip", classes="neo-inline-btn neo-snip-copy")
        yield from super().compose()

    @classmethod
    def highlight(cls, code, language, ansi=False, dark=False):
        """Color the fence with the active theme's code colors (see ``syntax.py``).

        Textual 6 calls this with two arguments and Textual 8 also passes ``ansi`` and
        ``dark``; both are accepted and ignored, because the colors come from theme
        variables. One trailing newline is dropped so a fence has no blank last row.
        """
        text = str(code or "")
        if text.endswith("\n"):
            text = text[:-1]
        return code_content(text, language)

    def _copy_context(self, block):
        """Take the streamed-in block's code too, so Copy Snip copies the latest snippet.

        Streaming updates the last fence in place from a freshly parsed one. Textual
        8 copies ``code`` here; Textual 6 copies only the lexer and highlighted text,
        which would leave Copy Snip holding the first partial chunk (often empty).
        """
        if isinstance(block, MarkdownFence):
            self.code = block.code
        super()._copy_context(block)

    def on_button_pressed(self, event):
        """Copy exactly this snippet's code."""
        if event.button.has_class("neo-snip-copy"):
            event.stop()
            self.app.copy_text_with_toast(self.code, "Snippet copied")


class NeoMarkdown(Markdown):
    """``Markdown`` with Copy Snip fences, etch-capable paragraphs and headings, and an
    append-only streaming path (``feed``)."""

    BLOCKS = dict(Markdown.BLOCKS)
    BLOCKS.update({
        "fence": SnipFence,
        "code_block": SnipFence,
        "paragraph_open": _etchable(MarkdownParagraph),
        "h1": _etchable(MarkdownH1),
        "h2": _etchable(MarkdownH2),
        "h3": _etchable(MarkdownH3),
        "h4": _etchable(MarkdownH4),
        "h5": _etchable(MarkdownH5),
        "h6": _etchable(MarkdownH6),
    })

    # Document-level etch state read by every ``EtchMixin`` block while it renders, or
    # None when nothing is etched:
    #   colors      (background, primary, text fallback)
    #   bands       [[start, end, t], ...] young cell ranges (forward indexes) and their
    #               gradient position, oldest first
    #   young_from  first index that may be tinted (cells before it are settled)
    #   watermark   cells at or past this index were mounted after the last tick and
    #               render at t = 0, so new text never shows white before it etches
    #   generation  bumps on every tick so block caches invalidate
    etch_state = None
    _etch_generation = 0
    # Stamp bookkeeping behind ``etch_state``: ``[start, end, monotonic]`` per reveal.
    _etch_stamps = None
    _etch_watermark = 0
    _starts_key = None
    _starts = None
    _feed_pending = None
    _feeding = False
    # True while Textual's ``append`` is applying a chunk.  For a list or any non-paragraph
    # last block, ``append`` removes the block and mounts a new one, so the document is
    # briefly shorter; an etch tick in that gap would forget what had settled and re-etch
    # the whole list.  Ticks therefore wait out an append.
    _appending = False
    # Furthest forward index that has fully settled.  A cell below it is never stamped
    # again, whatever the document length transiently reads.
    _etch_settled_to = 0

    async def append(self, markdown):
        """Append ``markdown`` in place, flagging the gap in which the document is partial."""
        self._appending = True
        try:
            return await super().append(markdown)
        finally:
            self._appending = False

    def feed(self, chunk):
        """Append ``chunk`` through Textual's in-place ``append``, one call at a time.

        Back-to-back unawaited ``append`` calls would each read a stale parse position,
        so chunks queue here and a single drain coroutine awaits them in order (the same
        pattern as Textual's ``MarkdownStream``, usable from synchronous callers).
        """
        if not chunk:
            return
        if self._feed_pending is None:
            self._feed_pending = []
        self._feed_pending.append(chunk)
        if not self._feeding:
            self._feeding = True
            self.call_later(self._drain_feed)

    async def _drain_feed(self):
        """Append queued chunks until the queue is empty."""
        try:
            while self._feed_pending:
                text = "".join(self._feed_pending)
                self._feed_pending.clear()
                await self.append(text)
        finally:
            self._feeding = False

    def feeding(self):
        """Return True while chunks are queued or an append is still being applied."""
        return self._feeding or bool(self._feed_pending)

    def _etch_blocks(self):
        """Return etch-capable blocks in document order."""
        return [block for block in self.query(MarkdownBlock) if isinstance(block, EtchMixin)]

    def etch_total(self):
        """Return the number of etch cells in the whole document (cached per block)."""
        total = 0
        for block in self._etch_blocks():
            total += block.etch_cell_count()
        return total

    def etch_start(self, block):
        """Return the forward index of ``block``'s first etch cell (computed once per tick)."""
        key = self.etch_state["generation"] if self.etch_state is not None else None
        if self._starts is None or key != self._starts_key or block not in self._starts:
            starts = {}
            total = 0
            for other in self._etch_blocks():
                starts[other] = total
                total += other.etch_cell_count()
            self._starts = starts
            self._starts_key = key
        return self._starts.get(block, self._etch_watermark)

    def etch_position(self, index):
        """Return the gradient position of etch cell ``index``, or None when it has settled."""
        state = self.etch_state
        if state is None or index < state["young_from"]:
            return None
        if index >= state["watermark"]:
            return 0.0
        for start, end, t in state["bands"]:
            if start <= index < end:
                return t
        return None

    def etch_tick(self, colors, now=None):
        """Stamp newly rendered cells, age the young ones, and publish the etch state.

        Returns True while anything is still young or still being appended, and False
        once everything has settled (the tints are cleared then).
        """
        now = time.monotonic() if now is None else now
        if self._appending and self._etch_stamps is not None:
            # The document is mid-replacement; keep the state as it was and try next tick.
            return True
        total = self.etch_total()
        if self._etch_stamps is None:
            # Cells already on screen when an etch starts are settled text.
            self._etch_stamps = []
            self._etch_watermark = total
        if total < self._etch_watermark:
            # Syntax collapsed (closing ``**``) or a paragraph became a table: clamp.
            clamped = []
            for start, end, stamp in self._etch_stamps:
                if start < total:
                    clamped.append([start, min(end, total), stamp])
            self._etch_stamps = clamped
            self._etch_watermark = total
        elif total > self._etch_watermark:
            start = self._etch_watermark
            if start < self._etch_settled_to <= total:
                start = self._etch_settled_to
            self._etch_stamps.append([start, total, now])
            self._etch_watermark = total
        alive = []
        for band in self._etch_stamps:
            if (now - band[2]) < ETCH_SECONDS:
                alive.append(band)
            else:
                self._etch_settled_to = max(self._etch_settled_to, band[1])
        self._etch_stamps = alive
        if not self._etch_stamps and not self.feeding():
            self.clear_etch()
            return False
        bands = []
        for start, end, stamp in self._etch_stamps:
            bands.append([start, end, (now - stamp) / ETCH_SECONDS])
        young_from = bands[0][0] if bands else self._etch_watermark
        previous_from = self.etch_state["young_from"] if self.etch_state is not None else young_from
        self._etch_generation += 1
        self.etch_state = {
            "colors": tuple(colors),
            "bands": bands,
            "young_from": young_from,
            "watermark": self._etch_watermark,
            "generation": self._etch_generation,
        }
        self._refresh_from(min(previous_from, young_from))
        return True

    def clear_etch(self):
        """Remove every tint so the document is exactly its plain render."""
        state = self.etch_state
        self._etch_stamps = None
        self._etch_settled_to = 0
        if state is None:
            return
        self.etch_state = None
        self._refresh_from(state["young_from"])

    def _refresh_from(self, index):
        """Repaint every etch block that holds a cell at or after forward ``index``."""
        end = self.etch_total()
        for block in reversed(self._etch_blocks()):
            if end <= index:
                break
            block.refresh()
            end -= block.etch_cell_count()
