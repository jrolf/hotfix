"""Transcript widgets for Neo: user message, prose, lanes, diffs, code, questions, receipt."""

from datetime import datetime

from rich.syntax import Syntax
from rich.text import Text
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Markdown, Static

from hotfix_coder.neo.tokens import EASE, GLYPHS, get_palette, role_color


def _local_hhmm():
    """Return the local ``HH:MM`` string for a message timestamp."""
    return datetime.now().strftime("%H:%M")


class UserMessage(Vertical):
    """Cool ice-railed user message with hover/focus Copy and Quote actions."""

    def __init__(self, text, turn_id=0, **kwargs):
        super().__init__(classes="neo-user-msg", **kwargs)
        self._text = str(text or "")
        self.turn_id = turn_id

    def compose(self):
        """Compose the header row and message body."""
        with Horizontal(classes="neo-msg-head"):
            yield Static("You", classes="neo-who-user")
            yield Static(_local_hhmm(), classes="neo-time")
            with Horizontal(classes="neo-hover-actions"):
                yield Button("Copy", classes="neo-hover-btn neo-copy-msg")
                yield Button("Quote", classes="neo-hover-btn neo-quote-msg")
        yield Static(self._text, classes="neo-user-body")

    def on_button_pressed(self, event):
        """Handle Copy and Quote buttons on this message."""
        if event.button.has_class("neo-copy-msg"):
            event.stop()
            self.app.copy_text_with_toast(self._text, "Message copied")
        elif event.button.has_class("neo-quote-msg"):
            event.stop()
            self.app.quote_into_composer(self._text)

    def on_click(self, event):
        """Open the right-click context menu on secondary mouse click."""
        if event.button == 3:
            event.stop()
            self.app.open_message_context_menu(self._text, event.screen_x, event.screen_y)


class ProseBlock(Vertical):
    """Agent prose block backed by Markdown with a warm left rail while streaming."""

    def __init__(self, turn_id=0, **kwargs):
        super().__init__(classes="neo-prose-wrap streaming", **kwargs)
        self.turn_id = turn_id
        self._buffer = ""
        self._stream = None
        self._mounted = False

    def compose(self):
        """Compose hover actions and the Markdown body."""
        with Horizontal(classes="neo-msg-head"):
            yield Static("", classes="neo-time")
            with Horizontal(classes="neo-hover-actions"):
                yield Button("Copy", classes="neo-hover-btn neo-copy-prose")
                yield Button("Quote", classes="neo-hover-btn neo-quote-prose")
        yield Markdown("", classes="neo-prose-md")

    def on_mount(self):
        """Start the incremental Markdown stream and flush any buffered text."""
        self._mounted = True
        md = self.query_one(Markdown)
        if hasattr(Markdown, "get_stream"):
            self._stream = Markdown.get_stream(md)
            if self._buffer:
                self.app.run_worker(self._stream.write(self._buffer), exclusive=False)
        elif self._buffer:
            md.update(self._buffer)

    def append_delta(self, delta):
        """Append streamed text to the Markdown widget."""
        chunk = str(delta or "")
        self._buffer += chunk
        if not self._mounted:
            return
        if self._stream is not None:
            self.app.run_worker(self._stream.write(chunk), exclusive=False)
        else:
            self.query_one(Markdown).update(self._buffer)

    def finish(self):
        """Stop the streaming rail and finalize the Markdown stream."""
        self.remove_class("streaming")
        if self._stream is not None:
            stream = self._stream
            self._stream = None
            self.app.run_worker(stream.stop(), exclusive=False)

    def plain_text(self):
        """Return the accumulated markdown prose."""
        return self._buffer

    def on_button_pressed(self, event):
        """Handle Copy and Quote buttons on this prose block."""
        if event.button.has_class("neo-copy-prose"):
            event.stop()
            self.app.copy_text_with_toast(self._buffer, "Reply copied")
        elif event.button.has_class("neo-quote-prose"):
            event.stop()
            self.app.quote_into_composer(self._buffer)

    def on_click(self, event):
        """Open the right-click context menu on secondary mouse click."""
        if event.button == 3:
            event.stop()
            self.app.open_message_context_menu(self._buffer, event.screen_x, event.screen_y)


