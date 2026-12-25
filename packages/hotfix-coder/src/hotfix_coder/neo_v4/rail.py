"""Enriched left-hand control rail for Neo V4: MODEL, CONTEXT, DIAGNOSTICS, COST, CREW, CHANGES."""

from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Static

from hotfix_coder.neo_v4.kit import CountingNumber, NeoGauge
from hotfix_coder.neo_v4.tokens import GLYPHS, MODELS, get_palette, role_color


def _fmt_dollars(val):
    """Format a dollar value to four decimals, keeping trailing zeros."""
    return "$%.4f" % val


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


def _provider_for_model(model_id):
    """Return provider label for ``model_id``."""
    for entry in MODELS:
        if entry["id"] == model_id:
            return entry["provider"]
    if model_id.startswith("mlx/"):
        return "MLX :8080"
    if model_id.startswith("ollama/"):
        return "Ollama :11434"
    return "Custom"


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
    """Compact left-hand control rail with zero dead vertical gaps and clean diagnostics."""

    def compose(self):
        """Compose the six tight ``height: auto`` rail sections."""
        with Vertical(classes="rail-section"):
            yield Static("MODEL", classes="rail-heading")
            yield _RailLink("", "open_model_modal", id="rail-model-link")
            yield _RailLink("", "open_think_modal", id="rail-think-link")

        with Vertical(classes="rail-section"):
            yield Static("CONTEXT", classes="rail-heading")
            yield NeoGauge(id="rail-context-gauge")
            yield CountingNumber(lambda v: "%s / 128k" % _fmt_tokens(v), 0, id="rail-context-nums", classes="rail-muted")
            yield Static("", id="rail-context-free", classes="rail-muted")

        with Vertical(classes="rail-section"):
            yield Static("DIAGNOSTICS", classes="rail-heading")
            yield Static("", id="rail-diag-status", classes="rail-row")
            yield Static("", id="rail-diag-session", classes="rail-muted")
            yield Static("", id="rail-diag-route", classes="rail-muted")

        with Vertical(classes="rail-section"):
            yield Static("COST", classes="rail-heading")
            with Horizontal(classes="rail-row"):
                yield CountingNumber(_fmt_dollars, 0.0, id="rail-cost-num", classes="rail-row")
                yield Static("", id="rail-cost-spark", classes="rail-spark")
            yield Static("", id="rail-cost-avg", classes="rail-muted")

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

        used = int(state["tokens_used"])
        limit = max(int(state["tokens_limit"]), 1)
        free = max(limit - used, 0)
        self.query_one("#rail-context-gauge", NeoGauge).set_usage(used, limit, palette_name)
        self.query_one("#rail-context-nums", CountingNumber).set_value(used, motion=motion)
        self.query_one("#rail-context-free", Static).update("%s headroom" % _fmt_tokens(free))

        running = bool(state.get("running"))
        status_line = Text(no_wrap=True)
        if running:
            status_line.append(GLYPHS["bullet_live"] + " ", style=pal["heat"][2])
            status_line.append("Streaming", style=pal["paper"])
        else:
            status_line.append(GLYPHS["bullet_done"] + " ", style=pal["ok"])
            status_line.append("Ready", style=pal["body"])
        self.query_one("#rail-diag-status", Static).update(status_line)

        turns = int(state.get("turns", 0))
        elapsed = str(state.get("session_elapsed", "00:00"))
        self.query_one("#rail-diag-session", Static).update("%d turns  %s  %s" % (turns, GLYPHS["dot"], elapsed))
        provider = _provider_for_model(state["model"])
        latency = int(state.get("latency_ms", 142))
        self.query_one("#rail-diag-route", Static).update("%s  %s  %dms" % (provider, GLYPHS["dot"], latency))

        self.query_one("#rail-cost-num", CountingNumber).set_value(state["cost_total"], motion=motion)
        self.query_one("#rail-cost-spark", Static).update("  " + _sparkline(state["cost_history"]))
        avg = (state["cost_total"] / float(turns)) if turns > 0 else 0.0
        self.query_one("#rail-cost-avg", Static).update("Avg/turn: $%.4f" % avg)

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
