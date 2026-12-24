"""Three-step onboarding, DeepSeek-first ModelChooser, Theme previewer, EmptyState, and ReviewModal for Neo V5."""

import os

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.neo_v5.kit import CenteredModal
from hotfix_coder.neo_v5.tokens import (
    API_PROVIDERS,
    GLYPHS,
    LOCAL_PROVIDERS,
    PALETTES,
    get_palette,
    lerp_hex,
)


def _recommended_model_id():
    """Return the single canonical recommended OpenRouter model ID from harness onboarding."""
    try:
        from hotfix_harness.onboarding import RECOMMENDED_OPENROUTER_MODELS

        return str(RECOMMENDED_OPENROUTER_MODELS[0])
    except Exception:
        return "deepseek/deepseek-v4.1-flash-1017"


def _catalog_models(engine=None):
    """Return catalog model dicts from ``engine`` or ``hotfix_harness`` without hardcoding."""
    if engine is not None and hasattr(engine, "list_models"):
        try:
            items = list(engine.list_models() or [])
            if items:
                return items
        except Exception:
            pass
    try:
        from hotfix_harness.llm_factory import list_catalog_models

        return list(list_catalog_models() or [])
    except Exception:
        return []


def _format_price_from_catalog(model_id, catalog):
    """Read per-million token price from ``catalog`` when available, never hardcoded."""
    for entry in catalog or []:
        if str(entry.get("id") or "") == model_id:
            cost = entry.get("cost") or {}
            inp = cost.get("input")
            out = cost.get("output")
            if inp is not None and out is not None:
                return "$%.2f / $%.2f per M" % (float(inp), float(out))
            if entry.get("price"):
                return str(entry["price"])
    return "Catalog pricing"