class LaneCard(Vertical):
    """One specialist lane that shows live steps and folds into a single summary line."""

    def __init__(self, lane_id, role, label, palette_name="ember", density="live", motion="full", turn_id=0, **kwargs):
        super().__init__(classes="neo-lane", **kwargs)
        self.lane_id = lane_id
        self.role = role
        self.label = label
        self.summary = label
        self.actions = 0
        self.elapsed = 0
        self.closed = False
        self.turn_id = turn_id
        self._palette_name = palette_name
        self._density = density
        self._motion = motion
        self._clock = None
        self._mounted = False
        self._pending_steps = []

    def compose(self):
        """Compose the clickable header button and step container."""
        yield Button("", classes="neo-lane-head")
        body_cls = "neo-lane-body collapsed" if self._density == "folded" else "neo-lane-body"
        yield Vertical(classes=body_cls)

    def on_mount(self):
        """Start the 1-second live clock, flush pending steps, and paint the header."""
        self._mounted = True
        body = self.query_one(".neo-lane-body", Vertical)
        for step in self._pending_steps:
            body.mount(Static("  " + GLYPHS["tree_end"] + " " + step, classes="neo-lane-step"))
        self._pending_steps = []
        self.set_folded(self.closed if self._density == "live" else self._density == "folded")
        self._paint_head()
        self._clock = self.set_interval(1.0, self._tick_clock)

    def _tick_clock(self):
        """Increment the live clock while the specialist is still running."""
        if self.closed:
            return
        self.elapsed += 1
        self._paint_head()

    def add_step(self, text):
        """Append one action row inside the lane body."""
        self.actions += 1
        if not self._mounted:
            self._pending_steps.append(text)
            return
        body = self.query_one(".neo-lane-body", Vertical)
        body.mount(Static("  " + GLYPHS["tree_end"] + " " + text, classes="neo-lane-step"))
        self._paint_head()

    def close(self, summary=None, duration=None, actions=None):
        """Mark the lane complete and fold its body unless density is ``expanded``."""
        if self._clock is not None:
            self._clock.stop()
            self._clock = None
        self.closed = True
        if summary:
            self.summary = summary
        if duration is not None:
            self.elapsed = int(duration)
        if actions is not None:
            self.actions = int(actions)
        if self._density != "expanded":
            self.set_folded(True)
        self._paint_head()

    def set_folded(self, folded):
        """Collapse or expand the lane body."""
        if not self._mounted:
            return
        body = self.query_one(".neo-lane-body", Vertical)
        if folded:
            body.add_class("collapsed")
        else:
            body.remove_class("collapsed")

    def set_density(self, density, palette_name):
        """Update display density and palette."""
        self._density = density
        self._palette_name = palette_name
        if density == "folded":
            self.set_folded(True)
        elif density == "expanded":
            self.set_folded(False)
        else:
            self.set_folded(self.closed)
        self._paint_head()

    def _paint_head(self):
        """Render the lane header line with role color, summary, and duration."""
        if not self._mounted:
            return
        pal = get_palette(self._palette_name)
        rc = role_color(self.role)
        mark = GLYPHS["bullet_done"] if self.closed else GLYPHS["bullet_live"]
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append(mark + " ", style=rc)
        line.append("%-10s " % self.role.capitalize(), style="bold " + rc)
        line.append(self.summary, style=pal["body"] if self.closed else pal["paper"])
        clock_label = "%ds" % self.elapsed if self.closed else "live %ds" % self.elapsed
        line.append("   " + clock_label, style=pal["faint"] if self.closed else pal["heat"][2])
        self.query_one(".neo-lane-head", Button).label = line

    def on_button_pressed(self, event):
        """Toggle the lane body when clicked."""
        if event.button.has_class("neo-lane-head"):
            event.stop()
            body = self.query_one(".neo-lane-body", Vertical)
            self.set_folded(not body.has_class("collapsed"))


