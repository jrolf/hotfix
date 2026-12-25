"""Simulated first-run onboarding sequence and workspace empty state for Neo."""

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from hotfix_coder.neo.tokens import GLYPHS, PALETTES, get_palette

WORDMARK_LINES = [
    "\u2588 \u2588 \u2588\u2580\u2588 \u2580\u2588\u2580 \u2588\u2580\u2580 \u2588 \u2580\u2584\u2580",
    "\u2588\u2580\u2588 \u2588 \u2588  \u2588  \u2588\u2580  \u2588 \u2584\u2580\u2584",
    "\u2580 \u2580 \u2580\u2580\u2580  \u2580  \u2580   \u2580 \u2580 \u2580",
]


class SwatchButton(Button):
    """Palette swatch button that previews the theme on hover."""

    def __init__(self, palette_name, label, on_preview, **kwargs):
        super().__init__(label, **kwargs)
        self.palette_name = palette_name
        self._on_preview = on_preview

    def on_enter(self):
        """Preview this palette live while the pointer hovers over the swatch."""
        if callable(self._on_preview):
            self._on_preview(self.palette_name)


class OnboardingScreen(ModalScreen):
    """Four-beat simulated first-run experience: arrival, connect, proof, theme."""

    BINDINGS = [
        Binding("escape", "skip_onboarding", "Skip", priority=True),
    ]

    def __init__(self, palette_name="ember", motion="full", speed=1.0, on_palette=None, on_complete=None):
        super().__init__()
        self._palette_name = palette_name
        self._motion = motion
        self._speed = max(float(speed or 1.0), 0.1)
        self._on_palette = on_palette
        self._on_complete = on_complete
        self._beat = 0
        self._arrival_phase = 0
        self._arrival_timer = None
        self._proof_step = 0
        self._proof_timer = None
        self._selected_provider = "OpenRouter (DeepSeek V4.1 Flash)"

    def compose(self):
        """Compose the centered onboarding shell."""
        with Vertical(id="onb-shell"):
            with Horizontal(id="onb-top"):
                yield Static("", id="onb-title")
                yield Static("", id="onb-dots")
            yield Vertical(id="onb-body")
            with Horizontal(id="onb-footer"):
                yield Button("Skip for now", id="onb-skip")

    def on_mount(self):
        """Start Beat 0 arrival animation (or jump to Beat 1 in ``off`` motion)."""
        if self._motion == "off":
            self.jump_to_beat(1)
        else:
            self.jump_to_beat(0)

    def jump_to_beat(self, beat):
        """Switch directly to ``beat`` (0..3) and rebuild its body."""
        if self._arrival_timer is not None:
            self._arrival_timer.stop()
            self._arrival_timer = None
        if self._proof_timer is not None:
            self._proof_timer.stop()
            self._proof_timer = None
        self._beat = int(beat)
        body = self.query_one("#onb-body", Vertical)
        body.remove_children()
        title = self.query_one("#onb-title", Static)
        dots = self.query_one("#onb-dots", Static)
        skip = self.query_one("#onb-skip", Button)

        if self._beat == 0:
            title.update("")
            dots.update("")
            skip.label = "Press any key or click to continue"
            body.mount(Static("", id="onb-wordmark"))
            self._arrival_phase = 0
            self._paint_wordmark()
            self._arrival_timer = self.set_interval(0.08 / self._speed, self._advance_arrival)
        elif self._beat == 1:
            title.update("Connect a model")
            dots.update(self._dots_text(1))
            skip.label = "Skip for now"
            self._mount_connect(body)
        elif self._beat == 2:
            title.update("Verifying connection")
            dots.update(self._dots_text(2))
            skip.label = "Skip for now"
            self._mount_proof(body)
        else:
            title.update("Make it yours")
            dots.update(self._dots_text(3))
            skip.label = "Skip for now"
            self._mount_themes(body)

    def _dots_text(self, active):
        """Return the three-dot progress string."""
        return " ".join(GLYPHS["dot_on"] if i == active else GLYPHS["dot_off"] for i in (1, 2, 3))

    def _paint_wordmark(self):
        """Render the block-character wordmark with a sweeping heat gradient."""
        pal = get_palette(self._palette_name)
        heat = pal["heat"]
        art = Text(justify="center")
        for row_idx, line in enumerate(WORDMARK_LINES):
            if row_idx:
                art.append("\n")
            for col_idx, ch in enumerate(line):
                idx = min(len(heat) - 1, max(0, (col_idx + self._arrival_phase) % (len(heat) * 2) // 2))
                art.append(ch, style="bold " + heat[idx])
        art.append("\n\nthe coding agent that shows its work", style=pal["muted"])
        for wm in self.query("#onb-wordmark"):
            wm.update(art)

    def _advance_arrival(self):
        """Sweep the wordmark gradient once, then advance to Beat 1."""
        self._arrival_phase += 1
        self._paint_wordmark()
        if self._arrival_phase >= 8:
            self.jump_to_beat(1)

    def _mount_connect(self, body):
        """Mount the Cloud and Local model cards."""
        cards = Horizontal(id="onb-cards")
        body.mount(cards)
        cloud = Vertical(id="onb-cloud-card", classes="onb-card")
        local = Vertical(id="onb-local-card", classes="onb-card")
        cards.mount(cloud)
        cards.mount(local)

        cloud.mount(Static("CLOUD", classes="onb-card-kicker"))
        cloud.mount(Static("OpenRouter", classes="onb-card-name"))
        cloud.mount(Static("One key, every major model.\nStarts on DeepSeek V4.1 Flash.", classes="onb-card-copy"))
        cloud.mount(Button("Sign in with OpenRouter", id="onb-or-signin", classes="onb-primary-btn"))
        cloud.mount(Button("I have a key", id="onb-or-havekey", classes="onb-link-btn"))

        local.mount(Static("LOCAL   " + GLYPHS["bullet_done"] + " LIVE", classes="onb-card-kicker"))
        local.mount(Static("MLX server on this Mac", classes="onb-card-name"))
        local.mount(Static("Found at localhost:8080\nserving qwen4-35b", classes="onb-card-copy"))
        local.mount(Button("Use this server", id="onb-local-use", classes="onb-primary-btn"))
        local.mount(Static("Simulated detection (demo)", classes="rail-muted"))

    def _mount_proof(self, body):
        """Mount the three-step verification checklist."""
        lst = Vertical(id="onb-proof-list")
        body.mount(lst)
        lst.mount(Static("  Checking key...", id="onb-p1", classes="onb-proof-row"))
        lst.mount(Static("  Checking model route...", id="onb-p2", classes="onb-proof-row"))
        lst.mount(Static("  Measuring first token...", id="onb-p3", classes="onb-proof-row"))
        btn = Button("Continue", id="onb-continue", classes="onb-primary-btn")
        btn.disabled = True
        body.mount(btn)
        self._proof_step = 0
        self._proof_timer = self.set_interval(0.25 / self._speed, self._advance_proof)

    def _advance_proof(self):
        """Tick the three proof rows green in sequence."""
        pal = get_palette(self._palette_name)
        self._proof_step += 1
        checks = [
            ("#onb-p1", "Key accepted"),
            ("#onb-p2", "%s is reachable" % self._selected_provider),
            ("#onb-p3", "First token in 0.4 s"),
        ]
        if self._proof_step <= len(checks):
            sel, msg = checks[self._proof_step - 1]
            line = Text()
            line.append(GLYPHS["check"] + " ", style="bold " + pal["ok"])
            line.append(msg, style=pal["paper"])
            self.query_one(sel, Static).update(line)
        if self._proof_step >= len(checks):
            if self._proof_timer is not None:
                self._proof_timer.stop()
                self._proof_timer = None
            btn = self.query_one("#onb-continue", Button)
            btn.disabled = False
            btn.focus()

    def _mount_themes(self, body):
        """Mount the three live-preview palette swatches."""
        body.mount(Static("Hover to preview, click to choose.", classes="onb-card-copy"))
        row = Horizontal(id="onb-swatches")
        body.mount(row)
        for name, pal in PALETTES.items():
            cls = "onb-swatch selected" if name == self._palette_name else "onb-swatch"
            row.mount(SwatchButton(name, pal["label"], on_preview=self._preview_palette, id="onb-sw-" + name, classes=cls))
        body.mount(Button("Start working", id="onb-finish", classes="onb-primary-btn"))

    def _preview_palette(self, name):
        """Update the live app theme when hovering or clicking a swatch."""
        self._palette_name = name
        if callable(self._on_palette):
            self._on_palette(name)

    def on_key(self, event):
        """Any key during Beat 0 skips straight to Beat 1."""
        if self._beat == 0:
            event.stop()
            self.jump_to_beat(1)

    def on_click(self, event):
        """Clicking during Beat 0 skips straight to Beat 1."""
        if self._beat == 0:
            event.stop()
            self.jump_to_beat(1)

    def on_button_pressed(self, event):
        """Route onboarding card and navigation button clicks."""
        bid = event.button.id or ""
        if bid == "onb-skip":
            self.action_skip_onboarding()
        elif bid == "onb-or-signin":
            self._selected_provider = "DeepSeek V4.1 Flash"
            self.jump_to_beat(2)
        elif bid == "onb-or-havekey":
            cloud = self.query_one("#onb-cloud-card", Vertical)
            if not self.query("#onb-key-input"):
                cloud.mount(Input(placeholder="Paste any demo key (sk-or-...)", password=True, id="onb-key-input"))
                cloud.mount(Button("Use key", id="onb-key-submit", classes="onb-link-btn"))
                self.query_one("#onb-key-input", Input).focus()
        elif bid == "onb-key-submit":
            self._selected_provider = "DeepSeek V4.1 Flash"
            self.jump_to_beat(2)
        elif bid == "onb-local-use":
            self._selected_provider = "Local MLX (qwen4-35b)"
            self.jump_to_beat(2)
        elif bid == "onb-continue":
            self.jump_to_beat(3)
        elif bid.startswith("onb-sw-"):
            name = bid[len("onb-sw-"):]
            self._preview_palette(name)
            for sw in self.query(".onb-swatch"):
                if sw.id == bid:
                    sw.add_class("selected")
                else:
                    sw.remove_class("selected")
        elif bid == "onb-finish":
            self._finish()

    def action_skip_onboarding(self):
        """Dismiss onboarding immediately."""
        self._finish()

    def _finish(self):
        """Stop any active timers and hand off to the workspace."""
        if self._arrival_timer is not None:
            self._arrival_timer.stop()
        if self._proof_timer is not None:
            self._proof_timer.stop()
        self.dismiss(self._selected_provider)
        if callable(self._on_complete):
            self._on_complete(self._selected_provider)


class EmptyState(Vertical):
    """Workspace invitation with clickable starters and recent canned sessions."""

    def compose(self):
        """Compose the greeting, starter prompts, and recent sessions."""
        yield Static(GLYPHS["mark_top"] + "  What should we work on?", id="neo-empty-title")
        yield Static(
            "Pick a starter to load it into the composer, or resume a recent session.",
            id="neo-empty-lead",
        )
        with Horizontal(id="neo-starters"):
            yield Button("Explain this codebase", id="starter-explain", classes="neo-starter-btn")
            yield Button("Find and fix a bug", id="starter-bug", classes="neo-starter-btn")
            yield Button("Write tests for retry", id="starter-tests", classes="neo-starter-btn")
        yield Static("RECENT", classes="rail-heading")
        yield Button(
            "Fix the flaky retry test   %s   hotfix-harness   %s   2 hours ago" % (GLYPHS["dot"], GLYPHS["dot"]),
            id="recent-retry",
            classes="neo-recent-btn",
        )
        yield Button(
            "Install script draft   %s   hotfix   %s   yesterday" % (GLYPHS["dot"], GLYPHS["dot"]),
            id="recent-install",
            classes="neo-recent-btn",
        )

    def on_button_pressed(self, event):
        """Fill the composer on starter click or load a canned session on recent click."""
        bid = event.button.id or ""
        if bid == "starter-explain":
            self.app.fill_composer("Explain the architecture of hotfix-harness and where turns are scheduled.")
        elif bid == "starter-bug":
            self.app.fill_composer("Fix the flaky retry test")
        elif bid == "starter-tests":
            self.app.fill_composer("Write focused unit tests for cancel polling in llm_factory.py.")
        elif bid in ("recent-retry", "recent-install"):
            self.app.load_canned_recent()
