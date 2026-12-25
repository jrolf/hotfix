"""Simulated onboarding, empty state, and Review modal for Neo V2."""

from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Static

from hotfix_coder.neo_v2.kit import CenteredModal
from hotfix_coder.neo_v2.tokens import GLYPHS, PALETTES, get_palette


class OnboardingScreen(CenteredModal):
    """Four-beat simulated first-run experience: arrival, connect, proof, theme."""

    def __init__(self, settings, on_palette_preview):
        super().__init__(motion=settings.get("motion", "full"))
        self._settings = settings
        self._on_palette_preview = on_palette_preview
        self._beat = 1
        self._route_label = "Cloud (OpenRouter)"
        self._model_label = "qwen/qwen4-35b-a3b"
        self._proof_step = 0
        self._selected_palette = settings.get("palette", "crimson")

    def compose(self):
        """Compose the centered rounded onboarding shell."""
        with Vertical(id="onb-shell"):
            with Horizontal(id="onb-top"):
                yield Static("Welcome to Hotfix Coder", id="onb-title")
                yield Static("", id="onb-dots")
            yield Vertical(id="onb-body")
            with Horizontal(id="onb-footer"):
                yield Button("Skip to workspace", id="onb-skip")

    def on_mount(self):
        """Render beat 1 on entry."""
        super().on_mount()
        self._render_beat()

    def _render_beat(self):
        """Rebuild ``#onb-body`` for the current onboarding beat."""
        pal = get_palette(self._selected_palette)
        dots = "  ".join(
            GLYPHS["bullet_done"] if i < self._beat else (GLYPHS["bullet_live"] if i == self._beat else GLYPHS["heat_dim"])
            for i in range(1, 5)
        )
        self.query_one("#onb-dots", Static).update("Step %d of 4   %s" % (self._beat, dots))
        body = self.query_one("#onb-body", Vertical)
        body.remove_children()

        if self._beat == 1:
            wordmark = Text()
            wordmark.append(GLYPHS["brand"] + "  HOTFIX CODER  V2\n", style="bold " + pal["heat"][0])
            wordmark.append("Soft-charcoal workspace with a left control rail, rounded cards, and always-ready utilities.", style=pal["muted"])
            body.mount(Static(wordmark, id="onb-wordmark"))
            body.mount(Button("Get started  " + GLYPHS["arrow_right"], id="onb-next-1", classes="onb-primary-btn"))
            return

        if self._beat == 2:
            body.mount(Static("Choose how to connect your first model (simulated):", classes="rail-text"))
            cards = Horizontal(id="onb-cards")
            body.mount(cards)
            cloud = Vertical(id="onb-cloud-card", classes="onb-card")
            local = Vertical(id="onb-local-card", classes="onb-card")
            cards.mount(cloud)
            cards.mount(local)
            cloud.mount(Static("CLOUD", classes="onb-card-kicker"))
            cloud.mount(Static("OpenRouter / Frontier", classes="onb-card-name"))
            cloud.mount(Static("Fast hosted routing. Paste an API key or use the demo preset.", classes="onb-card-copy"))
            cloud.mount(Button("Use Cloud", id="onb-choose-cloud", classes="onb-primary-btn"))
            cloud.mount(Button("Paste API key", id="onb-paste-key", classes="onb-link-btn"))
            local.mount(Static("LOCAL", classes="onb-card-kicker"))
            local.mount(Static("MLX Local Server", classes="onb-card-name"))
            local.mount(Static("Simulated local endpoint on port 8080 with zero cloud egress.", classes="onb-card-copy"))
            local.mount(Button("Use Local", id="onb-choose-local", classes="onb-primary-btn"))
            local.mount(Button("Detect local server", id="onb-detect-local", classes="onb-link-btn"))
            return

        if self._beat == 3:
            body.mount(Static("Running 3-step smoke check for " + self._route_label + ":", classes="rail-text"))
            lst = Vertical(classes="onb-proof-list")
            body.mount(lst)
            steps = [
                "1. Reach endpoint (" + self._route_label + ")",
                "2. Verify tool calling (" + self._model_label + ")",
                "3. Stream hello token",
            ]
            for idx, text in enumerate(steps):
                done = idx < self._proof_step
                glyph = GLYPHS["check"] if done else GLYPHS["bullet_live"]
                color = pal["ok"] if done else pal["muted"]
                row = Text()
                row.append(glyph + "  ", style=color)
                row.append(text, style=pal["paper"] if done else pal["muted"])
                lst.mount(Static(row, classes="onb-proof-row"))
            if self._proof_step >= 3:
                body.mount(Button("Continue to theme  " + GLYPHS["arrow_right"], id="onb-next-3", classes="onb-primary-btn"))
            return

        body.mount(Static("Pick your workspace palette (live preview behind this dialog):", classes="rail-text"))
        swatches = Horizontal(id="onb-swatches")
        body.mount(swatches)
        short_names = {
            "crimson": "Crimson",
            "slate-neon": "Slate",
            "arcade": "Arcade",
        }
        for key, spec in PALETTES.items():
            cls = "onb-swatch selected" if self._selected_palette == key else "onb-swatch"
            title = short_names.get(key, key.title())
            btn = Button(title, id="onb-pal-" + key, classes=cls)
            swatches.mount(btn)
        body.mount(Button("Open workspace  " + GLYPHS["arrow_right"], id="onb-finish", classes="onb-primary-btn"))

    def _advance_proof(self):
        """Step the simulated 3-stage connection check."""
        if self._beat != 3:
            return
        self._proof_step += 1
        self._render_beat()
        if self._proof_step < 3:
            self.set_timer(0.32, self._advance_proof)

    def on_button_pressed(self, event):
        """Handle onboarding navigation and simulated choices."""
        bid = event.button.id or ""
        if bid == "onb-skip":
            self.dismiss({"skipped": True, "palette": self._selected_palette, "route": self._route_label})
        elif bid == "onb-next-1":
            self._beat = 2
            self._render_beat()
        elif bid == "onb-choose-cloud":
            self._route_label = "Cloud (OpenRouter)"
            self._model_label = "qwen/qwen4-35b-a3b"
            self._beat = 3
            self._proof_step = 0
            self._render_beat()
            self.set_timer(0.25, self._advance_proof)
        elif bid == "onb-choose-local":
            self._route_label = "Local MLX (:8080)"
            self._model_label = "mlx/qwen4-35b-4bit"
            self._beat = 3
            self._proof_step = 0
            self._render_beat()
            self.set_timer(0.25, self._advance_proof)
        elif bid == "onb-paste-key":
            body = self.query_one("#onb-body", Vertical)
            if not body.query("#onb-key-input"):
                body.mount(Input(placeholder="Paste sk-or-... and press Enter (simulated)", password=True, id="onb-key-input"))
                body.query_one("#onb-key-input", Input).focus()
        elif bid == "onb-detect-local":
            self.app.notify("Simulated: found MLX server at localhost:8080")
        elif bid == "onb-next-3":
            self._beat = 4
            self._render_beat()
        elif bid.startswith("onb-pal-"):
            self._selected_palette = bid[len("onb-pal-"):]
            self._on_palette_preview(self._selected_palette)
            for sw in self.query(".onb-swatch"):
                if sw.id == bid:
                    sw.add_class("selected")
                else:
                    sw.remove_class("selected")
        elif bid == "onb-finish":
            self.dismiss({"skipped": False, "palette": self._selected_palette, "route": self._route_label})

    def on_input_submitted(self, event):
        """Accept simulated pasted API key and proceed to proof."""
        if event.input.id == "onb-key-input" and event.value.strip():
            self._route_label = "Cloud (API key)"
            self._beat = 3
            self._proof_step = 0
            self._render_beat()
            self.set_timer(0.25, self._advance_proof)


