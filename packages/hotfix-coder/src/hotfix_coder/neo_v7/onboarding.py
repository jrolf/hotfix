"""Three-step onboarding, DeepSeek-first ModelChooser, Theme previewer, EmptyState, and ReviewModal for Neo V7."""

import os

from rich.cells import cell_len
from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.neo_v7.i18n import (
    LANGUAGES,
    detect_system_language,
    mark,
    normalize_language,
    t,
)

from hotfix_coder.neo_v7.kit import CenteredModal, TablePickerModal
from hotfix_coder.neo_v7.tokens import (
    API_PROVIDERS,
    BRAND_GRADIENT,
    GLYPHS,
    LOCAL_PROVIDERS,
    MODE_COLORS,
    MODES,
    PALETTES,
    get_palette,
    gradient_text,
    lerp_hex,
    short_model_name,
)
from hotfix_coder.neo_v7.wordmark import choose_wordmark, render_wordmark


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
    """Multi-step setup wizard: Language -> Route -> ModelChooser/Config -> Theme."""

    BINDINGS = [
        Binding("escape", "skip_onboarding", "Close", priority=True),
    ]

    def __init__(
        self,
        settings,
        on_palette_preview,
        engine=None,
        start_step="route",
        single_purpose=False,
        on_language_preview=None,
        language_only=False,
    ):
        super().__init__(motion=settings.get("motion", "full"))
        self._settings = settings
        self._on_palette_preview = on_palette_preview
        self._on_language_preview = on_language_preview
        self._engine = engine
        self._step = start_step
        self._started_at_language = start_step == "language"
        self._single_purpose = bool(single_purpose)
        self._language_only = bool(language_only)
        self._selected_language = normalize_language(settings.get("language")) or detect_system_language()
        self._greeting_index = 0
        self._greeting_timer = None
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

    def on_unmount(self):
        """Stop the greeting cycle timer when the modal closes."""
        self._stop_greeting_timer()

    def _stop_greeting_timer(self):
        """Cancel the active greeting rotation timer if running."""
        if self._greeting_timer is not None:
            try:
                self._greeting_timer.stop()
            except Exception:
                pass
            self._greeting_timer = None

    def _advance_greeting(self):
        """Fade to the next language greeting in ``LANGUAGES`` when on the language step."""
        if self._step != "language" or not self.is_mounted:
            self._stop_greeting_timer()
            return
        widgets = list(self.query("#onb-greeting"))
        if not widgets:
            return
        greeting_widget = widgets[0]
        self._greeting_index = (self._greeting_index + 1) % len(LANGUAGES)
        next_text = gradient_text(LANGUAGES[self._greeting_index]["greeting"], BRAND_GRADIENT, bold=True)

        def _swap_and_fade_in():
            if self._step != "language" or not self.is_mounted:
                return
            greeting_widget.update(next_text)
            greeting_widget.styles.animate("opacity", value=1.0, duration=0.3)

        greeting_widget.styles.animate("opacity", value=0.0, duration=0.3, on_complete=_swap_and_fade_in)

    def _step_number(self):
        """Return 1-based step index."""
        order = ["language", "route", "config", "theme"] if self._started_at_language else ["route", "config", "theme"]
        if self._step in order:
            return order.index(self._step) + 1
        return len(order)

    def _dismiss_payload(self, skipped=False):
        """Build the result dict passed to ``dismiss()``, carrying language when started there."""
        payload = {
            "skipped": skipped,
            "palette": self._selected_palette,
            "model": self._model_id,
        }
        if not skipped:
            payload["provider"] = self._provider["id"]
        if self._started_at_language:
            payload["language"] = self._selected_language
        return payload

    def _render_step(self):
        """Rebuild body, step dots, hints, and footer for ``self._step``."""
        self._stop_greeting_timer()
        pal = get_palette(self._selected_palette)
        step_num = self._step_number()
        dots = Text()
        if not self._language_only:
            total = 2 if self._single_purpose else (4 if self._started_at_language else 3)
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

        if self._step == "language":
            title.update("Hotfix Coder")
            self._render_language_step(body, hints)
            footer.mount(Button(t("Continue"), id="onb-lang-continue", classes="onb-foot-btn"))
            if not self._language_only:
                footer.mount(Button(t("Skip for now"), name="onb-skip", classes="onb-foot-btn"))
            return

        if self._step == "route":
            title.update(t("Add Model Connection") if self._single_purpose else t("Welcome to Hotfix Coder"))
            self._render_route_step(body, hints)
            if self._started_at_language:
                footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            footer.mount(Button(t("Skip for now") if not self._single_purpose else t("Cancel"), name="onb-skip", classes="onb-foot-btn"))
            return

        if self._step == "config":
            title.update(t("Connect %(provider)s", provider=self._provider["label"].replace(" (Recommended)", "")))
            self._render_config_step(body, hints)
            footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            footer.mount(Button(t("Skip for now") if not self._single_purpose else t("Cancel"), name="onb-skip", classes="onb-foot-btn"))
            return

        title.update(t("Choose Your Theme"))
        self._render_theme_step(body, hints)
        footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
        footer.mount(Button(t("Open Workspace"), name="onb-done", classes="onb-foot-btn"))

    def _render_language_step(self, body, hints):
        """Render the animated greeting and native-name language picker."""
        self._greeting_index = 0
        initial = gradient_text(LANGUAGES[0]["greeting"], BRAND_GRADIENT, bold=True)
        body.mount(Static(initial, id="onb-greeting"))
        body.mount(Static(t("Choose your language"), id="onb-language-prompt", classes="rail-row"))

        lang_list = OptionList(id="onb-language-list", classes="modal-options")
        body.mount(lang_list)
        hi = 0
        for idx, entry in enumerate(LANGUAGES):
            if entry["id"] == self._selected_language:
                hi = idx
            lang_list.add_option(Option(entry["native"], id=entry["id"]))
        lang_list.highlighted = hi

        hints.update(t("Up/Down choose") + "  " + GLYPHS["dot"] + "  " + t("Enter continue"))
        if self._motion != "off":
            self._greeting_timer = self.set_interval(2.0, self._advance_greeting)
        self.call_after_refresh(lambda: self.query_one("#onb-language-list", OptionList).focus())

    def _render_route_step(self, body, hints):
        """Render Tier 1: Cloud API vs Local Server cards."""
        body.mount(Static(t("Choose how you want to run models:"), classes="rail-row"))
        cards = Horizontal(id="onb-cards")
        body.mount(cards)

        api_cls = "onb-card selected" if self._route == "api" else "onb-card"
        api_card = Vertical(id="onb-api-card", classes=api_cls)
        cards.mount(api_card)
        api_card.mount(Static(t("CLOUD API"), classes="onb-card-kicker"))
        api_card.mount(Static(t("OpenRouter & Frontier APIs"), classes="onb-card-name"))
        api_card.mount(Static(t("DeepSeek V4.1 (recommended) or any OpenRouter model."), classes="onb-card-copy"))
        api_card.mount(Button(t("Connect Cloud API"), id="onb-choose-api", classes="onb-primary-btn"))

        loc_cls = "onb-card selected" if self._route == "local" else "onb-card"
        loc_card = Vertical(id="onb-local-card", classes=loc_cls)
        cards.mount(loc_card)
        loc_card.mount(Static(t("LOCAL SERVER"), classes="onb-card-kicker"))
        loc_card.mount(Static("MLX / Ollama / vLLM", classes="onb-card-name"))
        loc_card.mount(Static(t("Auto-detect local servers on your workstation."), classes="onb-card-copy"))
        loc_card.mount(Button(t("Connect Local Server"), id="onb-choose-local", classes="onb-primary-btn"))

        hints.update(t("Left/Right switch card") + "  " + GLYPHS["dot"] + "  " + t("Enter continue") + "  " + GLYPHS["dot"] + "  " + t("Esc skip"))
        self.call_after_refresh(lambda: self.query_one("#onb-choose-api", Button).focus())

    def _render_config_step(self, body, hints):
        """Render Tier 2: DeepSeek-first ModelChooser for Cloud API, or auto-detect for Local."""
        if self._route == "api":
            rec_id = _recommended_model_id()
            rec_price = _format_price_from_catalog(rec_id, self._catalog)
            existing_key = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())

            rec_card = Vertical(id="onb-rec-card")
            body.mount(rec_card)
            rec_card.mount(Static(t("RECOMMENDED MODEL"), classes="onb-card-kicker"))
            rec_card.mount(Static("DeepSeek V4.1  (%s)" % short_model_name(rec_id), classes="onb-card-name"))
            rec_card.mount(
                Static(
                    t("Best results of the models we tested, and very inexpensive (%(price)s).", price=rec_price),
                    classes="onb-card-copy",
                )
            )
            rec_card.mount(Button(t("Use DeepSeek V4.1"), id="onb-use-recommended", classes="onb-primary-btn"))

            key_placeholder = (
                t("OpenRouter API key already set (leave blank to keep) or paste sk-or-...")
                if existing_key
                else t("Paste OpenRouter API key (sk-or-...)")
            )
            body.mount(Input(placeholder=key_placeholder, password=True, id="onb-api-key", classes="onb-input"))

            toggle_lbl = (t("Hide other models") + " " + GLYPHS["caret"]) if self._alt_expanded else (t("Pick a different model") + " " + GLYPHS["caret"])
            body.mount(Button(toggle_lbl, id="onb-alt-toggle"))

            alt_cls = "" if self._alt_expanded else "hidden"
            alt_panel = Vertical(id="onb-alt-panel", classes=alt_cls)
            body.mount(alt_panel)
            alt_list = OptionList(id="onb-or-list", classes="modal-options")
            alt_panel.mount(alt_list)
            for item in self._shortlist_models():
                price = _format_price_from_catalog(item["id"], self._catalog)
                alt_list.add_option(Option("%s   (%s)" % (short_model_name(item["id"]), price), id=item["id"]))
            alt_panel.mount(
                Input(
                    placeholder=t("Or enter any OpenRouter model id (e.g. openai/gpt-5.4)"),
                    id="onb-or-custom",
                    classes="onb-input",
                )
            )
            body.mount(Static("", id="onb-status", classes="rail-muted"))
            hints.update(t("Enter connect DeepSeek V4.1") + "  " + GLYPHS["dot"] + "  " + t("Click 'Pick a different model' for others"))
            self.call_after_refresh(lambda: self.query_one("#onb-api-key", Input).focus())
            return

        # Local server route
        self._local_options = self._load_local_options()
        loc_list = OptionList(id="onb-local-list", classes="modal-options")
        body.mount(loc_list)
        for idx, opt in enumerate(self._local_options):
            status = t("running") if opt.get("running") else opt.get("base_url", "")
            loc_list.add_option(Option("%s  (%s)" % (opt.get("label") or opt.get("provider"), status), id=str(idx)))
        loc_list.add_option(Option(t("Custom (OpenAI-compatible server)"), id="custom"))
        first_url = self._local_options[0].get("base_url", "http://localhost:8741/v1") if self._local_options else "http://localhost:8741/v1"
        first_mod = (self._local_options[0].get("models") or ["default"])[0] if self._local_options else "default"
        body.mount(Input(value=first_url, placeholder=t("Base URL (e.g. http://localhost:8741/v1)"), id="onb-local-url", classes="onb-input"))
        body.mount(Input(value=first_mod, placeholder=t("Model ID"), id="onb-local-model", classes="onb-input"))
        body.mount(Input(placeholder=t("Optional local API key"), password=True, id="onb-local-key", classes="onb-input"))
        body.mount(Static("", id="onb-status", classes="rail-muted"))
        body.mount(Button(t("Verify & Connect Local Server"), id="onb-save-local", classes="onb-primary-btn"))
        hints.update(t("Up/Down pick server") + "  " + GLYPHS["dot"] + "  " + t("Enter connect") + "  " + GLYPHS["dot"] + "  " + t("Esc close"))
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
        body.mount(Static(t("Select a Theme (Up/Down previews live):"), classes="rail-row"))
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

        hints.update(t("Up/Down preview theme") + "  " + GLYPHS["dot"] + "  " + t("Enter open workspace"))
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
                            self._set_status(t("%(message)s Click again to save offline anyway.", message=check.get("message")), "warn")
                            return
                        if not check.get("network_error"):
                            self._set_status(str(check.get("message") or t("Invalid API key.")), "err")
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
            payload = self._dismiss_payload(skipped=False)
            payload["provider"] = "openrouter"
            self.dismiss(payload)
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
                    self._set_status(t("%(message)s Click again to connect anyway.", message=check.get("message")), "warn")
                    return
                self._engine.set_model(prov_id, model_id)
            except Exception as exc:
                self._set_status(str(exc), "err")
                return

        self._model_id = model_id
        if self._single_purpose:
            payload = self._dismiss_payload(skipped=False)
            payload["provider"] = prov_id
            self.dismiss(payload)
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

    def _advance_from_language(self):
        """Confirm the chosen language and either dismiss or advance to the route step."""
        if self._language_only:
            self.dismiss(self._dismiss_payload(skipped=False))
            return
        self._step = "route"
        self._render_step()

    def on_option_list_option_highlighted(self, event):
        """Preview theme or language immediately on highlight change, or update local URL/model."""
        lid = event.option_list.id
        if lid == "onb-language-list":
            lang_id = str(event.option.id)
            if lang_id != self._selected_language:
                self._selected_language = lang_id
                if callable(self._on_language_preview):
                    self._on_language_preview(lang_id)
                for prompt in self.query("#onb-language-prompt"):
                    prompt.update(t("Choose your language"))
                for hint_w in self.query("#onb-hints"):
                    hint_w.update(t("Up/Down choose") + "  " + GLYPHS["dot"] + "  " + t("Enter continue"))
                for cont in self.query("#onb-lang-continue"):
                    cont.label = t("Continue")
                for btn in self.query(".onb-foot-btn"):
                    if btn.name == "onb-skip":
                        btn.label = t("Skip for now")
        elif lid == "onb-theme-list":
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
        """Handle Enter in language list, theme list, or alternate model shortlist."""
        lid = event.option_list.id
        if lid == "onb-language-list":
            self._selected_language = str(event.option.id)
            if callable(self._on_language_preview):
                self._on_language_preview(self._selected_language)
            self._advance_from_language()
        elif lid == "onb-theme-list":
            self._selected_palette = str(event.option.id)
            self._on_palette_preview(self._selected_palette)
            self.dismiss(self._dismiss_payload(skipped=False))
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
            self.dismiss(self._dismiss_payload(skipped=True))
        elif bid == "onb-lang-continue":
            self._advance_from_language()
        elif bid == "onb-back":
            if self._step == "theme":
                self._step = "config"
            elif self._step == "config":
                self._step = "route"
            elif self._step == "route" and self._started_at_language:
                self._step = "language"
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
            event.button.label = (t("Hide other models") + " " + GLYPHS["caret"]) if self._alt_expanded else (t("Pick a different model") + " " + GLYPHS["caret"])
        elif bid == "onb-save-local":
            self._connect_local()
        elif bid == "onb-done":
            self.dismiss(self._dismiss_payload(skipped=False))

    def action_skip_onboarding(self):
        """Escape closes onboarding."""
        self.dismiss(self._dismiss_payload(skipped=True))