def render_theme_preview(palette_name):
    """Build a Rich ``Text`` sample showing user msg, prose, code, diff, and heat bar."""
    pal = get_palette(palette_name)
    heat = pal["heat"]
    out = Text()
    out.append(pal["label"] + "\n", style="bold " + pal["paper"])
    out.append("\n")
    out.append("YOU  ", style="bold " + pal["ice"])
    out.append("Refactor retry backoff and verify tests\n", style=pal["paper"])
    out.append("Agent  ", style="bold " + pal["ok"])
    out.append("Updated retry ceiling and verified 12 tests.\n\n", style=pal["body"])
    out.append("def ", style="bold " + pal["heat"][2])
    out.append("retry_delay", style=pal["ice"])
    out.append("(attempt):\n", style=pal["paper"])
    out.append("    return ", style="bold " + pal["heat"][2])
    out.append("min(30.0, 0.5 * (2 ** attempt))\n\n", style=pal["body"])
    out.append("-   return 0.5 * (2 ** attempt)\n", style=pal["diff_del_fg"] + " on " + pal["diff_del_bg"])
    out.append("+   return min(30.0, 0.5 * (2 ** attempt))\n\n", style=pal["diff_add_fg"] + " on " + pal["diff_add_bg"])
    bar_w = 34
    for col in range(bar_w):
        t = 1.0 - abs(col - (bar_w // 2)) / float(bar_w // 2 + 1)
        color = lerp_hex(pal["line"], heat[min(len(heat) - 1, 2)], max(0.0, t))
        out.append(GLYPHS["heat_full"], style=color)
    return out


class OnboardingScreen(CenteredModal):
    """Three-step setup wizard: Route -> ModelChooser/Config -> Theme, or single-step Add Model."""

    BINDINGS = [
        Binding("escape", "skip_onboarding", "Close", priority=True),
    ]

    def __init__(self, settings, on_palette_preview, engine=None, start_step="route", single_purpose=False):
        super().__init__(motion=settings.get("motion", "full"))
        self._settings = settings
        self._on_palette_preview = on_palette_preview
        self._engine = engine
        self._step = start_step
        self._single_purpose = bool(single_purpose)
        self._route = "api"
        self._provider = API_PROVIDERS[0]
        self._catalog = _catalog_models(engine)
        self._model_id = _recommended_model_id()
        self._local_options = []
        self._selected_palette = settings.get("palette", "crimson")
        self._alt_expanded = False
        self._allow_offline = False

    def compose(self):
        """Compose header, step dots, dynamic body container, hints, and footer."""
        with Vertical(id="onb-shell"):
            with Horizontal(id="onb-top"):
                yield Static("Welcome to Hotfix Coder", id="onb-title")
                yield Static("", id="onb-dots")
            yield Vertical(id="onb-body")
            yield Static("", id="onb-hints", classes="modal-hints")
            yield Horizontal(id="onb-footer")

    def on_mount(self):
        """Render the initial step."""
        super().on_mount()
        self._render_step()

    def _step_number(self):
        """Return 1-based step index."""
        if self._step == "route":
            return 1
        if self._step == "config":
            return 2
        return 3

    def _render_step(self):
        """Rebuild body, step dots, hints, and footer for ``self._step``."""
        pal = get_palette(self._selected_palette)
        step_num = self._step_number()
        dots = Text()
        total = 2 if self._single_purpose else 3
        for idx in range(1, total + 1):
            active = idx == min(step_num, total)
            dots.append(GLYPHS["bullet_done"] if active else GLYPHS["heat_dim"], style=pal["heat"][1] if active else pal["faint"])
            if idx < total:
                dots.append("  ")
        self.query_one("#onb-dots", Static).update(dots)

        title = self.query_one("#onb-title", Static)
        body = self.query_one("#onb-body", Vertical)
        hints = self.query_one("#onb-hints", Static)
        footer = self.query_one("#onb-footer", Horizontal)
        body.remove_children()
        footer.remove_children()

        if self._step == "route":
            title.update("Add Model Connection" if self._single_purpose else "Welcome to Hotfix Coder")
            self._render_route_step(body, hints)
            footer.mount(Button("Skip for now" if not self._single_purpose else "Cancel", name="onb-skip", classes="onb-foot-btn"))
            return

        if self._step == "config":
            title.update("Connect %s" % self._provider["label"].replace(" (Recommended)", ""))
            self._render_config_step(body, hints)
            footer.mount(Button("Back", name="onb-back", classes="onb-foot-btn"))
            footer.mount(Button("Skip for now" if not self._single_purpose else "Cancel", name="onb-skip", classes="onb-foot-btn"))
            return

        title.update("Choose Your Theme")
        self._render_theme_step(body, hints)
        footer.mount(Button("Back", name="onb-back", classes="onb-foot-btn"))
        footer.mount(Button("Open Workspace", name="onb-done", classes="onb-foot-btn"))

    def _render_route_step(self, body, hints):
        """Render Tier 1: Cloud API vs Local Server cards."""
        body.mount(Static("Choose how you want to run models:", classes="rail-row"))
        cards = Horizontal(id="onb-cards")
        body.mount(cards)

        api_cls = "onb-card selected" if self._route == "api" else "onb-card"
        api_card = Vertical(id="onb-api-card", classes=api_cls)
        cards.mount(api_card)
        api_card.mount(Static("CLOUD API", classes="onb-card-kicker"))
        api_card.mount(Static("OpenRouter & Frontier APIs", classes="onb-card-name"))
        api_card.mount(Static("DeepSeek V4.1 (recommended) or any OpenRouter model.", classes="onb-card-copy"))
        api_card.mount(Button("Connect Cloud API", id="onb-choose-api", classes="onb-primary-btn"))

        loc_cls = "onb-card selected" if self._route == "local" else "onb-card"
        loc_card = Vertical(id="onb-local-card", classes=loc_cls)
        cards.mount(loc_card)
        loc_card.mount(Static("LOCAL SERVER", classes="onb-card-kicker"))
        loc_card.mount(Static("MLX / Ollama / vLLM", classes="onb-card-name"))
        loc_card.mount(Static("Auto-detect local servers on your workstation.", classes="onb-card-copy"))
        loc_card.mount(Button("Connect Local Server", id="onb-choose-local", classes="onb-primary-btn"))

        hints.update("Left/Right switch card  " + GLYPHS["dot"] + "  Enter continue  " + GLYPHS["dot"] + "  Esc skip")
        self.call_after_refresh(lambda: self.query_one("#onb-choose-api", Button).focus())

    def _render_config_step(self, body, hints):
        """Render Tier 2: DeepSeek-first ModelChooser for Cloud API, or auto-detect for Local."""
        if self._route == "api":
            rec_id = _recommended_model_id()
            rec_price = _format_price_from_catalog(rec_id, self._catalog)
            existing_key = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())

            rec_card = Vertical(id="onb-rec-card")
            body.mount(rec_card)
            rec_card.mount(Static("RECOMMENDED MODEL", classes="onb-card-kicker"))
            rec_card.mount(Static("DeepSeek V4.1  (%s)" % rec_id, classes="onb-card-name"))
            rec_card.mount(
                Static(
                    "Best results of the models we tested, and very inexpensive (%s)." % rec_price,
                    classes="onb-card-copy",
                )
            )
            rec_card.mount(Button("Use DeepSeek V4.1", id="onb-use-recommended", classes="onb-primary-btn"))

            key_placeholder = "OpenRouter API key already set (leave blank to keep) or paste sk-or-..." if existing_key else "Paste OpenRouter API key (sk-or-...)"
            body.mount(Input(placeholder=key_placeholder, password=True, id="onb-api-key", classes="onb-input"))

            toggle_lbl = ("Hide other models " + GLYPHS["caret"]) if self._alt_expanded else ("Pick a different model " + GLYPHS["caret"])
            body.mount(Button(toggle_lbl, id="onb-alt-toggle"))

            alt_cls = "" if self._alt_expanded else "hidden"
            alt_panel = Vertical(id="onb-alt-panel", classes=alt_cls)
            body.mount(alt_panel)
            alt_list = OptionList(id="onb-or-list", classes="modal-options")
            alt_panel.mount(alt_list)
            for item in self._shortlist_models():
                price = _format_price_from_catalog(item["id"], self._catalog)
                alt_list.add_option(Option("%s   (%s)" % (item["id"], price), id=item["id"]))
            alt_panel.mount(
                Input(
                    placeholder="Or enter any OpenRouter model id (e.g. openai/gpt-5.4)",
                    id="onb-or-custom",
                    classes="onb-input",
                )
            )
            body.mount(Static("", id="onb-status", classes="rail-muted"))
            hints.update("Enter connect DeepSeek V4.1  " + GLYPHS["dot"] + "  Click 'Pick a different model' for others")
            self.call_after_refresh(lambda: self.query_one("#onb-api-key", Input).focus())
            return

        # Local server route
        self._local_options = self._load_local_options()
        loc_list = OptionList(id="onb-local-list", classes="modal-options")
        body.mount(loc_list)
        for idx, opt in enumerate(self._local_options):
            status = "running" if opt.get("running") else opt.get("base_url", "")
            loc_list.add_option(Option("%s  (%s)" % (opt.get("label") or opt.get("provider"), status), id=str(idx)))
        loc_list.add_option(Option("Custom (OpenAI-compatible server)", id="custom"))
        first_url = self._local_options[0].get("base_url", "http://localhost:8080/v1") if self._local_options else "http://localhost:8080/v1"
        first_mod = (self._local_options[0].get("models") or ["default"])[0] if self._local_options else "default"
        body.mount(Input(value=first_url, placeholder="Base URL (e.g. http://localhost:8080/v1)", id="onb-local-url", classes="onb-input"))
        body.mount(Input(value=first_mod, placeholder="Model ID", id="onb-local-model", classes="onb-input"))
        body.mount(Input(placeholder="Optional local API key", password=True, id="onb-local-key", classes="onb-input"))
        body.mount(Static("", id="onb-status", classes="rail-muted"))
        body.mount(Button("Verify & Connect Local Server", id="onb-save-local", classes="onb-primary-btn"))
        hints.update("Up/Down pick server  " + GLYPHS["dot"] + "  Enter connect  " + GLYPHS["dot"] + "  Esc close")
        self.call_after_refresh(lambda: self.query_one("#onb-local-list", OptionList).focus())

    def _shortlist_models(self):
        """Return shortlist of OpenRouter models from harness + catalog."""
        seen = set()
        out = []
        try:
            from hotfix_harness.onboarding import RECOMMENDED_OPENROUTER_MODELS

            for mid in RECOMMENDED_OPENROUTER_MODELS:
                if mid not in seen:
                    seen.add(mid)
                    out.append({"id": mid})
        except Exception:
            pass
        for item in self._catalog:
            mid = str(item.get("id") or "")
            if mid and mid not in seen and str(item.get("provider") or "openrouter").lower() == "openrouter":
                seen.add(mid)
                out.append({"id": mid})
            if len(out) >= 8:
                break
        return out

    def _load_local_options(self):
        """Probe local servers via ``hotfix_harness.onboarding.list_local_provider_options``."""
        try:
            from hotfix_harness.onboarding import list_local_provider_options

            cfg = self._engine.session.config if self._engine is not None else None
            cwd = self._engine.session.cwd if self._engine is not None else None
            return list(list_local_provider_options(config=cfg, probe=True, timeout=0.25, cwd=cwd) or [])
        except Exception:
            return [{"provider": p["id"], "label": p["label"], "base_url": "http://localhost:%d/v1" % p["port"], "models": []} for p in LOCAL_PROVIDERS]

    def _render_theme_step(self, body, hints):
        """Render Tier 3: Vertical Theme list with instant highlight preview + sample pane."""
        body.mount(Static("Select a Theme (Up/Down previews live):", classes="rail-row"))
        split = Horizontal(id="onb-theme-split")
        body.mount(split)

        tlist = OptionList(id="onb-theme-list")
        split.mount(tlist)
        hi = 0
        for idx, (key, pal) in enumerate(PALETTES.items()):
            if key == self._selected_palette:
                hi = idx
            tlist.add_option(Option(pal["label"], id=key))
        tlist.highlighted = hi

        preview = Static(render_theme_preview(self._selected_palette), id="onb-theme-preview")
        split.mount(preview)

        hints.update("Up/Down preview theme  " + GLYPHS["dot"] + "  Enter open workspace")
        self.call_after_refresh(lambda: self.query_one("#onb-theme-list", OptionList).focus())

    def _set_status(self, message, kind="muted"):
        """Update ``#onb-status`` if present."""
        for st in self.query("#onb-status"):
            pal = get_palette(self._selected_palette)
            color = pal["error"] if kind == "err" else (pal["warn"] if kind == "warn" else pal["muted"])
            st.update(Text(str(message), style=color))

    def _connect_openrouter(self, chosen_model):
        """Validate/save OpenRouter key and set ``chosen_model`` on ``self._engine``."""
        raw_key = ""
        for inp in self.query("#onb-api-key"):
            raw_key = inp.value.strip()
        if self._engine is not None:
            resolved_model = chosen_model
            try:
                _prov, resolved_model = self._engine.parse_model_target(chosen_model)
            except ValueError as exc:
                self._set_status(str(exc), "err")
                return

            if raw_key:
                try:
                    from hotfix_harness.onboarding import verify_provider_connection
                    from hotfix_harness.sovereignty.credentials import save_credential

                    check = verify_provider_connection("openrouter", api_key=raw_key, timeout=3.0)
                    if not check.get("ok"):
                        if check.get("network_error") and not self._allow_offline:
                            self._allow_offline = True
                            self._set_status("%s Click again to save offline anyway." % check.get("message"), "warn")
                            return
                        if not check.get("network_error"):
                            self._set_status(str(check.get("message") or "Invalid API key."), "err")
                            return
                    save_credential("OPENROUTER_API_KEY", raw_key)
                except Exception as exc:
                    self._set_status(str(exc), "err")
                    return
            try:
                self._engine.set_model("openrouter", resolved_model)
            except Exception as exc:
                self._set_status(str(exc), "err")
                return
            self._model_id = resolved_model
        else:
            self._model_id = chosen_model

        if self._single_purpose:
            self.dismiss({"skipped": False, "palette": self._selected_palette, "model": self._model_id, "provider": "openrouter"})
            return
        self._step = "theme"
        self._render_step()

    def _connect_local(self):
        """Validate and connect a local OpenAI-compatible server."""
        url = self.query_one("#onb-local-url", Input).value.strip()
        model_id = self.query_one("#onb-local-model", Input).value.strip() or "default"
        raw_key = self.query_one("#onb-local-key", Input).value.strip()
        loc_list = self.query_one("#onb-local-list", OptionList)
        idx = loc_list.highlighted if loc_list.highlighted is not None else 0
        preset = self._local_options[idx] if 0 <= idx < len(self._local_options) else None
        prov_id = (preset or {}).get("provider", "local-custom")

        if self._engine is not None:
            try:
                from hotfix_harness.config import assert_policy_safe_provider
                from hotfix_harness.onboarding import verify_provider_connection

                assert_policy_safe_provider(prov_id, base_url=url, model_id=model_id, config=self._engine.session.config)
                check = verify_provider_connection(prov_id, base_url=url, api_key=raw_key, timeout=2.0)
                if not check.get("ok") and not self._allow_offline:
                    self._allow_offline = True
                    self._set_status("%s Click again to connect anyway." % check.get("message"), "warn")
                    return
                self._engine.set_model(prov_id, model_id)
            except Exception as exc:
                self._set_status(str(exc), "err")
                return

        self._model_id = model_id
        if self._single_purpose:
            self.dismiss({"skipped": False, "palette": self._selected_palette, "model": self._model_id, "provider": prov_id})
            return
        self._step = "theme"
        self._render_step()

    def on_key(self, event):
        """Support Left/Right on Tier 1 cards and Enter on custom model input."""
        if self._step == "route" and event.key in ("left", "right"):
            self._route = "local" if self._route == "api" else "api"
            self.query_one("#onb-api-card").set_class(self._route == "api", "selected")
            self.query_one("#onb-local-card").set_class(self._route == "local", "selected")
            target = "#onb-choose-api" if self._route == "api" else "#onb-choose-local"
            self.query_one(target, Button).focus()
            event.stop()

    def on_option_list_option_highlighted(self, event):
        """Preview theme immediately on highlight change, or update local URL/model."""
        lid = event.option_list.id
        if lid == "onb-theme-list":
            key = str(event.option.id)
            if key in PALETTES:
                self._selected_palette = key
                self._on_palette_preview(key)
                for prev in self.query("#onb-theme-preview"):
                    prev.update(render_theme_preview(key))
        elif lid == "onb-local-list":
            oid = str(event.option.id)
            if oid.isdigit() and int(oid) < len(self._local_options):
                opt = self._local_options[int(oid)]
                for u in self.query("#onb-local-url"):
                    u.value = opt.get("base_url") or ""
                models = opt.get("models") or []
                if models:
                    for m in self.query("#onb-local-model"):
                        m.value = str(models[0])

    def on_option_list_option_selected(self, event):
        """Handle Enter in theme list or alternate model shortlist."""
        lid = event.option_list.id
        if lid == "onb-theme-list":
            self._selected_palette = str(event.option.id)
            self._on_palette_preview(self._selected_palette)
            self.dismiss({"skipped": False, "palette": self._selected_palette, "model": self._model_id, "provider": self._provider["id"]})
        elif lid == "onb-or-list":
            self._connect_openrouter(str(event.option.id))

    def on_input_submitted(self, event):
        """Submit custom OpenRouter model id or API key on Enter."""
        iid = event.input.id
        if iid == "onb-or-custom" and event.value.strip():
            self._connect_openrouter(event.value.strip())
        elif iid == "onb-api-key":
            custom = ""
            for inp in self.query("#onb-or-custom"):
                custom = inp.value.strip()
            self._connect_openrouter(custom or _recommended_model_id())

    def on_button_pressed(self, event):
        """Handle all onboarding buttons."""
        bid = event.button.id or event.button.name or ""
        if bid == "onb-skip":
            self.dismiss({"skipped": True, "palette": self._selected_palette, "model": self._model_id})
        elif bid == "onb-back":
            self._step = "config" if self._step == "theme" else "route"
            self._render_step()
        elif bid == "onb-choose-api":
            self._route = "api"
            self._step = "config"
            self._render_step()
        elif bid == "onb-choose-local":
            self._route = "local"
            self._step = "config"
            self._render_step()
        elif bid == "onb-use-recommended":
            self._connect_openrouter(_recommended_model_id())
        elif bid == "onb-alt-toggle":
            self._alt_expanded = not self._alt_expanded
            for panel in self.query("#onb-alt-panel"):
                panel.set_class(not self._alt_expanded, "hidden")
            event.button.label = ("Hide other models " + GLYPHS["caret"]) if self._alt_expanded else ("Pick a different model " + GLYPHS["caret"])
        elif bid == "onb-save-local":
            self._connect_local()
        elif bid == "onb-done":
            self.dismiss({"skipped": False, "palette": self._selected_palette, "model": self._model_id, "provider": self._provider["id"]})

    def action_skip_onboarding(self):
        """Escape closes onboarding."""
        self.dismiss({"skipped": True, "palette": self._selected_palette, "model": self._model_id})


class EmptyState(Vertical):
    """Focused welcome card reading real recent sessions from ``engine.list_sessions()``."""

    def __init__(self, on_starter, on_recent, recent_sessions=None, **kwargs):
        super().__init__(id="neo-empty", **kwargs)
        self._on_starter = on_starter
        self._on_recent = on_recent
        self._recent_sessions = list(recent_sessions or [])

    def compose(self):
        """Compose headline, optional recent sessions, and quick-action hints."""
        yield Static("Hotfix Coder", id="neo-empty-title")
        yield Static(
            "Ask a question, inspect the workspace, or describe a change. Type / for commands.",
            id="neo-empty-sub",
        )
        if self._recent_sessions:
            yield Static("RECENT SESSIONS", classes="settings-label")
            yield OptionList(id="neo-empty-recent", classes="modal-options")

    def on_mount(self):
        """Populate real recent sessions when present."""
        for rlist in self.query("#neo-empty-recent"):
            for sess in self._recent_sessions[:5]:
                sid = str(sess.get("session_id") or sess.get("id") or "")
                title = str(sess.get("title") or sid or "Session")
                rlist.add_option(Option("%s  (%s)" % (title[:64], sid[:12]), id=sid))

    def on_option_list_option_selected(self, event):
        """Load the selected real session."""
        if event.option_list.id == "neo-empty-recent":
            self._on_recent(str(event.option.id))


class ReviewModal(CenteredModal):
    """Centered split-pane diff review modal (file list on left, colored diff on right)."""

    def __init__(self, diffs, initial_path=None, palette_name="crimson", motion="full"):
        super().__init__(motion=motion)
        self._diffs = list(diffs)
        self._initial_path = initial_path
        self._palette_name = palette_name
        self._active_idx = 0

    def compose(self):
        """Compose split diff review shell."""
        with Vertical(classes="modal-shell-logs"):
            yield Static("Review Changes", classes="modal-title")
            with Horizontal(id="rev-body"):
                yield OptionList(id="rev-files")
                with VerticalScroll(id="rev-diff-pane"):
                    yield Static("", id="rev-diff-text")
            yield Static("Up/Down switch file  " + GLYPHS["dot"] + "  Esc close", classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button("Close", id="rev-close", classes="modal-close-btn")

    def on_mount(self):
        """Populate changed file list and focus it."""
        super().on_mount()
        flist = self.query_one("#rev-files", OptionList)
        for idx, item in enumerate(self._diffs):
            if self._initial_path and item["path"] == self._initial_path:
                self._active_idx = idx
            flist.add_option(Option("%s  +%d -%d" % (item["path"].split("/")[-1], item["added"], item["removed"]), id=str(idx)))
        if self._diffs:
            flist.highlighted = self._active_idx
        self._paint_diff()
        flist.focus()

    def _paint_diff(self):
        """Render the currently selected file's hunks."""
        pal = get_palette(self._palette_name)
        target = self.query_one("#rev-diff-text", Static)
        if not self._diffs:
            target.update("No edited files in this turn yet.")
            return
        item = self._diffs[self._active_idx]
        text = Text()
        text.append(item["path"] + "\n\n", style="bold " + pal["paper"])
        for line in item.get("hunks") or []:
            if line.startswith("+"):
                text.append(line + "\n", style=pal["diff_add_fg"] + " on " + pal["diff_add_bg"])
            elif line.startswith("-"):
                text.append(line + "\n", style=pal["diff_del_fg"] + " on " + pal["diff_del_bg"])
            elif line.startswith("@@"):
                text.append(line + "\n", style=pal["ice"])
            else:
                text.append(line + "\n", style=pal["muted"])
        target.update(text)

    def on_option_list_option_highlighted(self, event):
        """Switch diff preview as selection moves."""
        if event.option_list.id == "rev-files":
            self._active_idx = int(event.option.id)
            self._paint_diff()

    def on_button_pressed(self, event):
        """Close on Close button."""
        if event.button.id == "rev-close":
            self.dismiss(None)
