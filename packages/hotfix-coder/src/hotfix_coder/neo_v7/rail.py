"""Enriched left-hand control rail for Neo V4: MODEL, CONTEXT, DIAGNOSTICS, COST, TEAM, CHANGES."""

from rich.cells import cell_len
from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Static

from hotfix_coder.neo_v7.i18n import localized, t
from hotfix_coder.neo_v7.kit import CountingNumber, NeoGauge, full_file_path
from hotfix_coder.neo_v7.tokens import GLYPHS, get_palette, model_chip_label, role_color, status_glyph, think_chip_label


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


def _provider_for_model(state):
    """Return provider label from ``state``."""
    prov = str(state.get("provider") or "").strip()
    if prov:
        return prov
    model_id = str(state.get("model") or "")
    if model_id.startswith("mlx/"):
        return "mlx"
    if model_id.startswith("ollama/"):
        return "ollama"
    return "openrouter"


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


class _RailFileRow(Static):
    """One CHANGES row. A click reveals that file; hover shows the full path."""

    def __init__(self, row, path, full_path, **kwargs):
        super().__init__(row, classes="rail-row rail-file-row", **kwargs)
        self._path = path
        self.tooltip = full_path

    def on_click(self):
        """Reveal this file in the system file manager."""
        reveal = getattr(self.app, "reveal_file", None)
        if callable(reveal):
            reveal(self._path)


