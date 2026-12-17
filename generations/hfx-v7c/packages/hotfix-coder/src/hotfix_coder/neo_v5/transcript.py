"""Transcript widgets for Neo V5: left-aligned nested trees, streamed code/diffs, slim footer."""

from datetime import datetime

from rich.syntax import Syntax
from rich.text import Text
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Markdown, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.neo_v5.tokens import GLYPHS, get_palette, role_color


def local_hhmmss_cc():
    """Return local ``HH:MM:SS.cc`` (seconds and hundredths, no calendar date)."""
    now = datetime.now()
    return "%s.%02d" % (now.strftime("%H:%M:%S"), now.microsecond // 10000)


class UserMessage(Vertical):
    """Distinct rounded, tinted user message card with Copy Msg, Quote, and optional Retract."""

    def __init__(self, text, turn_id=0, stamp="", allow_retract=False, **kwargs):
        super().__init__(classes="neo-user-msg", **kwargs)
        self._text = str(text or "")
        self.turn_id = turn_id
        self._stamp = str(stamp or local_hhmmss_cc())
        self._allow_retract = bool(allow_retract)

    def compose(self):
        """Compose the YOU header, timestamp, always-visible actions, and body."""
        with Horizontal(classes="neo-msg-head"):
            yield Static("YOU", classes="neo-who-user")
            yield Static(self._stamp, classes="neo-time")
            with Horizontal(classes="neo-inline-actions"):
                if self._allow_retract:
                    yield Button("Retract", classes="neo-inline-btn neo-retract-msg")
                yield Button("Copy Msg", classes="neo-inline-btn neo-copy-msg")
                yield Button("Quote", classes="neo-inline-btn neo-quote-msg")
        yield Static(self._text, classes="neo-user-body")

    def on_button_pressed(self, event):
        """Handle Copy, Quote, and Retract buttons."""
        if event.button.has_class("neo-copy-msg"):
            event.stop()
            self.app.copy_text_with_toast(self._text, "Message copied")
        elif event.button.has_class("neo-quote-msg"):
            event.stop()
            self.app.quote_into_composer(self._text)
        elif event.button.has_class("neo-retract-msg"):
            event.stop()
            retract = getattr(self.app, "retract_turn", None)
            if callable(retract):
                retract(self.turn_id)


class ProseBlock(Vertical):
    """Agent prose block: bright text, streaming rail, and always-visible Copy / Quote."""

    def __init__(self, turn_id=0, **kwargs):
        super().__init__(classes="neo-prose-wrap streaming", **kwargs)
        self.turn_id = turn_id
        self._buffer = ""
        self._stream = None
        self._mounted = False

    def compose(self):
        """Compose subtle always-visible actions and the Markdown body."""
        with Horizontal(classes="neo-msg-head"):
            yield Static("", classes="neo-time")
            with Horizontal(classes="neo-inline-actions"):
                yield Button("Copy Msg", classes="neo-inline-btn neo-copy-prose")
                yield Button("Quote", classes="neo-inline-btn neo-quote-prose")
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
        """Handle Copy and Quote buttons."""
        if event.button.has_class("neo-copy-prose"):
            event.stop()
            self.app.copy_text_with_toast(self._buffer, "Reply copied")
        elif event.button.has_class("neo-quote-prose"):
            event.stop()
            self.app.quote_into_composer(self._buffer)


class ParallelHeader(Static):
    """Muted bracket header marking a group of specialists executing in parallel."""

    def __init__(self, label, palette_name="crimson", **kwargs):
        super().__init__("", classes="neo-parallel-head", **kwargs)
        self._label = label
        self._palette_name = palette_name

    def on_mount(self):
        """Paint the left-aligned bracket header."""
        pal = get_palette(self._palette_name)
        line = Text(no_wrap=True)
        line.append("  " + GLYPHS["tree_tee"] + " ", style=pal["faint"])
        line.append(self._label, style=pal["muted"])
        self.update(line)


class _LaneHead(Static):
    """Left-aligned clickable header row for a specialist lane."""

    def on_click(self):
        """Toggle the owning lane's body when clicked."""
        if isinstance(self.parent, LaneCard):
            self.parent.toggle_fold()


class LaneCard(Vertical):
    """Left-aligned specialist tree lane with depth-based indentation and role rail."""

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
        super().__init__(classes="neo-lane", **kwargs)
        self.lane_id = lane_id
        self.role = role
        self.label = label
        self.summary = label
        self.depth = int(depth)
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

    def _indent_pad(self):
        """Return left-aligned column padding for ``self.depth`` (2 + 3 * depth)."""
        return " " * (2 + 3 * max(self.depth, 0))

    def compose(self):
        """Compose left-aligned header, step rail body, and closing row."""
        yield _LaneHead("", classes="neo-lane-head")
        body_cls = "neo-lane-body collapsed" if self._density == "folded" else "neo-lane-body"
        yield Vertical(classes=body_cls)
        yield Static("", classes="neo-lane-close")

    def on_mount(self):
        """Start the 1-second live clock, flush pending steps, and paint the header."""
        self._mounted = True
        bodies = list(self.query(".neo-lane-body"))
        if bodies:
            for step in self._pending_steps:
                bodies[0].mount(Static(self._format_step(step), classes="neo-lane-step"))
            self._pending_steps = []
        self.set_folded(self.closed if self._density == "live" else self._density == "folded")
        self._paint_head()
        self._clock = self.set_interval(1.0, self._tick_clock)

    def _format_step(self, text):
        """Format one step row on the specialist's vertical ``│`` rail."""
        pal = get_palette(self._palette_name)
        rc = role_color(self.role)
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append(self._indent_pad())
        line.append(GLYPHS["tree_rail"] + "  ", style=rc)
        line.append(text, style=pal["muted"])
        return line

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
        bodies = list(self.query(".neo-lane-body"))
        if not bodies:
            self._pending_steps.append(text)
            return
        bodies[0].mount(Static(self._format_step(text), classes="neo-lane-step"))
        self._paint_head()

    def close(self, summary=None, duration=None, actions=None):
        """Mark the lane complete, paint the closing ``╰`` row, and fold unless ``expanded``."""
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

    def toggle_fold(self):
        """Toggle visibility of this lane's step body."""
        bodies = list(self.query(".neo-lane-body"))
        if bodies:
            self.set_folded(not bodies[0].has_class("collapsed"))

    def set_folded(self, folded):
        """Collapse or expand the lane body."""
        if not self._mounted:
            return
        bodies = list(self.query(".neo-lane-body"))
        if not bodies:
            return
        if folded:
            bodies[0].add_class("collapsed")
        else:
            bodies[0].remove_class("collapsed")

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
        """Render the left-aligned ``╭ Role`` opening line and ``╰ ✓`` closing line."""
        if not self._mounted:
            return
        heads = list(self.query(".neo-lane-head"))
        closes = list(self.query(".neo-lane-close"))
        if not heads:
            return
        pal = get_palette(self._palette_name)
        rc = role_color(self.role)
        pad = self._indent_pad()

        line = Text(no_wrap=True, overflow="ellipsis")
        line.append(pad)
        line.append(GLYPHS["tree_open"] + " ", style=rc)
        line.append("%-10s " % self.role.capitalize(), style="bold " + rc)
        line.append(self.label, style=pal["body"] if self.closed else pal["paper"])
        if not self.closed:
            line.append("  live %ds" % self.elapsed, style=pal["heat"][2])
        heads[0].update(line)

        if closes:
            if self.closed:
                cline = Text(no_wrap=True, overflow="ellipsis")
                cline.append(pad)
                cline.append(GLYPHS["tree_close"] + " ", style=rc)
                cline.append(GLYPHS["check"] + " ", style=pal["ok"])
                cline.append(self.summary, style=pal["body"])
                cline.append("  %ds" % self.elapsed, style=pal["faint"])
                closes[0].update(cline)
                closes[0].display = True
            else:
                closes[0].display = False


class CrewFoldStrip(Static):
    """Left-aligned single-line collapsed summary of consecutive parallel lanes."""

    def __init__(self, lanes, turn_id=0, **kwargs):
        roles = ", ".join(lane.role.capitalize() for lane in lanes)
        actions = sum(max(lane.actions, 1) for lane in lanes)
        seconds = sum(lane.elapsed for lane in lanes)
        label = "  %s %s %s %d actions %s %ds  (click to expand)" % (
            GLYPHS["bullet_done"], roles, GLYPHS["dot"], actions, GLYPHS["dot"], seconds
        )
        super().__init__(label, classes="neo-crew-fold", **kwargs)
        self._lanes = list(lanes)
        self.turn_id = turn_id
        self._expanded = False

    def on_click(self):
        """Toggle visibility of the folded lanes."""
        self._expanded = not self._expanded
        for lane in self._lanes:
            lane.display = self._expanded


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


class TurnFooter(Vertical):
    """Slim, subdued turn summary: timestamp, status/duration, cost, and clickable trace."""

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
        self._stamp = local_hhmmss_cc()
        self.turn_id = turn_id

    def compose(self):
        """Compose the quiet 2-line footer beneath agent prose."""
        with Horizontal(classes="neo-footer-top"):
            yield Static("", classes="neo-footer-meta")
            yield Button("Trace: " + self._trace_id[:6] + "...", classes="neo-footer-trace")
            yield Button("copy", classes="neo-footer-link neo-rec-copy")
        with Horizontal(classes="neo-footer-links"):
            yield Button("Review changes", classes="neo-footer-link neo-rec-review")
            yield Button("Undo turn", classes="neo-footer-link neo-rec-undo")

    def on_mount(self):
        """Paint the subdued footer text."""
        self.restyle(self._palette_name)

    def restyle(self, palette_name):
        """Repaint the footer line with ``palette_name`` (no files/tests counts)."""
        self._palette_name = palette_name
        pal = get_palette(palette_name)
        glyph = GLYPHS["check"] if self._ok else GLYPHS["stop"]
        color = pal["ok"] if self._ok else pal["warn"]
        dot = " " + GLYPHS["dot"] + " "
        meta = Text(no_wrap=True, overflow="ellipsis")
        meta.append(glyph + " ", style=color)
        meta.append(self._stamp, style=pal["faint"])
        meta.append(dot + "%s %ds" % (self._status, self._duration), style=pal["muted"])
        meta.append(dot + "$%.4f" % self._turn_cost, style=pal["faint"])
        self.query_one(".neo-footer-meta", Static).update(meta)

    def on_button_pressed(self, event):
        """Handle trace copy, review, undo, and reply copy."""
        btn = event.button
        if btn.has_class("neo-footer-trace"):
            event.stop()
            self.app.copy_text_with_toast(self._trace_id, "Trace %s copied" % self._trace_id[:8])
        elif btn.has_class("neo-rec-review"):
            event.stop()
            self.app.open_review_modal()
        elif btn.has_class("neo-rec-undo"):
            event.stop()
            self.app.undo_turn(self.turn_id)
        elif btn.has_class("neo-rec-copy"):
            event.stop()
            self.app.copy_turn_reply(self.turn_id)


class ToolRow(Static):
    """Single-line top-level tool execution indicator that updates on completion."""

    def __init__(self, tool_id, name, detail="", palette_name="crimson", **kwargs):
        super().__init__("", classes="neo-tool-row", **kwargs)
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
            line.append("  " + GLYPHS["bullet_live"] + " ", style=pal["heat"][2])
        elif self._status == "ok":
            line.append("  " + GLYPHS["check"] + " ", style=pal["ok"])
        else:
            line.append("  " + GLYPHS["stop"] + " ", style=pal["error"])
        line.append(self._name, style="bold " + pal["body"])
        if self._detail:
            line.append("  " + self._detail, style=pal["muted"])
        if self._summary and self._status != "running":
            line.append("  " + GLYPHS["dot"] + "  " + self._summary, style=pal["faint"])
        self.update(line)


class NoticeLine(Static):
    """Subtle system notice for slash commands, queueing, and status messages."""

    def __init__(self, text, **kwargs):
        super().__init__(str(text or ""), classes="neo-notice-line", **kwargs)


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