class EmptyState(Vertical):
    """Centered rounded starter card shown before the first turn."""

    def __init__(self, on_starter, on_recent, **kwargs):
        super().__init__(id="neo-empty", **kwargs)
        self._on_starter = on_starter
        self._on_recent = on_recent

    def compose(self):
        """Compose starter buttons and recent demo sessions."""
        yield Static("What should we work on?", id="neo-empty-title")
        yield Static(
            "Try a scripted scenario below, or type any prompt in the composer.",
            id="neo-empty-lead",
        )
        with Horizontal(id="neo-starters"):
            yield Button("Fix retry backoff + tests", id="starter-retry", classes="neo-starter-btn")
            yield Button("Refactor auth middleware", id="starter-question", classes="neo-starter-btn")
        yield Static("RECENT SESSIONS (DEMO)", classes="rail-heading")
        yield Button("auth-refresh-race   yesterday   4 files", id="recent-auth", classes="neo-recent-btn")
        yield Button("sqlite-wal-checkpoint   3 days ago   2 files", id="recent-sqlite", classes="neo-recent-btn")

    def on_button_pressed(self, event):
        """Dispatch starter or recent session clicks."""
        bid = event.button.id or ""
        if bid == "starter-retry":
            event.stop()
            self._on_starter("retry")
        elif bid == "starter-question":
            event.stop()
            self._on_starter("question")
        elif bid.startswith("recent-"):
            event.stop()
            self._on_recent(str(event.button.label))