class CrewFoldStrip(Button):
    """Single-line collapsed summary of consecutive finished lanes."""

    def __init__(self, lanes, turn_id=0, **kwargs):
        roles = ", ".join(lane.role.capitalize() for lane in lanes)
        actions = sum(max(lane.actions, 1) for lane in lanes)
        seconds = sum(lane.elapsed for lane in lanes)
        label = "%s %s %s %d actions %s %ds   (click to expand)" % (
            roles, GLYPHS["dot"], "", actions, GLYPHS["dot"], seconds
        )
        label = label.replace("  ", " ")
        super().__init__(label, classes="neo-crew-fold", **kwargs)
        self._lanes = list(lanes)
        self.turn_id = turn_id
        self._expanded = False

    def on_button_pressed(self, event):
        """Toggle visibility of the folded lanes."""
        event.stop()
        self._expanded = not self._expanded
        for lane in self._lanes:
            lane.display = self._expanded


class DiffCard(Vertical):
    """Full-width tinted diff card with line-number gutter and expand toggle."""

    def __init__(self, path, added, removed, hunks, palette_name="ember", turn_id=0, **kwargs):
        super().__init__(classes="neo-diff-card", **kwargs)
        self.path = path
        self.added = int(added)
        self.removed = int(removed)
        self.hunks = list(hunks)
        self._palette_name = palette_name
        self.turn_id = turn_id
        self._expanded = False

    def compose(self):
        """Compose the file header, tinted diff lines, and optional expand button."""
        with Horizontal(classes="neo-diff-head"):
            yield Static("", classes="neo-diff-title")
            yield Button("Open", classes="neo-hover-btn neo-diff-open")
        yield Static("", classes="neo-diff-lines")
        if len(self.hunks) > 8:
            yield Button("Show %d more lines" % (len(self.hunks) - 8), classes="neo-diff-more")

    def on_mount(self):
        """Paint the header and initial hunk lines."""
        self.restyle(self._palette_name)

    def restyle(self, palette_name):
        """Repaint title and diff bands with ``palette_name``."""
        self._palette_name = palette_name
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

    def on_button_pressed(self, event):
        """Expand hidden lines or open the Review screen."""
        if event.button.has_class("neo-diff-more"):
            event.stop()
            self._expanded = not self._expanded
            event.button.label = "Show less" if self._expanded else "Show %d more lines" % (len(self.hunks) - 8)
            self.restyle(self._palette_name)
        elif event.button.has_class("neo-diff-open"):
            event.stop()
            self.app.open_review_screen(self.path)


class CodeBlockCard(Vertical):
    """Raised-surface code block with language tag and hover Copy button."""

    def __init__(self, lang, code, turn_id=0, **kwargs):
        super().__init__(classes="neo-code-card", **kwargs)
        self.lang = lang or "text"
        self.code = code
        self.turn_id = turn_id

    def compose(self):
        """Compose language header, Copy button, and syntax-highlighted body."""
        with Horizontal(classes="neo-code-head"):
            yield Static(self.lang, classes="neo-code-lang")
            yield Button("Copy", classes="neo-code-copy")
        yield Static(Syntax(self.code, self.lang, theme="monokai", background_color="default"))

    def on_button_pressed(self, event):
        """Copy the code block text."""
        if event.button.has_class("neo-code-copy"):
            event.stop()
            self.app.copy_text_with_toast(self.code, "Code copied")


