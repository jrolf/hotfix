"""Tight left-hand control rail for Neo V3: MODEL, CONTEXT, COST, CREW, CHANGES."""

from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Static

from hotfix_coder.neo_v3.kit import CountingNumber, NeoGauge
from hotfix_coder.neo_v3.tokens import GLYPHS, get_palette, role_color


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


class _RailLink(Static):
    """Left-aligned clickable rail row."""

    def __init__(self, label, action_name, **kwargs):
        super().__init__(label, classes="rail-link", **kwargs)
        self._action_name = action_name

    def on_click(self):
        """Invoke the paired app action."""
        fn = getattr(self.app, self._action_name, None)
        if callable(fn):
            fn()


class NeoRail(VerticalScroll):
    """Compact left-hand control rail with zero dead vertical gaps."""

    def compose(self):
        """Compose the five tight ``height: auto`` rail sections."""
        with Vertical(classes="rail-section"):
            yield Static("MODEL", classes="rail-heading")
            yield _RailLink("", "open_model_modal", id="rail-model-link")
            yield _RailLink("", "open_think_modal", id="rail-think-link")

        with Vertical(classes="rail-section"):
            yield Static("CONTEXT", classes="rail-heading")
            yield NeoGauge(id="rail-context-gauge")
            yield CountingNumber(lambda v: "%s / 128k" % _fmt_tokens(v), 0, id="rail-context-nums", classes="rail-muted")

        with Vertical(classes="rail-section"):
            yield Static("COST", classes="rail-heading")
            with Horizontal(classes="rail-row"):
                yield CountingNumber(_fmt_dollars, 0.0, id="rail-cost-num", classes="rail-row")
                yield Static("", id="rail-cost-spark", classes="rail-spark")

        with Vertical(classes="rail-section"):
            yield Static("CREW", classes="rail-heading")
            yield Vertical(id="rail-crew-list", classes="rail-list")

        with Vertical(classes="rail-section"):
            yield Static("CHANGES", classes="rail-heading")
            yield Vertical(id="rail-files-list", classes="rail-list")
            with Horizontal(classes="rail-action-row"):
                yield Button("Review", id="rail-review-btn", classes="rail-mini-btn")
                yield Button("Undo", id="rail-undo-btn", classes="rail-mini-btn")

    def refresh_from_state(self, state, palette_name="crimson", motion="full"):
        """Update every rail widget from the shared demo state dict."""
        pal = get_palette(palette_name)
        self.query_one("#rail-model-link", _RailLink).update(state["model"] + "  " + GLYPHS["caret"])
        self.query_one("#rail-think-link", _RailLink).update("Think: " + state["thinking"] + "  " + GLYPHS["caret"])
        self.query_one("#rail-context-gauge", NeoGauge).set_usage(
            state["tokens_used"], state["tokens_limit"], palette_name
        )
        self.query_one("#rail-context-nums", CountingNumber).set_value(state["tokens_used"], motion=motion)
        self.query_one("#rail-cost-num", CountingNumber).set_value(state["cost_total"], motion=motion)
        self.query_one("#rail-cost-spark", Static).update("  " + _sparkline(state["cost_history"]))

        crew_box = self.query_one("#rail-crew-list", Vertical)
        crew_box.remove_children()
        if not state["crew"]:
            crew_box.mount(Static("Idle", classes="rail-muted"))
        else:
            for member in state["crew"]:
                rc = role_color(member["role"])
                indent = "  " * int(member.get("depth", 0))
                row = Text(no_wrap=True, overflow="ellipsis")
                mark = GLYPHS["bullet_done"] if member["done"] else GLYPHS["bullet_live"]
                row.append(indent + mark + " ", style=rc)
                row.append(member["role"].capitalize(), style=pal["body"])
                row.append("  %s" % member["status"], style=pal["faint"])
                crew_box.mount(Static(row, classes="rail-row"))

        files_box = self.query_one("#rail-files-list", Vertical)
        files_box.remove_children()
        if not state["files"]:
            files_box.mount(Static("No edits yet", classes="rail-muted"))
        else:
            for f in state["files"]:
                name = f["path"].split("/")[-1]
                counts = "+%d -%d" % (f["added"], f["removed"])
                pad = max(1, 26 - len(name) - len(counts))
                row = Text(no_wrap=True, overflow="ellipsis")
                row.append(name + (" " * pad), style=pal["body"])
                row.append(counts, style=pal["ok"])
                files_box.mount(Static(row, classes="rail-row"))

    def on_button_pressed(self, event):
        """Route Review and Undo button clicks."""
        bid = event.button.id or ""
        if bid == "rail-review-btn":
            event.stop()
            self.app.open_review_modal()
        elif bid == "rail-undo-btn":
            event.stop()
            self.app.undo_last_turn()