class ReviewModal(CenteredModal):
    """Centered two-pane diff review modal: files on the left, tinted diff on the right."""

    def __init__(self, diffs, initial_path=None, palette_name="crimson", motion="full"):
        super().__init__(motion=motion)
        self._diffs = list(diffs)
        self._selected = initial_path or (self._diffs[0]["path"] if self._diffs else None)
        self._palette_name = palette_name

    def compose(self):
        """Compose file list, diff pane, and Back button."""
        with Vertical(classes="modal-shell-wide"):
            yield Static("Review Changes", classes="modal-title")
            with Horizontal(id="rev-body"):
                with VerticalScroll(id="rev-files"):
                    for idx, item in enumerate(self._diffs):
                        cls = "modal-row active" if item["path"] == self._selected else "modal-row"
                        label = "%s (+%d -%d)" % (item["path"].split("/")[-1], item["added"], item["removed"])
                        btn = Button(label, id="rev-file-%d" % idx, classes=cls)
                        btn._diff_path = item["path"]
                        yield btn
                yield VerticalScroll(id="rev-diff-pane")
            with Horizontal(classes="modal-footer"):
                yield Button("Back", id="rev-back", classes="modal-close-btn")

    def on_mount(self):
        """Paint the selected file diff on open."""
        super().on_mount()
        self._paint_diff()

    def _paint_diff(self):
        """Render the currently selected diff into ``#rev-diff-pane``."""
        pane = self.query_one("#rev-diff-pane", VerticalScroll)
        pane.remove_children()
        pal = get_palette(self._palette_name)
        target = next((d for d in self._diffs if d["path"] == self._selected), None)
        if target is None:
            pane.mount(Static("No file changes in this turn yet.", classes="rail-muted"))
            return
        pane.mount(Static(target["path"], classes="modal-title"))
        lines = Text()
        for idx, (lineno, sign, code) in enumerate(target["hunks"]):
            if idx:
                lines.append("\n")
            lines.append("%4s " % lineno, style=pal["faint"])
            if sign == "+":
                lines.append("+ " + code, style="%s on %s" % (pal["diff_add_fg"], pal["diff_add_bg"]))
            else:
                lines.append("- " + code, style="%s on %s" % (pal["diff_del_fg"], pal["diff_del_bg"]))
        pane.mount(Static(lines))

    def on_button_pressed(self, event):
        """Switch selected file or close the review modal."""
        if event.button.id == "rev-back":
            self.dismiss(None)
        elif hasattr(event.button, "_diff_path"):
            self._selected = event.button._diff_path
            for btn in self.query("#rev-files Button"):
                if getattr(btn, "_diff_path", None) == self._selected:
                    btn.add_class("active")
                else:
                    btn.remove_class("active")
            self._paint_diff()