class ResumeSessionModal(TablePickerModal):
    """Session-resume dialog backed by ``engine.list_sessions()``."""

    def __init__(self, sessions, on_select, active_id=None, motion="full"):
        """Normalize session records into When / Title / Turns table rows."""
        rows = []
        for sess in sessions or []:
            sid = str(sess.get("session_id") or sess.get("id") or "")
            when = str(sess.get("updated_at") or sess.get("created_at") or sess.get("local_time") or "-")[:19]
            title = str(sess.get("title") or sid or "Session")[:60]
            turns = str(sess.get("turn_count") or sess.get("turns") or "-")
            rows.append({"id": sid, "cells": [when, title, turns]})
        super().__init__(
            t("Resume Session"),
            [t("When"), t("Title"), t("Turns")],
            rows,
            active_id=active_id,
            on_select=lambda row: on_select(row["id"]),
            motion=motion,
        )


def _shorten_home(path):
    """Replace the user home prefix in ``path`` with ``~``."""
    raw = str(path or ".")
    home = os.path.expanduser("~")
    if home and raw.startswith(home):
        return "~" + raw[len(home):]
    return raw


def pack_rows(widths, available, gap=1):
    """Greedily pack item ``widths`` into rows no wider than ``available`` columns.

    Returns a list of rows, each a list of item indices, in order. ``gap`` columns sit
    between neighbors in a row. An item wider than ``available`` gets a row of its own.

    Example: ``pack_rows([5, 5, 5], 11)`` returns ``[[0, 1], [2]]``.
    """
    rows = []
    current = []
    used = 0
    for idx, width in enumerate(widths):
        need = width if not current else used + gap + width
        if current and need > available:
            rows.append(current)
            current = []
            need = width
        current.append(idx)
        used = need
    if current:
        rows.append(current)
    return rows