class NeoRail(VerticalScroll):
    """Compact left-hand control rail with zero dead vertical gaps and clean diagnostics."""

    def compose(self):
        """Compose the tight ``height: auto`` rail sections."""
        with Vertical(classes="rail-section"):
            yield localized(Static("", classes="rail-heading"), "SESSION")
            yield _RailLink("", "confirm_new_chat", id="rail-new-link")
            yield _RailLink("", "open_resume_modal", id="rail-resume-link")

        with Vertical(classes="rail-section"):
            yield localized(Static("", classes="rail-heading"), "ROUTINES")
            yield localized(_RailLink("", "open_routines", id="rail-routines-link"), "Dashboard")

        with Vertical(classes="rail-section"):
            yield localized(Static("", classes="rail-heading"), "MODEL")
            yield _RailLink("", "open_model_modal", id="rail-model-link")
            yield _RailLink("", "open_think_modal", id="rail-think-link")

        with Vertical(classes="rail-section"):
            yield localized(Static("", classes="rail-heading"), "CONTEXT")
            yield NeoGauge(id="rail-context-gauge")
            yield CountingNumber(lambda v: "%s / 128k" % _fmt_tokens(v), 0, id="rail-context-nums", classes="rail-muted")
            yield Static("", id="rail-context-free", classes="rail-muted")

        with Vertical(classes="rail-section"):
            yield localized(Static("", classes="rail-heading"), "DIAGNOSTICS")
            yield Static("", id="rail-diag-status", classes="rail-row")
            yield Static("", id="rail-diag-session", classes="rail-muted")
            yield Static("", id="rail-diag-route", classes="rail-muted")

        with Vertical(classes="rail-section", id="rail-cost-section"):
            yield localized(Static("", classes="rail-heading"), "COST")
            with Horizontal(classes="rail-row"):
                yield CountingNumber(_fmt_dollars, 0.0, id="rail-cost-num", classes="rail-row")
                yield Static("", id="rail-cost-spark", classes="rail-spark")
            yield Static("", id="rail-cost-avg", classes="rail-muted")

        with Vertical(classes="rail-section"):
            yield localized(Static("", classes="rail-heading"), "TEAM")
            # One Static rebuilt as text (not a row widget per member), so the app's
            # animation clock can turn the spinners without remounting anything.
            yield Static("", id="rail-team-list", classes="rail-list")

        with Vertical(classes="rail-section"):
            yield localized(Static("", classes="rail-heading"), "CHANGES")
            yield Vertical(id="rail-files-list", classes="rail-list")
            with Horizontal(classes="rail-action-row"):
                yield localized(Button("", id="rail-undo-btn", classes="rail-mini-btn"), "Undo")

    def refresh_from_state(self, state, palette_name="crimson", motion="full"):
        """Update every rail widget from the shared demo state dict."""
        pal = get_palette(palette_name)
        self.query_one("#rail-new-link", _RailLink).update(t("New chat"))
        self.query_one("#rail-resume-link", _RailLink).update(t("Resume a session"))
        self.query_one("#rail-model-link", _RailLink).update(
            model_chip_label(state) + "  " + GLYPHS["caret"]
        )
        self.query_one("#rail-think-link", _RailLink).update(
            think_chip_label(state) + "  " + GLYPHS["caret"]
        )

        used = int(state["tokens_used"])
        limit = max(int(state["tokens_limit"]), 1)
        free = max(limit - used, 0)
        self.query_one("#rail-context-gauge", NeoGauge).set_usage(used, limit, palette_name)
        self.query_one("#rail-context-nums", CountingNumber).set_value(used, motion=motion)
        self.query_one("#rail-context-free", Static).update(t("%(tokens)s headroom", tokens=_fmt_tokens(free)))

        running = bool(state.get("running"))
        status_line = Text(no_wrap=True)
        if running:
            status_line.append(GLYPHS["bullet_live"] + " ", style=pal["heat"][2])
            status_line.append(t("Streaming"), style=pal["paper"])
        else:
            status_line.append(GLYPHS["bullet_done"] + " ", style=pal["ok"])
            status_line.append(t("Ready"), style=pal["body"])
        self.query_one("#rail-diag-status", Static).update(status_line)

        turns = int(state.get("turns", 0))
        elapsed = str(state.get("session_elapsed", "00:00"))
        self.query_one("#rail-diag-session", Static).update(
            t("%(count)d turns", count=turns) + "  " + GLYPHS["dot"] + "  " + elapsed
        )
        provider = _provider_for_model(state)
        self.query_one("#rail-diag-route", Static).update(t("Provider: %(name)s", name=provider))

        cost_known = bool(state.get("session_cost_known", True))
        self.query_one("#rail-cost-section").display = cost_known
        if cost_known:
            self.query_one("#rail-cost-num", CountingNumber).set_value(state["cost_total"], motion=motion)
            self.query_one("#rail-cost-spark", Static).update("  " + _sparkline(state["cost_history"]))
            avg = (state["cost_total"] / float(turns)) if turns > 0 else 0.0
            self.query_one("#rail-cost-avg", Static).update(t("Avg/turn: %(amount)s", amount="$%.4f" % avg))

        self.paint_team(state, palette_name, motion)

        files_box = self.query_one("#rail-files-list", Vertical)
        files_box.remove_children()
        if not state["files"]:
            files_box.mount(Static(t("No edits yet"), classes="rail-muted"))
        else:
            cwd = str(state.get("cwd") or ".")
            for f in state["files"]:
                path = str(f.get("path") or "")
                name = path.split("/")[-1]
                counts = "+%d -%d" % (f["added"], f["removed"])
                pad = max(1, 26 - cell_len(name) - cell_len(counts))
                row = Text(no_wrap=True, overflow="ellipsis")
                row.append(name + (" " * pad), style=pal["body"])
                row.append(counts, style=pal["ok"])
                files_box.mount(_RailFileRow(row, path, full_file_path(path, cwd)))

    def paint_team(self, state, palette_name="crimson", motion="full"):
        """Paint the TEAM list: a spinner per running member, a check (or square) per finished one.

        Example row while running: ``\u280b Scout  Scan auth.py``; when done:
        ``\u2713 Scout  mapped tests/``. ``Idle`` when no specialist has run yet.
        """
        pal = get_palette(palette_name)
        team = state["team"]
        if not team:
            self.query_one("#rail-team-list", Static).update(Text(t("Idle"), style=pal["muted"]))
            return
        text = Text(no_wrap=True, overflow="ellipsis")
        for index, member in enumerate(team):
            if index:
                text.append("\n")
            if not member["done"]:
                status = "running"
            else:
                status = "ok" if member.get("ok", True) else "failed"
            glyph_color = {"running": role_color(member["role"]), "ok": pal["ok"]}.get(status, pal["warn"])
            indent = "  " * int(member.get("depth", 0))
            text.append(indent + status_glyph(status, motion=motion) + " ", style=glyph_color)
            text.append(member["role"].capitalize(), style=pal["body"])
            text.append("  %s" % member["status"], style=pal["faint"])
        self.query_one("#rail-team-list", Static).update(text)

    def on_button_pressed(self, event):
        """Route the Undo button click."""
        bid = event.button.id or ""
        if bid == "rail-undo-btn":
            event.stop()
            self.app.undo_last_turn()
