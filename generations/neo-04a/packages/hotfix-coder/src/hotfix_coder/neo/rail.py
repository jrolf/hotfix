"""Six-section right HUD rail for Neo: Session, Model, Context, Cost, Crew, Changes."""

from rich.text import Text
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Sparkline, Static

from hotfix_coder.neo.kit import CountingNumber, NeoGauge
from hotfix_coder.neo.tokens import GLYPHS, get_palette, role_color


class NeoRail(Vertical):
    """Side HUD displaying live session, model, context, cost, crew, and changed files."""

    def compose(self):
        """Compose the six rail sections with their resting empty states."""
        with Vertical(classes="rail-section"):
            yield Static("SESSION", classes="rail-heading")
            yield Button("New session", id="rail-session-btn", classes="rail-btn")
            yield Static("hotfix-harness · main", id="rail-branch", classes="rail-muted")

        with Vertical(classes="rail-section"):
            yield Static("MODEL", classes="rail-heading")
            yield Button("DeepSeek V4.1 Flash " + GLYPHS["caret"], id="rail-model-btn", classes="rail-btn")
            yield Button("Thinking: medium " + GLYPHS["caret"], id="rail-think-btn", classes="rail-btn")

        with Vertical(classes="rail-section"):
            yield Static("CONTEXT", classes="rail-heading")
            yield NeoGauge(id="rail-context-gauge")
            yield Button("0k of 128k", id="rail-context-btn", classes="rail-btn")

        with Vertical(classes="rail-section"):
            yield Static("COST", classes="rail-heading")
            yield CountingNumber(lambda v: "$%.3f this turn" % v, initial=0.0, id="rail-turn-cost", classes="rail-text")
            yield CountingNumber(lambda v: "$%.3f session" % v, initial=0.0, id="rail-sess-cost", classes="rail-muted")
            yield Sparkline([0.0, 0.0], id="rail-cost-spark", classes="rail-spark")

        with Vertical(classes="rail-section"):
            yield Static("CREW", classes="rail-heading")
            yield Vertical(id="rail-crew-list")

        with Vertical(classes="rail-section"):
            yield Static("CHANGES", classes="rail-heading")
            yield Vertical(id="rail-changes-list")

    def refresh_from_state(self, state, variant):
        """Sync all six rail sections from ``state`` and ``variant``."""
        pal_name = variant["palette"]
        motion = variant["motion"]
        pal = get_palette(pal_name)

        self.query_one("#rail-session-btn", Button).label = state["session_title"]
        self.query_one("#rail-branch", Static).update("%s %s %s" % (state["workspace"], GLYPHS["dot"], state["branch"]))
        self.query_one("#rail-model-btn", Button).label = "%s %s" % (state["model"], GLYPHS["caret"])
        self.query_one("#rail-think-btn", Button).label = "Thinking: %s %s" % (state["thinking"], GLYPHS["caret"])

        used = int(state["context_used"])
        limit = int(state["context_limit"])
        self.query_one("#rail-context-gauge", NeoGauge).set_usage(used, limit, pal_name)
        self.query_one("#rail-context-btn", Button).label = "%dk of %dk" % (used // 1000, limit // 1000)

        self.query_one("#rail-turn-cost", CountingNumber).set_value(state["turn_cost"], motion=motion)
        self.query_one("#rail-sess-cost", CountingNumber).set_value(state["session_cost"], motion=motion)
        spark_data = list(state["cost_history"])
        if len(spark_data) < 2:
            spark_data = [0.0] + spark_data
        self.query_one("#rail-cost-spark", Sparkline).data = spark_data

        crew_box = self.query_one("#rail-crew-list", Vertical)
        crew_box.remove_children()
        if not state["crew"]:
            crew_box.mount(Static("No specialists active", classes="rail-muted"))
        else:
            for item in state["crew"]:
                rc = role_color(item["role"])
                live = item["status"] == "live"
                glyph = GLYPHS["bullet_live"] if live else GLYPHS["bullet_done"]
                line = Text(no_wrap=True)
                line.append(glyph + " ", style=rc)
                line.append("%-9s " % item["role"].capitalize(), style="bold " + rc)
                line.append("live" if live else "done  %ds" % item["duration"], style=pal["heat"][2] if live else pal["faint"])
                btn = Button(line, classes="rail-btn rail-crew-row")
                btn._lane_id = item["id"]
                crew_box.mount(btn)

        changes_box = self.query_one("#rail-changes-list", Vertical)
        changes_box.remove_children()
        if not state["changes"]:
            changes_box.mount(Static("No changes yet", classes="rail-muted"))
        else:
            for ch in state["changes"]:
                line = Text(no_wrap=True)
                line.append("%-18s " % ch["path"][:18], style=pal["paper"])
                line.append("+%d " % ch["added"], style=pal["ok"])
                line.append("-%d" % ch["removed"], style=pal["error"])
                btn = Button(line, classes="rail-btn rail-file-row")
                btn._file_path = ch["path"]
                changes_box.mount(btn)
            row = Horizontal(classes="rail-action-row")
            changes_box.mount(row)
            row.mount(Button("Review all", id="rail-review-all", classes="rail-mini-btn"))
            row.mount(Button("Undo turn", id="rail-undo-turn", classes="rail-mini-btn"))