# The condensed welcome mode layout puts this many chips on the top row, the rest below.
MODE_TOP_ROW_COUNT = 4


def mode_rows(widths, available, gap=1):
    """Lay out the welcome mode chips as one of two fixed shapes, never free wrapping.

    - Every chip on one line when the whole line fits ``available`` columns.
    - Otherwise the condensed shape: the first ``MODE_TOP_ROW_COUNT`` chips on top and
      the rest on a second line (4 + 3 for the seven modes).

    Free wrapping (``pack_rows``) would give uneven splits like 5 + 2 or 6 + 1 at
    in-between widths; the two fixed shapes keep the chips reading as a deliberate block.
    Only when even the top row cannot fit (a terminal far narrower than Neo supports)
    does it fall back to ``pack_rows``, so no chip is ever cut off.

    Example: ``mode_rows([8] * 7, 200)`` returns ``[[0, 1, 2, 3, 4, 5, 6]]``, and
    ``mode_rows([8] * 7, 60)`` returns ``[[0, 1, 2, 3], [4, 5, 6]]``.
    """
    indices = list(range(len(widths)))
    single_line = sum(widths) + gap * max(len(widths) - 1, 0)
    if single_line <= available:
        return [indices]
    top = indices[:MODE_TOP_ROW_COUNT]
    bottom = indices[MODE_TOP_ROW_COUNT:]
    top_line = sum(widths[i] for i in top) + gap * max(len(top) - 1, 0)
    bottom_line = sum(widths[i] for i in bottom) + gap * max(len(bottom) - 1, 0)
    if top_line > available or bottom_line > available:
        return pack_rows(widths, available, gap=gap)
    return [top, bottom] if bottom else [top]


