"""Left-hand control rail for Neo V2: Session, Model, Context, Cost, Crew, and Changes."""

from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Static

from hotfix_coder.neo_v2.kit import CountingNumber, NeoGauge
from hotfix_coder.neo_v2.tokens import GLYPHS, get_palette, role_color


def _fmt_dollars(val):
    """Format a dollar value to three decimals."""
    return "$%.3f" % val


def _fmt_tokens(val):
    """Format a token count in ``k`` when >= 1000."""
    n = int(round(val))
    if n >= 1000:
        return "%.1fk" % (n / 1000.0)
    return str(n)


def _sparkline(values):
    """Render a compact 1-line Unicode sparkline from numeric values."""
    bars = GLYPHS["spark"]
    if not values:
        return bars[0] * 10
    hi = max(values) or 1.0
    out = []
    for val in values[-12:]:
        idx = min(len(bars) - 1, max(0, int((val / hi) * (len(bars) - 1))))
        out.append(bars[idx])
    return "".join(out)


class NeoRail(VerticalScroll):
    """Live left-hand control rail sharing state with the transcript."""

    def compose(self):
        """Compose the six stacked rail sections."""
        with Vertical(classes="rail-section"):
            yield Static("SESSION", classes="rail-heading")
            yield Static("", id="rail-session-info", classes="rail-text")

        with Vertical(classes="rail-section"):
            yield Static("MODEL", classes="rail-heading")
            yield Button("", id="rail-model-btn", classes="rail-btn")
            yield Button("", id="rail-think-btn", classes="rail-btn")

        with Vertical(classes="rail-section"):
            yield Static("CONTEXT", classes="rail-heading")
            yield NeoGauge(id="rail-context-gauge")
            yield CountingNumber(lambda v: "%s / 128k" % _fmt_tokens(v), 0, id="rail-context-nums", classes="rail-muted")

        with Vertical(classes="rail-section"):
            yield Static("COST", classes="rail-heading")
            yield CountingNumber(_fmt_dollars, 0.0, id="rail-cost-num", classes="rail-text")
            yield Static("", id="rail-cost-spark", classes="rail-spark")

        with Vertical(classes="rail-section"):
            yield Static("CREW", classes="rail-heading")
            yield Vertical(id="rail-crew-list")

        with Vertical(classes="rail-section"):
            yield Static("CHANGES", classes="rail-heading")
            yield Vertical(id="rail-files-list")
            with Horizontal(classes="rail-action-row"):
                yield Button("Review all", id="rail-review-btn", classes="rail-mini-btn")
                yield Button("Undo turn", id="rail-undo-btn", classes="rail-mini-btn")

    def refresh_from_state(self, state, palette_name="crimson", motion="full"):
        """Update every rail widget from the shared demo state dict."""
        pal = get_palette(palette_name)
        dot = " " + GLYPHS["dot"] + " "
        self.query_one("#rail-session-info", Static).update(
            state["session_title"] + "\n" + state["branch"] + dot + "%ds" % state["elapsed_total"]
        )
        self.query_one("#rail-model-btn", Button).label = state["model"] + "  " + GLYPHS["caret"]
        self.query_one("#rail-think-btn", Button).label = "Think: " + state["thinking"] + "  " + GLYPHS["caret"]
        self.query_one("#rail-context-gauge", NeoGauge).set_usage(
            state["tokens_used"], state["tokens_limit"], palette_name
        )
        self.query_one("#rail-context-nums", CountingNumber).set_value(state["tokens_used"], motion=motion)
        self.query_one("#rail-cost-num", CountingNumber).set_value(state["cost_total"], motion=motion)
        self.query_one("#rail-cost-spark", Static).update(_sparkline(state["cost_history"]))

        crew_box = self.query_one("#rail-crew-list", Vertical)
        crew_box.remove_children()
        if not state["crew"]:
            crew_box.mount(Static("Idle", classes="rail-muted"))
        else:
            for member in state["crew"]:
                rc = role_color(member["role"])
                row = Text(no_wrap=True, overflow="ellipsis")
                mark = GLYPHS["bullet_done"] if member["done"] else GLYPHS["bullet_live"]
                row.append(mark + " ", style=rc)
                row.append(member["role"].capitalize(), style=pal["body"])
                row.append("  %s" % member["status"], style=pal["faint"])
                crew_box.mount(Static(row, classes="rail-text"))

        files_box = self.query_one("#rail-files-list", Vertical)
        files_box.remove_children()
        if not state["files"]:
            files_box.mount(Static("No edits yet", classes="rail-muted"))
        else:
            for f in state["files"]:
                row = Text(no_wrap=True, overflow="ellipsis")
                row.append(f["path"].split("/")[-1], style=pal["body"])
                row.append(" +%d -%d" % (f["added"], f["removed"]), style=pal["ok"])
                files_box.mount(Static(row, classes="rail-text"))

    def on_button_pressed(self, event):
        """Route rail button clicks to the app's centered modal handlers."""
        bid = event.button.id or ""
        if bid == "rail-model-btn":
            event.stop()
            self.app.open_model_modal()
        elif bid == "rail-think-btn":
            event.stop()
            self.app.open_think_modal()
        elif bid == "rail-review-btn":
            event.stop()
            self.app.open_review_modal()
        elif bid == "rail-undo-btn":
            event.stop()
            self.app.undo_last_turn()