class QuestionCard(Vertical):
    """Interactive multiple-choice question card with free-text fallback."""

    def __init__(self, prompt, options, on_answer, turn_id=0, **kwargs):
        super().__init__(classes="neo-question-card", **kwargs)
        self._prompt = prompt
        self._options = list(options)
        self._on_answer = on_answer
        self.turn_id = turn_id
        self._answered = False

    def compose(self):
        """Compose the question prompt, option buttons, and custom input."""
        yield Static(self._prompt, classes="neo-question-prompt")
        for idx, opt in enumerate(self._options):
            yield Button(opt["label"], id="neo-qopt-%d-%d" % (self.turn_id, idx), classes="neo-question-opt")
        yield Input(placeholder="Or type a custom answer and press Enter...", classes="neo-question-custom")

    def on_key(self, event):
        """Allow digit keys 1-3 to pick an option when not typing in custom input."""
        if self._answered or isinstance(self.app.focused, Input):
            return
        if event.key in ("1", "2", "3"):
            idx = int(event.key) - 1
            if 0 <= idx < len(self._options):
                event.stop()
                self._finish_with(self._options[idx]["label"])

    def on_button_pressed(self, event):
        """Submit the clicked option and lock the card."""
        if self._answered or not event.button.has_class("neo-question-opt"):
            return
        event.stop()
        self._finish_with(str(event.button.label))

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
        for btn in self.query(".neo-question-opt"):
            btn.disabled = True
        for inp in self.query(".neo-question-custom"):
            inp.disabled = True
        if callable(self._on_answer):
            self._on_answer(answer)


class TurnReceipt(Vertical):
    """Compact turn footer: outcome, cost, click-to-copy trace, and action buttons."""

    def __init__(
        self,
        status,
        duration,
        cost,
        trace_id,
        files_count,
        added,
        removed,
        tests_line,
        ok=True,
        palette_name="ember",
        turn_id=0,
        **kwargs
    ):
        super().__init__(classes="neo-receipt", **kwargs)
        self._status = status
        self._duration = int(duration)
        self._cost = float(cost)
        self._trace_id = trace_id
        self._files_count = int(files_count)
        self._added = int(added)
        self._removed = int(removed)
        self._tests_line = tests_line
        self._ok = bool(ok)
        self._palette_name = palette_name
        self.turn_id = turn_id

    def compose(self):
        """Compose the status row, summary line, and Review / Undo / Copy buttons."""
        with Horizontal(classes="neo-receipt-top"):
            yield Static("", classes="neo-receipt-status")
            yield Button("Trace " + self._trace_id[:6] + "...", classes="neo-receipt-trace")
        summary = "%d files changed   +%d -%d   %s   $%.3f" % (
            self._files_count, self._added, self._removed, self._tests_line, self._cost
        )
        yield Static(summary, classes="neo-receipt-summary")
        with Horizontal(classes="neo-receipt-actions"):
            yield Button("Review changes", classes="neo-receipt-btn neo-rec-review")
            yield Button("Undo turn", classes="neo-receipt-btn neo-rec-undo")
            yield Button("Copy reply", classes="neo-receipt-btn neo-rec-copy")

    def on_mount(self):
        """Paint the status badge."""
        self.restyle(self._palette_name)

    def restyle(self, palette_name):
        """Repaint status text with ``palette_name``."""
        self._palette_name = palette_name
        pal = get_palette(palette_name)
        glyph = GLYPHS["check"] if self._ok else GLYPHS["stop"]
        color = pal["ok"] if self._ok else pal["warn"]
        line = Text(no_wrap=True)
        line.append(glyph + " ", style="bold " + color)
        line.append("%s in %ds" % (self._status, self._duration), style="bold " + pal["paper"])
        self.query_one(".neo-receipt-status", Static).update(line)

    def on_button_pressed(self, event):
        """Handle trace copy, review, undo, and reply copy."""
        btn = event.button
        if btn.has_class("neo-receipt-trace"):
            event.stop()
            self.app.copy_text_with_toast(self._trace_id, "Trace %s copied" % self._trace_id[:8])
        elif btn.has_class("neo-rec-review"):
            event.stop()
            self.app.open_review_screen()
        elif btn.has_class("neo-rec-undo"):
            event.stop()
            self.app.undo_turn(self.turn_id)
        elif btn.has_class("neo-rec-copy"):
            event.stop()
            self.app.copy_turn_reply(self.turn_id)