class WelcomeForge(Vertical):
    """Forge welcome screen: animated ember wordmark, mode chip rows, and three action buttons."""

    # (button id, label) for the action row, in display order.
    _ACTIONS = [
        ("neo-welcome-new", mark("New chat")),
        ("neo-welcome-resume", mark("Resume a session")),
        ("neo-welcome-connect", mark("Connect a model")),
    ]

    def __init__(
        self,
        on_new_chat,
        on_resume,
        on_connect,
        on_mode,
        cwd=".",
        model="",
        mode="coder",
        palette_name="crimson",
        motion="full",
        **kwargs
    ):
        """Store callbacks and initial status metadata."""
        super().__init__(id="neo-empty", **kwargs)
        self._on_new_chat = on_new_chat
        self._on_resume = on_resume
        self._on_connect = on_connect
        self._on_mode = on_mode
        self._cwd = cwd
        self._model = model
        self._mode = mode
        self._palette_name = palette_name
        self._motion = motion
        self._phase = 0.0
        self._timer = None
        self._mode_rows = None
        self._action_rows = None

    def compose(self):
        """Compose block wordmark, tagline, colored mode pipe row, buttons, and status."""
        yield Static("", id="neo-welcome-wordmark")
        yield Static("Patch fast. Ship clean.", id="neo-welcome-tagline")
        # Mode chips show as one line or as 4 + 3 (``mode_rows``), chosen in ``_layout_rows``.
        yield Vertical(id="neo-welcome-modes")
        yield Vertical(id="neo-welcome-actions")
        yield Static("", id="neo-welcome-status")

    def on_mount(self):
        """Park the stage at the top, render the wordmark, rows, and status, start the ember."""
        # The welcome card is read from the top; following the tail would hide the wordmark.
        park = getattr(self.parent, "park_top", None)
        if callable(park):
            park()
        self._paint_wordmark()
        self._layout_rows()
        self._paint_status()
        self._sync_timer()

    def _sync_timer(self):
        """Animate the ember gradient only when motion is not ``off``."""
        want = self._motion != "off"
        if want and self._timer is None:
            self._timer = self.set_interval(0.12, self._tick_ember)
        elif not want and self._timer is not None:
            self._timer.stop()
            self._timer = None

    def _tick_ember(self):
        """Shift the ember phase so heat travels left to right across the wordmark."""
        if not self.is_attached or self._motion == "off":
            return
        # 0.09 per 0.12 s tick: one full sweep about every 1.3 s.
        self._phase = (self._phase + 0.09) % 1.0
        self._paint_wordmark()

    def on_resize(self):
        """Re-fit the wordmark variant and re-pack the mode chip and action rows."""
        self._paint_wordmark()
        self._layout_rows()

    def _available_width(self):
        """Columns inside the welcome card's border and padding."""
        return int(self.content_size.width or self.size.width or 80)

    def _wordmark_row_budget(self):
        """Rows the wordmark may use so the whole card fits the visible stage.

        Measured from the live layout: the stage's visible height minus every
        row of the card that is not the wordmark (chrome, tagline, mode rows, actions,
        status, margins). Before the first layout there is nothing to measure, so the
        budget is generous and the first resize corrects it.
        """
        stage = self.parent
        marks = list(self.query("#neo-welcome-wordmark"))
        if stage is None or not marks or not self.size.height:
            return 24
        margin = self.styles.margin
        card_rows = self.outer_size.height + margin.top + margin.bottom
        other_rows = card_rows - marks[0].size.height
        # The welcome view is parked at the top, so the stage's bottom tail pad never
        # needs to be on screen; only the top padding eats into the visible rows.
        visible = int(stage.size.height or 0) - stage.styles.padding.top
        return max(visible - other_rows, 1)

    def _paint_wordmark(self):
        """Render the best-fitting wordmark variant with ``BRAND_GRADIENT`` at ``self._phase``."""
        if not self.is_attached:
            return
        lines = choose_wordmark(self._available_width(), self._wordmark_row_budget())
        art = render_wordmark(lines, stops=BRAND_GRADIENT, phase=self._phase)
        for wm in self.query("#neo-welcome-wordmark"):
            wm.update(art)

    def _mode_label(self, mode_id):
        """Return the colored chip label for ``mode_id`` (bold when it is the active mode)."""
        color = MODE_COLORS.get(mode_id, "#67c8ff")
        text = next((m["label"] for m in MODES if m["id"] == mode_id), mode_id)
        style = ("bold " + color) if mode_id == self._mode else color
        return Text(text, style=style)

    def _layout_rows(self):
        """Pack the mode chips and the action buttons into centered rows that fit."""
        mode_ids = [m["id"] for m in MODES]
        chip_widths = [cell_len(m["label"]) + 2 for m in MODES]
        self._mode_rows = self._pack_into(
            "#neo-welcome-modes",
            chip_widths,
            1,
            self._mode_rows,
            lambda idx: Button(self._mode_label(mode_ids[idx]), name="wmode-" + mode_ids[idx], classes="welcome-mode-btn"),
            lambda: Static(GLYPHS["pipe_h"], classes="welcome-mode-pipe"),
            "welcome-mode-row",
            layout=mode_rows,
        )
        # Action buttons: label + 2 line-pad + 2 padding + 2 border, plus 1 margin per side.
        action_widths = [cell_len(t(spec[1])) + 8 for spec in self._ACTIONS]
        self._action_rows = self._pack_into(
            "#neo-welcome-actions",
            action_widths,
            0,
            self._action_rows,
            lambda idx: Button(t(self._ACTIONS[idx][1]), id=self._ACTIONS[idx][0], classes="welcome-act-btn"),
            None,
            "welcome-act-row",
        )

    def _pack_into(self, holder_id, widths, gap, previous, make_item, make_gap, row_class, layout=pack_rows):
        """Rebuild ``holder_id`` as rows of items packed to the card width; return the rows.

        Items are laid out by ``layout`` (``pack_rows`` by default; the mode chips use
        ``mode_rows``), so none is ever cut off. Rows are rebuilt only when the layout
        differs from ``previous``, so resizes that keep the same rows cost nothing.
        ``make_gap`` (optional) builds the separator between neighbors.
        """
        if not self.is_attached:
            return previous
        rows = layout(widths, self._available_width(), gap=gap)
        holders = list(self.query(holder_id))
        if rows == previous or not holders:
            return previous if not holders else rows
        holder = holders[0]
        holder.remove_children()
        for row in rows:
            items = []
            for pos, idx in enumerate(row):
                if pos > 0 and make_gap is not None:
                    items.append(make_gap())
                items.append(make_item(idx))
            holder.mount(Horizontal(*items, classes=row_class))
        return rows

    def _paint_status(self):
        """Render workspace, short model name, and active mode on one dim line."""
        if not self.is_attached:
            return
        pal = get_palette(self._palette_name)
        dot = "  " + GLYPHS["dot"] + "  "
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append(_shorten_home(self._cwd), style=pal["muted"])
        line.append(dot + (short_model_name(self._model) or "no model"), style=pal["body"])
        mode_lbl = next((m["label"] for m in MODES if m["id"] == self._mode), self._mode)
        line.append(dot + mode_lbl, style=MODE_COLORS.get(self._mode, pal["ice"]))
        for st in self.query("#neo-welcome-status"):
            st.update(line)

    def refresh_status(self, cwd=None, model=None, mode=None, palette_name=None, motion=None):
        """Update welcome status line and animation state when app state changes."""
        if cwd is not None:
            self._cwd = cwd
        if model is not None:
            self._model = model
        if mode is not None:
            self._mode = mode
        if palette_name is not None:
            self._palette_name = palette_name
        if motion is not None:
            self._motion = motion
            self._sync_timer()
        # Reset cached action rows so a language switch rebuilds button labels and widths.
        self._action_rows = None
        self._paint_status()
        for btn in self.query(".welcome-mode-btn"):
            bname = str(btn.name or "")
            if bname.startswith("wmode-"):
                btn.label = self._mode_label(bname[len("wmode-"):])

    def on_button_pressed(self, event):
        """Handle mode pipe clicks and New chat / Resume / Connect buttons."""
        bid = event.button.id or ""
        bname = str(event.button.name or "")
        if bname.startswith("wmode-"):
            event.stop()
            self._on_mode(bname[len("wmode-"):])
            return
        if bid == "neo-welcome-new":
            event.stop()
            self._on_new_chat()
        elif bid == "neo-welcome-resume":
            event.stop()
            self._on_resume()
        elif bid == "neo-welcome-connect":
            event.stop()
            self._on_connect()


EmptyState = WelcomeForge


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
            yield Static(t("Review Changes"), classes="modal-title")
            with Horizontal(id="rev-body"):
                yield OptionList(id="rev-files")
                with VerticalScroll(id="rev-diff-pane"):
                    yield Static("", id="rev-diff-text")
            yield Static(t("Up/Down switch file") + "  " + GLYPHS["dot"] + "  " + t("Esc close"), classes="modal-hints")
            with Horizontal(classes="modal-footer"):
                yield Button(t("Close"), id="rev-close", classes="modal-close-btn")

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
            target.update(t("No edited files in this turn yet."))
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
