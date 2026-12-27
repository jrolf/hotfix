"""Two-tier onboarding, empty state, and keyboard-first Review modal for Neo V3."""

from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.neo_v3.kit import CenteredModal
from hotfix_coder.neo_v3.tokens import (
    API_PROVIDERS,
    GLYPHS,
    LOCAL_PROVIDERS,
    OPENROUTER_SHORTLIST,
    PALETTES,
    get_palette,
)


class _AutoFocusOptionList(OptionList):
    """OptionList that claims focus after sibling removals settle."""

    def on_mount(self):
        """Focus immediately and re-assert after async sibling removal."""
        self.focus()
        self.set_timer(0.05, self.focus)


class OnboardingScreen(CenteredModal):
    """Keyboard-first two-tier onboarding with fast paths and friendly error recovery."""

    def __init__(self, settings, on_palette_preview):
        super().__init__(motion=settings.get("motion", "full"))
        self._settings = settings
        self._on_palette_preview = on_palette_preview
        self._step = "kind"
        self._kind = "api"
        self._provider = API_PROVIDERS[0]
        self._api_key = ""
        self._base_url = ""
        self._model_id = "qwen/qwen4-35b-a3b"
        self._proof_step = 0
        self._failed_step = None
        self._error_msg = ""
        self._error_detail = ""
        self._show_error_detail = False
        self._selected_palette = settings.get("palette", "crimson")
        self._detect_ok = True

    def compose(self):
        """Compose the centered rounded onboarding shell."""
        with Vertical(id="onb-shell"):
            with Horizontal(id="onb-top"):
                yield Static(GLYPHS["flame"] + " Welcome to Hotfix Coder", id="onb-title")
                yield Static("", id="onb-dots")
            yield Vertical(id="onb-body")
            yield Static("", id="onb-hints", classes="modal-hints")
            with Horizontal(id="onb-footer"):
                yield Button("Back", id="onb-back", classes="onb-foot-btn")
                yield Button("Skip to workspace", id="onb-skip", classes="onb-foot-btn")

    def on_mount(self):
        """Render tier 1 on entry."""
        super().on_mount()
        self._render_step()

    def _step_number(self):
        """Map current step name to 1..4 for the progress dots."""
        if self._step == "kind":
            return 1
        if self._step in ("provider", "config"):
            return 2
        if self._step in ("check", "error"):
            return 3
        return 4

    def _render_step(self):
        """Rebuild ``#onb-body`` for the current onboarding step."""
        pal = get_palette(self._selected_palette)
        step_num = self._step_number()
        dots = "  ".join(
            GLYPHS["bullet_done"] if i < step_num else (GLYPHS["bullet_live"] if i == step_num else GLYPHS["heat_dim"])
            for i in range(1, 5)
        )
        self.query_one("#onb-dots", Static).update("Step %d of 4   %s" % (step_num, dots))
        self.query_one("#onb-back", Button).display = self._step != "kind"

        body = self.query_one("#onb-body", Vertical)
        body.remove_children()
        hints = self.query_one("#onb-hints", Static)

        if self._step == "kind":
            body.mount(Static("How would you like to connect your first model?", classes="rail-row"))
            cards = Horizontal(id="onb-cards")
            body.mount(cards)
            api_card = Vertical(id="onb-api-card", classes="onb-card selected" if self._kind == "api" else "onb-card")
            loc_card = Vertical(id="onb-local-card", classes="onb-card selected" if self._kind == "local" else "onb-card")
            cards.mount(api_card)
            cards.mount(loc_card)
            api_card.mount(Static("1  CLOUD", classes="onb-card-kicker"))
            api_card.mount(Static("API Model", classes="onb-card-name"))
            api_card.mount(Static("OpenRouter (Recommended), Anthropic, Gemini, OpenAI, DeepSeek, Z.ai, or Custom.", classes="onb-card-copy"))
            api_card.mount(Button("Choose API Model", id="onb-choose-api", classes="onb-primary-btn"))
            loc_card.mount(Static("2  LOCAL", classes="onb-card-kicker"))
            loc_card.mount(Static("Local Model", classes="onb-card-name"))
            loc_card.mount(Static("Ollama, MLX, vLLM, LM Studio, llama.cpp, SGLang, or Custom.", classes="onb-card-copy"))
            loc_card.mount(Button("Choose Local Model", id="onb-choose-local", classes="onb-primary-btn"))
            hints.update("Left/Right switch  " + GLYPHS["dot"] + "  Enter choose  " + GLYPHS["dot"] + "  Esc skip")
            self.set_focus(None)
            return

        if self._step == "provider":
            providers = API_PROVIDERS if self._kind == "api" else LOCAL_PROVIDERS
            title = "Select an API provider:" if self._kind == "api" else "Select a local model server:"
            body.mount(Static(title, classes="rail-row"))
            olist = _AutoFocusOptionList(id="onb-provider-list", classes="modal-options")
            body.mount(olist)
            for p in providers:
                prompt = Text()
                prompt.append(p["label"], style="bold")
                prompt.append("\n  " + p["hint"], style="dim")
                olist.add_option(Option(prompt, id=p["id"]))
            olist.highlighted = 0
            self.call_after_refresh(olist.focus)
            hints.update("Up/Down move  " + GLYPHS["dot"] + "  Enter select  " + GLYPHS["dot"] + "  Esc skip")
            return

        if self._step == "config":
            self._render_config_step(body, hints)
            return

        if self._step == "check":
            body.mount(Static("Checking connection to %s (%s)..." % (self._provider["label"], self._model_id), classes="rail-row"))
            lst = Vertical(classes="onb-proof-list")
            body.mount(lst)
            steps = [
                "1. Reach endpoint",
                "2. Verify credentials",
                "3. Confirm model tool calling (%s)" % self._model_id,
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
                body.mount(Button("Continue to theme  " + GLYPHS["arrow_right"], id="onb-next-theme", classes="onb-primary-btn"))
            hints.update("Enter continue  " + GLYPHS["dot"] + "  Esc skip")
            return

        if self._step == "error":
            body.mount(Static("Connection check failed at step %d: %s" % (self._failed_step or 2, self._error_msg), classes="onb-error-box"))
            if self._show_error_detail:
                body.mount(Static(self._error_detail, classes="onb-detail-box"))
            acts = _AutoFocusOptionList(id="onb-error-actions", classes="modal-options")
            body.mount(acts)
            acts.add_option(Option("Edit API key / URL", id="err_edit_key"))
            acts.add_option(Option("Edit model ID", id="err_edit_model"))
            acts.add_option(Option("Hide details" if self._show_error_detail else "View error details", id="err_toggle_detail"))
            acts.add_option(Option("Retry connection check", id="err_retry"))
            acts.highlighted = 0
            self.call_after_refresh(acts.focus)
            hints.update("Up/Down move  " + GLYPHS["dot"] + "  Enter select  " + GLYPHS["dot"] + "  Esc skip")
            return

        body.mount(Static("Pick your workspace palette (live preview behind this dialog):", classes="rail-row"))
        swatches = Horizontal(id="onb-swatches")
        body.mount(swatches)
        short_names = {"crimson": "Crimson", "slate-neon": "Slate", "arcade": "Arcade"}
        for key in PALETTES:
            cls = "onb-swatch selected" if self._selected_palette == key else "onb-swatch"
            swatches.mount(Button(short_names.get(key, key.title()), id="onb-pal-" + key, classes=cls))
        body.mount(Button("Open workspace  " + GLYPHS["arrow_right"], id="onb-finish", classes="onb-primary-btn"))
        hints.update("Click a swatch to preview  " + GLYPHS["dot"] + "  Enter open workspace")

    def _render_config_step(self, body, hints):
        """Render provider-specific fast paths or required-field inputs."""
        pid = self._provider["id"]
        if pid == "openrouter":
            body.mount(Static("OpenRouter Fast Setup", classes="modal-title"))
            body.mount(Static("1. Paste your OpenRouter API key (type 'bad' to test error recovery):", classes="rail-row"))
            key_inp = Input(value=self._api_key, placeholder="sk-or-v1-... (leave blank for demo key)", password=True, id="onb-key-input", classes="onb-input")
            body.mount(key_inp)
            body.mount(Static("2. Pick a recommended model or choose 'Use a different model id...':", classes="rail-row"))
            tbl = DataTable(id="onb-or-table", classes="modal-table", cursor_type="row")
            body.mount(tbl)
            tbl.add_columns("Model", "Strength", "Price / M")
            for row in OPENROUTER_SHORTLIST:
                tbl.add_row(row["id"], row["strength"], row["price"], key=row["id"])
            tbl.add_row("Use a different model id...", "Enter any OpenRouter slug", "-", key="__custom__")
            body.mount(Input(value="", placeholder="Custom OpenRouter model id (e.g. mistralai/devstral-small)", id="onb-custom-model", classes="onb-input"))
            self.query_one("#onb-custom-model", Input).display = False
            body.mount(Button("Test & Connect  " + GLYPHS["arrow_right"], id="onb-run-check", classes="onb-primary-btn"))
            self.call_after_refresh(key_inp.focus)
            hints.update("Enter in table picks model  " + GLYPHS["dot"] + "  Tab moves between key & shortlist")
            return

        if self._kind == "api":
            body.mount(Static(self._provider["label"] + " Setup", classes="modal-title"))
            if pid == "custom_api":
                body.mount(Static("Base URL:", classes="rail-row"))
                body.mount(Input(value=self._base_url or "https://api.example.com/v1", id="onb-url-input", classes="onb-input"))
            body.mount(Static("API Key (type 'bad' to test error recovery):", classes="rail-row"))
            key_inp = Input(value=self._api_key, placeholder="Paste API key...", password=True, id="onb-key-input", classes="onb-input")
            body.mount(key_inp)
            body.mount(Static("Model ID (required):", classes="rail-row"))
            body.mount(Input(value=self._model_id if self._model_id != "qwen/qwen4-35b-a3b" else "", placeholder="e.g. claude-sonnet-5-5 or gemini-2.5-pro", id="onb-model-input", classes="onb-input"))
            body.mount(Button("Test & Connect  " + GLYPHS["arrow_right"], id="onb-run-check", classes="onb-primary-btn"))
            self.call_after_refresh(key_inp.focus)
            hints.update("Fill key + model ID, then press Test & Connect")
            return

        # Local fast paths (Ollama, MLX) vs other local servers
        port = self._provider.get("port", 8000)
        if self._provider.get("fast"):
            body.mount(Static(self._provider["label"] + " Fast Setup (localhost:%d)" % port, classes="modal-title"))
            if self._detect_ok and self._provider.get("models"):
                body.mount(Static("Detected local server on port %d. Pick a served model:" % port, classes="rail-row"))
                olist = _AutoFocusOptionList(id="onb-local-models", classes="modal-options")
                body.mount(olist)
                for mid in self._provider["models"]:
                    olist.add_option(Option(mid, id=mid))
                olist.add_option(Option("Enter a different model id / URL...", id="__custom__"))
                olist.highlighted = 0
            else:
                body.mount(Static("No local server responded on port %d." % port, classes="onb-error-box"))
                olist = _AutoFocusOptionList(id="onb-local-models", classes="modal-options")
                body.mount(olist)
                olist.add_option(Option("Retry auto-detect", id="__retry_detect__"))
                olist.add_option(Option("Enter URL and model id manually", id="__custom__"))
                olist.highlighted = 0
            hints.update("Up/Down move  " + GLYPHS["dot"] + "  Enter select")
            return

        body.mount(Static(self._provider["label"] + " Setup", classes="modal-title"))
        body.mount(Static("Server Base URL:", classes="rail-row"))
        url_inp = Input(value=self._base_url or ("http://localhost:%d/v1" % port), id="onb-url-input", classes="onb-input")
        body.mount(url_inp)
        body.mount(Static("Model ID (required):", classes="rail-row"))
        body.mount(Input(value=self._model_id if self._model_id != "qwen/qwen4-35b-a3b" else "", placeholder="e.g. qwen3-coder-32b", id="onb-model-input", classes="onb-input"))
        body.mount(Button("Test & Connect  " + GLYPHS["arrow_right"], id="onb-run-check", classes="onb-primary-btn"))
        self.call_after_refresh(url_inp.focus)
        hints.update("Confirm URL + model ID, then press Test & Connect")

    def _start_check(self):
        """Begin the 3-step connection check (simulated failure if key/model contains 'bad')."""
        self._step = "check"
        self._proof_step = 0
        self._failed_step = None
        self._show_error_detail = False
        self._render_step()
        self.set_timer(0.22, self._advance_check)

    def _advance_check(self):
        """Advance the simulated connection check or transition to friendly error."""
        if self._step != "check":
            return
        if "bad" in self._api_key.lower() and self._proof_step == 1:
            self._failed_step = 2
            self._error_msg = "API key was rejected by %s (401 Unauthorized)." % self._provider["label"]
            self._error_detail = "HTTP 401 Unauthorized\n{\"error\": {\"message\": \"Invalid API key provided\", \"code\": 401}}"
            self._step = "error"
            self._render_step()
            return
        if ("bad" in self._model_id.lower() or not self._model_id.strip()) and self._proof_step == 2:
            self._failed_step = 3
            self._error_msg = "Model '%s' was not found or rejected by the endpoint." % (self._model_id or "<empty>")
            self._error_detail = "HTTP 404 Not Found\n{\"error\": {\"message\": \"Unknown model id: %s\"}}" % self._model_id
            self._step = "error"
            self._render_step()
            return
        self._proof_step += 1
        self._render_step()
        if self._proof_step < 3:
            self.set_timer(0.24, self._advance_check)

    def on_key(self, event):
        """Drive Tier 1 card selection with Left/Right/Enter."""
        if self._step == "kind":
            if event.key in ("left", "right", "1", "2"):
                if event.key == "1":
                    self._kind = "api"
                elif event.key == "2":
                    self._kind = "local"
                else:
                    self._kind = "local" if self._kind == "api" else "api"
                for cid, val in (("onb-api-card", "api"), ("onb-local-card", "local")):
                    card = self.query_one("#" + cid, Vertical)
                    if self._kind == val:
                        card.add_class("selected")
                    else:
                        card.remove_class("selected")
                target_btn = "#onb-choose-api" if self._kind == "api" else "#onb-choose-local"
                self.query_one(target_btn, Button).focus()
                event.stop()
            elif event.key == "enter" and not isinstance(self.focused, Button):
                self._step = "provider"
                self._render_step()
                event.stop()

    def on_option_list_option_selected(self, event):
        """Handle provider choice, local model choice, and error recovery actions."""
        lid = event.option_list.id
        oid = event.option.id
        if lid == "onb-provider-list":
            providers = API_PROVIDERS if self._kind == "api" else LOCAL_PROVIDERS
            self._provider = next((p for p in providers if p["id"] == oid), providers[0])
            self._step = "config"
            self._render_step()
        elif lid == "onb-local-models":
            if oid == "__retry_detect__":
                self._detect_ok = True
                self._render_step()
            elif oid == "__custom__":
                self._provider = dict(self._provider)
                self._provider["fast"] = False
                self._render_step()
            else:
                self._model_id = oid
                self._start_check()
        elif lid == "onb-error-actions":
            if oid in ("err_edit_key", "err_edit_model"):
                self._step = "config"
                self._render_step()
            elif oid == "err_toggle_detail":
                self._show_error_detail = not self._show_error_detail
                self._render_step()
            elif oid == "err_retry":
                self._start_check()

    def on_data_table_row_selected(self, event):
        """Handle OpenRouter shortlist model selection."""
        if event.data_table.id != "onb-or-table":
            return
        row_id = str(event.row_key.value)
        for inp in self.query("#onb-key-input"):
            self._api_key = inp.value.strip()
        if row_id == "__custom__":
            for cinp in self.query("#onb-custom-model"):
                cinp.display = True
                cinp.focus()
            return
        self._model_id = row_id
        self._start_check()

    def on_button_pressed(self, event):
        """Handle onboarding buttons."""
        bid = event.button.id or ""
        if bid == "onb-skip":
            self.dismiss({"skipped": True, "palette": self._selected_palette, "model": self._model_id, "route": self._provider["label"]})
        elif bid == "onb-back":
            if self._step == "provider":
                self._step = "kind"
            elif self._step in ("config", "check", "error"):
                self._step = "provider"
            elif self._step == "theme":
                self._step = "config"
            self._render_step()
        elif bid == "onb-choose-api":
            self._kind = "api"
            self._step = "provider"
            self._render_step()
        elif bid == "onb-choose-local":
            self._kind = "local"
            self._step = "provider"
            self._render_step()
        elif bid == "onb-run-check":
            for inp in self.query("#onb-key-input"):
                self._api_key = inp.value.strip()
            for uinp in self.query("#onb-url-input"):
                self._base_url = uinp.value.strip()
            custom_shown = [c for c in self.query("#onb-custom-model") if c.display]
            if custom_shown and custom_shown[0].value.strip():
                self._model_id = custom_shown[0].value.strip()
            else:
                for minp in self.query("#onb-model-input"):
                    self._model_id = minp.value.strip()
            self._start_check()
        elif bid == "onb-next-theme":
            self._step = "theme"
            self._render_step()
        elif bid.startswith("onb-pal-"):
            self._selected_palette = bid[len("onb-pal-"):]
            self._on_palette_preview(self._selected_palette)
            for sw in self.query(".onb-swatch"):
                if sw.id == bid:
                    sw.add_class("selected")
                else:
                    sw.remove_class("selected")
        elif bid == "onb-finish":
            self.dismiss({"skipped": False, "palette": self._selected_palette, "model": self._model_id, "route": self._provider["label"]})


class EmptyState(Vertical):
    """Centered rounded starter card shown before the first turn."""

    def __init__(self, on_starter, on_recent, **kwargs):
        super().__init__(id="neo-empty", **kwargs)
        self._on_starter = on_starter
        self._on_recent = on_recent

    def compose(self):
        """Compose starter buttons and keyboard-navigable recent sessions."""
        yield Static("What should we work on?", id="neo-empty-title")
        yield Static(
            "Try a scripted scenario below, or type any prompt in the composer.",
            id="neo-empty-lead",
        )
        with Horizontal(id="neo-starters"):
            yield Button("Fix retry backoff + tests", id="starter-retry", classes="neo-starter-btn")
            yield Button("Refactor auth middleware", id="starter-question", classes="neo-starter-btn")
        yield Static("RECENT SESSIONS (DEMO)", classes="rail-heading")
        yield OptionList(id="neo-recent-list", classes="neo-recent-list")

    def on_mount(self):
        """Populate demo recent sessions."""
        olist = self.query_one("#neo-recent-list", OptionList)
        olist.add_option(Option("auth-refresh-race   yesterday   4 files", id="auth-refresh-race"))
        olist.add_option(Option("sqlite-wal-checkpoint   3 days ago   2 files", id="sqlite-wal-checkpoint"))

    def on_button_pressed(self, event):
        """Dispatch starter clicks."""
        bid = event.button.id or ""
        if bid == "starter-retry":
            event.stop()
            self._on_starter("retry")
        elif bid == "starter-question":
            event.stop()
            self._on_starter("question")

    def on_option_list_option_selected(self, event):
        """Dispatch recent session selection."""
        event.stop()
        self._on_recent(str(event.option.id))


class ReviewModal(CenteredModal):
    """Centered two-pane diff review modal with keyboard-navigable ``OptionList``."""

    def __init__(self, diffs, initial_path=None, palette_name="crimson", motion="full"):
        super().__init__(motion=motion)
        self._diffs = list(diffs)
        self._selected = initial_path or (self._diffs[0]["path"] if self._diffs else None)
        self._palette_name = palette_name

    def compose(self):
        """Compose file ``OptionList``, diff pane, and Back button."""
        with Vertical(classes="modal-shell-logs"):
            yield Static("Review Changes", classes="modal-title")
            with Horizontal(id="rev-body"):
                yield OptionList(id="rev-files")
                yield VerticalScroll(id="rev-diff-pane")
            yield Static("Up/Down switch files  " + GLYPHS["dot"] + "  Esc close", classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button("Back", id="rev-back", classes="modal-close-btn")

    def on_mount(self):
        """Populate file ``OptionList``, highlight active file, and paint diff."""
        super().on_mount()
        olist = self.query_one("#rev-files", OptionList)
        hi = 0
        for idx, item in enumerate(self._diffs):
            if item["path"] == self._selected:
                hi = idx
            label = "%s (+%d -%d)" % (item["path"].split("/")[-1], item["added"], item["removed"])
            olist.add_option(Option(label, id=item["path"]))
        if self._diffs:
            olist.highlighted = hi
        olist.focus()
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

    def on_option_list_option_highlighted(self, event):
        """Update diff preview as the user arrows through files."""
        self._selected = str(event.option.id)
        self._paint_diff()

    def on_option_list_option_selected(self, event):
        """Update diff preview on Enter as well."""
        self._selected = str(event.option.id)
        self._paint_diff()

    def on_button_pressed(self, event):
        """Close the review modal."""
        if event.button.id == "rev-back":
            self.dismiss(None)
