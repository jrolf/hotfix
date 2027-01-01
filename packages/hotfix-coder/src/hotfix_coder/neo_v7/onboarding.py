"""First-run onboarding (splash, language, route, connect, theme), the welcome forge, and pickers for Neo V7."""

import os
import threading
import urllib.parse

from rich.cells import cell_len
from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.widgets import Button, DataTable, Input, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_harness.certification import provider_label_from_url
from hotfix_harness.onboarding import custom_provider_id, custom_secret_slot

from hotfix_coder.neo_v7.i18n import (
    LANGUAGES,
    detect_system_language,
    mark,
    normalize_language,
    t,
)

from hotfix_coder.environment_notice import NOTICE_HEADER
from hotfix_coder.neo_v7.kit import CenteredModal, NeoInput, PickerTable, TablePickerModal, fade_in, friendly_time, refresh_text_backgrounds
from hotfix_coder.neo_v7.syntax import diff_content
from hotfix_coder.neo_v7.tokens import (
    API_PROVIDERS,
    BRAND_GRADIENT,
    GLYPHS,
    LOCAL_PROVIDERS,
    MODE_COLORS,
    MODES,
    PALETTES,
    get_palette,
    resolve_palette_id,
    gradient_text,
    lerp_hex,
    short_model_name,
)
from hotfix_coder.neo_v7.wordmark import choose_wordmark, render_wordmark


def route_cards_stacked(width, height):
    """Return True when the two setup cards should stack instead of sitting side by side.

    Below 100 columns the two cards and their buttons no longer fit on one
    row. Below 30 rows the stacked copy would crowd the buttons, so the
    cards stack and the copy is hidden.
    """
    return int(width or 0) < 100 or int(height or 0) < 30


def _recommended_model_id():
    """Return the single canonical recommended OpenRouter model ID from harness onboarding."""
    try:
        from hotfix_harness.onboarding import RECOMMENDED_OPENROUTER_MODELS

        return str(RECOMMENDED_OPENROUTER_MODELS[0])
    except Exception:
        return "deepseek/deepseek-v4.1-flash-1017"


def _catalog_models(engine=None):
    """Return the full policy-filtered catalog for the connect flow.

    ``SessionEngine.list_models`` lists only providers that are already set up.
    This screen is how a provider gets set up, so it needs every model that
    provider's catalog names (prices and display names) before the key is saved.
    The session's serving policy is still applied. When the catalog cannot be
    loaded, the engine's own list is the fallback (fixture engines in tests).
    """
    try:
        from hotfix_harness.llm_factory import list_catalog_models

        config = None
        cwd = None
        if engine is not None and getattr(engine, "session", None) is not None:
            config = getattr(engine.session, "config", None)
            cwd = getattr(engine.session, "cwd", None)
        items = list(list_catalog_models(config=config, cwd=cwd) or [])
        if items:
            return items
    except Exception:
        pass
    if engine is not None and hasattr(engine, "list_models"):
        try:
            return list(engine.list_models() or [])
        except Exception:
            return []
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
    # Unknown price: say nothing rather than a vague placeholder next to every model.
    return ""


# Where a person creates an OpenRouter key; the Connect step links here.
OPENROUTER_KEYS_URL = "https://openrouter.ai/keys"

# A real OpenRouter key is about 73 characters; anything under this is a partial copy.
_MIN_OPENROUTER_KEY_LENGTH = 40


def openrouter_key_problem(key, has_saved_key=False):
    """Return a plain explanation of what is wrong with a pasted OpenRouter ``key``, or ``""``.

    This runs before any network call so the common copy mistakes get an instant,
    specific answer instead of a generic HTTP 401 from OpenRouter. ``key`` should
    already have its whitespace removed. An empty ``key`` is fine when
    ``has_saved_key`` is true (the person keeps the key they saved earlier).

    Example: ``openrouter_key_problem("sk-or-v1-abc...xyz")`` explains that this is
    the shortened key from OpenRouter's key list, not the full key.
    """
    if not key:
        if has_saved_key:
            return ""
        return t("Paste your OpenRouter API key first. You can create one at openrouter.ai/keys.")
    # OpenRouter's key list shows keys shortened with "..."; only creation shows the full key.
    if "..." in key or "\u2026" in key:
        return t(
            "That looks like the shortened key from OpenRouter's key list. OpenRouter shows "
            "the full key only once, when you create it. Create a new key and paste the whole thing."
        )
    if not key.startswith("sk-or-"):
        return t("OpenRouter keys start with sk-or-v1-. Check that you copied the whole key.")
    if len(key) < _MIN_OPENROUTER_KEY_LENGTH:
        return t("That key looks too short. Copy the whole key from OpenRouter and paste it again.")
    return ""


def _url_site(url):
    """Return the host and path of ``url`` without the scheme, for short labels.

    Example: ``_url_site("https://console.anthropic.com/settings/keys")`` is
    ``"console.anthropic.com/settings/keys"``.
    """
    parsed = urllib.parse.urlparse(str(url or "").strip())
    if not parsed.netloc:
        return str(url or "")
    return (parsed.netloc + parsed.path).rstrip("/")


def named_cloud_providers():
    """Return the named cloud providers shown on the setup list.

    ``custom_api`` stays in ``API_PROVIDERS`` so a saved custom connection
    still has an id. The list itself no longer shows that row; Custom
    Connection is a separate button under the list.
    """
    named = []
    for prov in API_PROVIDERS:
        if prov["id"] != "custom_api":
            named.append(prov)
    return named


def centered_label(text, width):
    """Pad ``text`` with spaces so it sits in the middle of ``width`` cells.

    Used on the first-run language list, where each native name is centered
    in its row. A name that is already as wide as the row is returned unchanged.

    Example: ``centered_label("English", 11)`` is ``"  English"``.
    """
    label = str(text or "")
    width = int(width or 0)
    extra = width - cell_len(label)
    if extra <= 0:
        return label
    left = extra // 2
    return (" " * left) + label


def link_choice_label(text):
    """Return a Connect-page helper row: the chevron, a space, then ``text``.

    Example: ``link_choice_label("How do I get a key?")`` starts with the
    chevron glyph so the row reads as a clickable choice.
    """
    return GLYPHS["chevron"] + " " + str(text or "")


def key_help_instruction_lines(provider_id):
    """Return the numbered key-help steps for ``provider_id``.

    OpenRouter includes a credit step and the ``sk-or-`` prefix. Other
    providers skip credit and keep the numbering sequential. No line names
    a price.
    """
    if provider_id == "openrouter":
        return [
            t("1. Open the key page and sign in, or create a free account."),
            t("2. Add a small amount of credit."),
            t("3. Choose Create Key."),
            t("4. Copy the key. It starts with sk-or-."),
            t("5. Come back here, paste the key into the key box, and click Connect."),
        ]
    return [
        t("1. Open the key page and sign in, or create a free account."),
        t("2. Choose Create Key."),
        t("3. Copy the key."),
        t("4. Come back here, paste the key into the key box, and click Connect."),
    ]


def fit_cell(text, width):
    """Truncate ``text`` to ``width`` cells, ending with ``...`` when needed.

    Example: ``fit_cell("DeepSeek V4.1 Flash", 10)`` is ``"DeepSee..."``.
    """
    label = str(text or "")
    width = int(width or 0)
    if width <= 0:
        return ""
    if cell_len(label) <= width:
        return label
    if width <= 3:
        return "." * width
    kept = ""
    for char in label:
        if cell_len(kept + char) > width - 3:
            break
        kept += char
    return kept + "..."


def sort_setup_models(rows, recommended=None):
    """Sort Choose a Model rows: certified first, then recommended ids, then the rest.

    ``rows`` is a list of dicts with at least ``id`` and ``certified``.
    """
    recommended = list(recommended or [])
    rank = {}
    for index, model_id in enumerate(recommended):
        rank[str(model_id)] = index

    def _key(row):
        certified = 0 if row.get("certified") else 1
        model_id = str(row.get("id") or "")
        rec = rank.get(model_id, len(recommended) + 1)
        return (certified, rec, model_id)

    ordered = list(rows or [])
    ordered.sort(key=_key)
    return ordered


def models_action_label(certified):
    """Primary button text on Choose a Model."""
    if certified:
        return t("Chat with Hotfix")
    return t("Select a model.")


def models_table_shows_prices(width):
    """Return True when Choose a Model has room for the two price columns.

    At 80 columns the dialog is already tight, so the table keeps mark, Model,
    and ID only. Wider windows add ``$ in`` and ``$ out``.
    """
    return int(width or 0) > 80


def tour_capability_rows():
    """Return the four What Hotfix Can Do rows: label, mode color key, sentence.

    Each label uses a different mode hue so the four capabilities stay
    visually distinct on the first tour page.
    """
    return [
        (
            t("Build and fix"),
            "planner",
            t("Reads your files, writes and edits code, runs commands and tests, and shows you every change."),
        ),
        (
            t("Research"),
            "explorer",
            t("Searches the web, reads pages and documents, and answers with sources."),
        ),
        (
            t("Connect"),
            "inventor",
            t("Works with GitHub, email, Telegram, and other apps you already use, once you connect them."),
        ),
        (
            t("Automate"),
            "executor",
            t("Runs routines on your computer, on your schedule: a morning briefing, a nightly check, or one job after another."),
        ),
    ]


def _local_status_label(option):
    """One-word-ish status for a detected local server row."""
    if option.get("ready"):
        detected = option.get("detected_models") or []
        if detected:
            return t("ready, serving %(model)s", model=short_model_name(detected[0]))
        return t("ready")
    if option.get("auth_required"):
        return t("needs an API key")
    if option.get("reachable"):
        return t("running, no model loaded")
    return t("not running")


def found_route_label(row):
    """Return one list row for a connection discovery found: name, model, and where it is."""
    name = str(row.get("provider_name") or row.get("provider") or "")
    model = short_model_name(str(row.get("model") or ""))
    if row.get("kind") == "local":
        where = t("running at %(address)s", address=_url_site(row.get("base_url") or ""))
    else:
        where = t("key found in %(source)s", source=str(row.get("source") or ""))
    return "%s   %s   (%s)" % (name, model, where)


def pending_from_found_route(row):
    """Build the pending-connection dict for a found route.

    ``raw_key`` stays empty and ``stored_key`` is True, so certification resolves the
    key where it already lives and nothing is copied into ``secrets.json``.
    ``auto_pick`` tells ``_connection_ready`` to certify ``default_model`` directly
    instead of opening the model list. A cloud route sends no base URL, so the
    catalog address is used and no provider override is written.
    """
    is_local = row.get("kind") == "local"
    return {
        "provider": str(row.get("provider") or ""),
        "base_url": str(row.get("base_url") or "") if is_local else "",
        "raw_key": "",
        "slot": str(row.get("secret_slot") or ""),
        "label": str(row.get("provider_name") or row.get("provider") or ""),
        "custom": False,
        "local": is_local,
        "default_model": str(row.get("model") or ""),
        "auto_pick": True,
        "stored_key": True,
    }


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
    """Setup wizard and the one standard add-model flow, in one centered box.

    Steps, in order (``_step_order`` lists the ones that apply):

    - ``welcome``: a brand new install. The animated wordmark with one "Get Started" button.
    - ``language``: language only or language first (``language_only`` decides).
    - ``theme`` (first run only, right after language): "Choose Your Theme" plus the
      live preview. Continue saves the palette and walks on. The add-model flow never
      shows this step.
    - ``tour_what``, ``tour_more``, ``tour_yolo``: three teaching pages after the theme.
      The last page asks the person to acknowledge YOLO mode before setup continues.
    - ``found`` (first run only, and only when something is already usable): connections
      already on this machine. One button connects. A link opens the normal flow.
    - ``route``: Cloud API or Local server. Every add-model entry starts here; nothing
      assumes a cloud provider or OpenRouter.
    - ``provider`` (cloud only): OpenRouter, Anthropic, Gemini, OpenAI, Cerebras, Groq, DeepSeek.
      One line per row; named providers show "key saved" or "no key" in one column.
      Custom Connection is a separate button under the list.
    - ``config``: the cloud key (a saved key is reused when the field is left blank) or the
      local server address. The check runs on a worker thread so the box keeps painting.
    - ``models``: the provider's live model list from that check, filterable, and any typed
      id is accepted. Picking one saves the connection (``models.json``) and key
      (``secrets.json``). A failed check never reaches this step, so it saves nothing.
      The step always shows, with the recommended model highlighted, so Enter keeps it.
      Only a found connection that already names its model goes past it.
    - ``switch`` (``single_purpose`` only): "Switch to <new> now" or "Keep <current>".
      First-run setup ends on ``models``. Connection confirmation lives on that page.

    ``start_step`` picks the entry point (``welcome``, ``language``, or ``route``).
    ``single_purpose`` is the add-model flow opened from the workspace; it closes after the
    switch question and its result carries ``added`` and ``switched`` so the app can reopen
    the model picker on the new row. Every action is a clickable button or list row, and
    Enter does the same as the main button.
    """

    BINDINGS = [
        Binding("escape", "skip_onboarding", "Close", priority=True),
    ]

    # The model step shows at most this many rows; OpenRouter lists hundreds and the filter
    # (or a typed id) reaches the rest.
    MAX_MODEL_ROWS = 300

    def __init__(
        self,
        settings,
        on_palette_preview,
        engine=None,
        start_step="route",
        single_purpose=False,
        on_language_preview=None,
        language_only=False,
        found_routes=None,
        save_settings=None,
    ):
        super().__init__(motion=settings.get("motion", "full"))
        self._settings = settings
        self._save_settings = save_settings
        self._yolo_only = start_step == "tour_yolo"
        self._key_help_return = ""
        self._on_palette_preview = on_palette_preview
        self._on_language_preview = on_language_preview
        self._engine = engine
        self._step = start_step
        # The splash always leads into the language step, so both count as "started at language".
        self._started_at_language = start_step in ("welcome", "language")
        self._single_purpose = bool(single_purpose)
        self._language_only = bool(language_only)
        # None means discovery has not run yet. The add-model flow never offers found routes.
        if self._single_purpose:
            self._found_routes = []
        elif found_routes is not None:
            self._found_routes = list(found_routes)
        else:
            self._found_routes = None
        # True after the person connects from the found step, so Back returns there.
        self._via_found = False
        # A threading.Event while a browser sign-in is waiting for OpenRouter.
        self._signin_cancel = None
        self._selected_language = normalize_language(settings.get("language")) or detect_system_language()
        self._greeting_index = 0
        self._greeting_timer = None
        self._ember_timer = None
        self._ember_phase = 0.0
        self._route = "api"
        self._provider = API_PROVIDERS[0]
        self._catalog = _catalog_models(engine)
        self._model_id = _recommended_model_id()
        self._local_options = []
        self._selected_palette = resolve_palette_id(settings.get("palette", "flame"))
        # Highlighting a theme only previews it, so Esc can return to this one.
        self._opening_palette = self._selected_palette
        self._allow_offline = False
        # True while a connection check worker is out; repeat clicks and Enter are ignored.
        self._connecting = False
        # Bumped on every step rebuild; a check that answers after the person moved on is dropped.
        self._connect_attempt = 0
        # Set after a verified connection. Choose a Model shows this confirmation.
        self._connected_note = ""
        # Serialized rebuild: overlapping _render_step calls collapse into one pass
        # that waits for Textual's async remove_children before mounting the next step.
        self._render_pending = False
        self._render_in_flight = False
        # The checked-but-unsaved connection (provider, base URL, pasted key, secret slot,
        # label, local or custom), filled by a successful check and read by the model step.
        self._pending = {}
        self._live_models = []
        self._listed_rows = []
        self._models_note = ""
        # True when a short detected list registered every model and skipped picking.
        self._skipped_models = False
        # The text typed into the model filter when it is not a listed id ("Use: <id>").
        self._typed_model = ""
        # ``{"provider", "model"}`` once a connection is saved.
        self._added = {}
        # Remembered across Back so the local form keeps what the person typed.
        self._custom_url = ""
        # True after Custom Connection on the local step, so Check treats the URL as custom.
        self._local_custom = False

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
        """Render the initial step and fade the box in."""
        super().on_mount()
        if self._motion == "full":
            fade_in(self.query_one("#onb-shell"), duration=0.25)
        if self._step == "route":
            # A returning install that still has no model walks the tour once
            # when YOLO has not been acknowledged, then lands on found or route.
            if not self._single_purpose and not self._yolo_acknowledged():
                self._step = "tour_what"
            else:
                self._step = self._first_connect_step()
        self._render_step()
        # Textual can call on_mount before is_mounted is true. Paint anyway:
        # compose has already created the body, and waiting leaves an empty dialog.
        if self._render_pending:
            self._rebuild_step_now()
        if self._render_pending:
            self.call_after_refresh(self._rebuild_step_now)

    def on_unmount(self):
        """Stop the greeting and ember timers, and any browser sign-in, when the modal closes."""
        self._cancel_signin()
        self._stop_greeting_timer()

    def _cancel_signin(self):
        """Stop a waiting browser sign-in so the loopback listener does not outlive the step."""
        if self._signin_cancel is not None:
            self._signin_cancel.set()
            self._signin_cancel = None

    def on_resize(self, event):
        """Re-fit the splash wordmark to the new window size."""
        if self._step == "welcome":
            self._paint_splash()
        self._fit_body()
        self._sync_route_cards()

    def on_click(self, event):
        """Cancel setup on a click outside the box; pick a route card on a click inside it.

        A click that lands on the dimmed area reaches this screen itself
        (``event.widget is self``). It does what Esc does (``action_skip_onboarding``):
        setup closes, and on the switch question the current model is kept. A check
        that is still running is dropped when its answer arrives, because the screen
        is no longer attached.

        Buttons stop their own clicks, so any other click that reaches here on the
        route step landed on a card's text or padding and picks that card.
        """
        # The base class would also close on an outside click; this handler decides instead.
        event.prevent_default()
        if event.widget is self:
            event.stop()
            self.action_skip_onboarding()
            return
        if self._step != "route":
            return
        widget = event.widget
        while widget is not None and widget is not self:
            if widget.id == "onb-api-card":
                self._choose_route("api")
                return
            if widget.id == "onb-local-card":
                self._choose_route("local")
                return
            widget = widget.parent

    def _stop_greeting_timer(self):
        """Cancel the greeting rotation and splash ember timers if running."""
        for name in ("_greeting_timer", "_ember_timer"):
            timer = getattr(self, name)
            if timer is None:
                continue
            try:
                timer.stop()
            except Exception:
                pass
            setattr(self, name, None)

    def _advance_greeting(self):
        """Fade to the next language greeting in ``LANGUAGES`` when on the language step."""
        if self._step != "language" or not self.is_mounted:
            self._stop_greeting_timer()
            return
        # Resting (see ``kit.ambient_awake``): keep the greeting that is showing.
        if not getattr(self.app, "ambient_awake_now", True):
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
            greeting_widget.styles.animate("opacity", value=1.0, duration=0.3, on_complete=lambda: refresh_text_backgrounds(greeting_widget))

        greeting_widget.styles.animate("opacity", value=0.0, duration=0.3, on_complete=_swap_and_fade_in)

    def _step_order(self):
        """Return the steps this run walks through, in order (the splash is not a numbered step)."""
        order = []
        if self._yolo_only:
            return ["tour_yolo"]
        if self._started_at_language:
            order.append("language")
            # Theme sits right after language on first run. The add-model flow
            # never asks for a theme, and a language-only pass dismisses first.
            if not self._single_purpose and not self._language_only:
                if self._offer_dictation():
                    order.append("dictation")
                order.append("theme")
        # First run always walks the tour. A later add-model flow never does.
        # A returning install that still lacks a model sees the tour until YOLO
        # is acknowledged, so the person cannot connect without that page.
        if not self._single_purpose and (self._started_at_language or not self._yolo_acknowledged()):
            order.extend(["tour_what", "tour_more", "tour_yolo"])
        if self._found_routes:
            order.append("found")
        # A found route skips the route, provider, and key steps.
        if self._via_found:
            order.append("models")
            if self._offer_dictation():
                order.append("dictation")
            return order
        order.append("route")
        if self._route == "api":
            order.append("provider")
        order.extend(["config", "models"])
        if self._single_purpose:
            order.append("switch")
        elif self._offer_dictation() and "dictation" not in order:
            order.append("dictation")
        return order

    def _step_number(self):
        """Return the 1-based step index for the dots."""
        order = self._step_order()
        if self._step in order:
            return order.index(self._step) + 1
        return len(order)

    def _provider_name(self):
        """Return the chosen cloud provider's display label."""
        if self._provider.get("id") == "custom_api":
            return t("Custom Connection")
        return self._provider["label"]

    def _dismiss_payload(self, skipped=False):
        """Build the result dict passed to ``dismiss()``, carrying language when started there."""
        payload = {
            "skipped": skipped,
            "palette": self._selected_palette,
            "model": self._model_id,
        }
        if not skipped:
            payload["provider"] = self._added.get("provider") or self._provider["id"]
        if self._added:
            payload["added"] = dict(self._added)
        if self._started_at_language:
            payload["language"] = self._selected_language
        return payload

    def _render_step(self):
        """Ask for a rebuild of the current step.

        Textual's ``remove_children`` is asynchronous. Mounting the next step
        before the previous widgets have left collides on shared ids and can
        leave the dialog empty. This method only marks a rebuild as pending
        and, when none is in flight, schedules one serialized pass. Overlapping
        callers collapse into that one pass, which always paints the latest
        ``self._step``.

        Unit tests call handlers on an unmounted screen. When the screen is
        not attached, the rebuild runs at once so those tests still see the
        new step without waiting on the event loop.
        """
        self._render_pending = True
        # Compose creates the body before is_mounted flips. Paint as soon as
        # those widgets can be queried, otherwise the dialog stays empty.
        body_widgets = list(self.query("#onb-body"))
        if not body_widgets:
            return
        if not self.is_attached or not list(body_widgets[0].children):
            self._rebuild_step_now()
            return
        if self._render_in_flight:
            return
        self._render_in_flight = True
        self.call_later(self._rebuild_step_async)

    def _rebuild_step_now(self):
        """Synchronous rebuild used for the first paint and for unmounted tests."""
        try:
            body = self.query_one("#onb-body", Vertical)
            footer = self.query_one("#onb-footer", Horizontal)
        except Exception:
            return
        # remove_children is asynchronous. Calling it on the first paint, then
        # mounting at once, lets the later removal wipe the new widgets and
        # leave the empty dialog. Only clear when something is already there,
        # and only on this sync path when the screen is not live.
        if list(body.children) or list(footer.children):
            body.remove_children()
            footer.remove_children()
        self._render_pending = False
        self._paint_built_step()

    async def _rebuild_step_async(self):
        """Await child removal, then paint the latest pending step.

        The loop runs while ``_render_pending`` is set, so a rebuild requested
        during ``remove_children`` is painted after the widgets have left.
        ``_render_in_flight`` always clears in ``finally``.
        """
        try:
            while self._render_pending and self.is_attached:
                self._render_pending = False
                body = self.query_one("#onb-body", Vertical)
                footer = self.query_one("#onb-footer", Horizontal)
                await body.remove_children()
                await footer.remove_children()
                # A newer request arrived while children were leaving. Loop
                # and paint that latest step instead of the stale one.
                if self._render_pending:
                    continue
                self._paint_built_step()
        finally:
            self._render_in_flight = False
            if self._render_pending and self.is_attached:
                self._render_in_flight = True
                self.call_later(self._rebuild_step_async)

    def _paint_built_step(self):
        """Rebuild the current step, then dress the title and fit the body to the window."""
        # Title and hint widgets are reused on every page, so nothing may stay highlighted.
        self.clear_selection()
        self._build_step()
        title = self.query_one("#onb-title", Static)
        plain = str(title.render())
        if plain:
            title.update(gradient_text(plain, BRAND_GRADIENT, bold=True))
        self._sync_footer_stack()
        self._fit_body()

    def _sync_footer_stack(self):
        """Stack the footer when it holds a tall button, or when the window is narrow.

        A filled primary is three rows. Beside Back and Skip on one row it
        clips the long Skip label, so those pages stack.
        """
        footers = list(self.query("#onb-footer"))
        if not footers:
            return
        footer = footers[0]
        stacked = int(self.app.size.width or 0) < 90
        if list(footer.query(".onb-primary-btn, .neo-pipe-btn")):
            stacked = True
        footer.set_class(stacked, "-stack")

    def _focus_later(self, selector):
        """Focus ``selector`` after the next refresh, if that widget is still mounted.

        ``query_one`` raises when a serialized rebuild has already replaced the
        step. ``query`` returns an empty result, so a stale focus request is a
        no-op instead of an error.
        """
        def _focus():
            widgets = list(self.query(selector))
            if widgets:
                widgets[0].focus()

        self.call_after_refresh(_focus)

    def _fit_body(self):
        """Cap the body height so the box never outgrows the window; a tall step scrolls inside.

        The box itself is capped at 90% of the window. Everything in it that is not the
        body takes ten rows: border 2, padding 2, title row 1 + margin 1, hints 1 +
        margin 1, footer 1 + margin 1. The splash has no title row or footer (six rows).
        The body gets the rest and scrolls (``overflow-y: auto``) when a step needs more.
        """
        if not self.size.height:
            return
        # Footer used to be one row of text buttons. A filled primary is three
        # rows, and a stacked footer adds Back and Skip under it, so the body
        # budget has to give those rows back or the dialog clips.
        footer_rows = 1
        for footer in self.query("#onb-footer"):
            stacked = "-stack" in footer.classes
            tall = False
            counted = 0
            for child in footer.children:
                classes = child.classes
                if "onb-primary-btn" in classes or "neo-pipe-btn" in classes:
                    tall = True
                    counted += 3
                else:
                    counted += 1
            # Tall buttons always stack, so the footer height is the sum of
            # those rows even before the -stack class is visible to a query.
            if stacked or tall:
                footer_rows = max(counted, 1)
        chrome = (9 + footer_rows) if self._step != "welcome" else 6
        # A short window hides the hint line, so that row returns to the body.
        if int(self.size.height or 0) <= 24:
            chrome = max(chrome - 2, 6)
        fraction = 0.96 if int(self.size.height or 0) <= 24 else 0.9
        budget = max(int(self.size.height * fraction) - chrome, 6)
        self.query_one("#onb-body").styles.max_height = budget
        # The theme step's last row is Continue; the theme list gives up rows so that
        # button stays on screen. Eight rows are the label, split margin, and button.
        for split in self.query("#onb-theme-split"):
            split.styles.height = max(5, min(13, budget - 8))
        # Same for the language step's Continue. The greeting (five rows) is decoration and
        # steps aside on a short window; the prompt and button take seven more rows.
        show_greeting = budget >= 18
        for greeting in self.query("#onb-greeting"):
            greeting.display = show_greeting
        for lang_list in self.query("#onb-language-list"):
            lang_list.styles.max_height = max(3, min(9, budget - (12 if show_greeting else 7)))
        # The model and provider lists give up rows so their buttons stay on screen.
        for model_list in self.query("#onb-model-table"):
            # Chat with Hotfix sits in the footer, so the table keeps the body
            # under the filter and the status line.
            model_list.styles.max_height = max(3, min(12, budget - 6))
        for provider_list in self.query("#onb-provider-list"):
            # Continue and Custom Connection sit in the footer, so the list can
            # keep most of the body. One prompt row stays above it.
            provider_list.styles.max_height = max(3, min(12, budget - 2))
        if self._step == "tour_more":
            self._match_tour_tile_heights()
        if self._step == "language":
            self._center_language_names()
        for found_list in self.query("#onb-found-list"):
            found_list.styles.max_height = max(2, min(8, budget - 9))

    def _build_step(self):
        """Rebuild body, step dots, hints, and footer for ``self._step``."""
        self._stop_greeting_timer()
        # Any rebuild replaces the Connect widgets, so a check still in flight is stale
        # (``_after_verify`` drops it) and the offline retry offer starts over.
        self._connect_attempt += 1
        # Back, or any other step change, stops a browser sign-in that is still waiting.
        self._cancel_signin()
        self._connecting = False
        self._allow_offline = False
        pal = get_palette(self._selected_palette)
        step_num = self._step_number()
        dots = Text()
        if not self._language_only:
            total = len(self._step_order())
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
        # Child removal happens in the serialized rebuild, which awaits it.
        # Calling remove_children here would race the next mount.
        footer.set_class(int(self.app.size.width or 0) < 90, "-stack")
        # The splash is the artwork alone; the title row and footer belong to the real steps.
        # Its backdrop is solid (``-splash``) so the workspace's own wordmark does not show through.
        self.query_one("#onb-top").display = self._step != "welcome"
        footer.display = self._step != "welcome"
        self.set_class(self._step == "welcome", "-splash")
        self.set_class(self._step == "language", "-language")
        skip_label = t("Cancel") if self._single_purpose else t("Skip for now. Hotfix cannot answer until a model is connected.")

        if self._step == "welcome":
            self._render_welcome_step(body, hints)
            return

        if self._step == "language":
            title.update("Hotfix Coder")
            self._render_language_step(body, hints)
            lang_row = Horizontal(classes="onb-primary-row")
            body.mount(lang_row)
            lang_row.mount(Button(t("Continue"), id="onb-lang-continue", classes="onb-primary-btn"))
            if not self._language_only:
                footer.mount(Button(t("Skip for now. Hotfix cannot answer until a model is connected."), name="onb-skip", classes="onb-foot-btn"))
            return

        if self._step == "dictation":
            title.update(t("Talk Instead of Typing"))
            self._render_dictation_step(body, hints)
            footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            return

        if self._step == "theme":
            title.update(t("Choose Your Theme"))
            self._render_theme_step(body, hints)
            footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            return

        if self._step in ("tour_what", "tour_more", "tour_yolo"):
            self._render_tour_step(body, hints, title, footer)
            return

        if self._step.startswith("key_help_"):
            self._render_key_help_step(body, hints, title, footer)
            return

        if self._step == "found":
            title.update(t("Found on This Machine"))
            self._render_found_step(body, hints)
            if self._started_at_language or "tour_yolo" in self._step_order():
                footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            footer.mount(Button(skip_label, name="onb-skip", classes="onb-foot-btn"))
            return

        if self._step == "route":
            title.update(t("Add Model Connection") if self._single_purpose else t("Welcome to Hotfix Coder"))
            self._render_route_step(body, hints)
            if self._started_at_language or self._found_routes:
                footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            footer.mount(Button(skip_label, name="onb-skip", classes="onb-foot-btn"))
            return

        if self._step == "provider":
            title.update(t("Choose a Cloud Provider"))
            self._render_provider_step(body, hints)
            # Keep Continue and Custom Connection on screen at 80x24.
            footer.mount(Button(t("Continue"), id="onb-provider-continue", classes="onb-primary-btn"))
            footer.mount(Button(t("Custom Connection"), id="onb-custom-connection", classes="neo-pipe-btn"))
            footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            footer.mount(Button(skip_label, name="onb-skip", classes="onb-foot-btn"))
            return
        elif self._step == "config" and self._route == "api":
            title.update(t("Connect %(provider)s", provider=self._provider_name()))
            self._render_config_step(body, hints)
            # Keep Connect on screen at 80x24 while the helper rows stay in the body.
            footer.mount(Button(t("Connect"), id="onb-connect", classes="onb-primary-btn"))
        elif self._step == "config":
            title.update(t("Connect Local Server"))
            self._render_local_step(body, hints)
            footer.mount(Button(t("Check & Continue"), id="onb-save-local", classes="onb-primary-btn"))
            footer.mount(Button(t("Custom Connection"), id="onb-local-custom", classes="neo-pipe-btn"))
            footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            footer.mount(Button(skip_label, name="onb-skip", classes="onb-foot-btn"))
            return
        elif self._step == "models":
            title.update(t("Choose a Model"))
            self._render_models_step(body, hints)
            # Keep Chat with Hotfix on screen at 80x24 while the table scrolls.
            certified = self._highlighted_model_certified()
            footer.mount(Button(models_action_label(certified), id="onb-use-model", classes="onb-primary-btn"))
            footer.mount(Button(t("Test Again"), id="onb-test-again", classes="neo-pipe-btn"))
            footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            footer.mount(Button(skip_label, name="onb-skip", classes="onb-foot-btn"))
            return
        elif self._step == "switch":
            title.update(t("Model Added"))
            self._render_switch_step(body, hints)
            footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            return
        footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
        footer.mount(Button(skip_label, name="onb-skip", classes="onb-foot-btn"))

    def _render_welcome_step(self, body, hints):
        """Render the splash: the animated ember wordmark, a tagline, and one Get Started button."""
        body.mount(Static("", id="onb-wordmark"))
        body.mount(Static("Move FAST and FIX things.", id="onb-tagline"))
        body.mount(Static(t("Hotfix is an AI teammate that works inside a folder on your computer. Tell it what you want in plain words, and it reads, changes, and runs things for you."), id="onb-splash-note"))
        started = Horizontal(classes="onb-primary-row")
        body.mount(started)
        started.mount(Button(t("Get Started"), id="onb-get-started", classes="onb-primary-btn"))
        hints.update(t("Enter get started"))
        self._ember_phase = 0.0
        self.call_after_refresh(self._paint_splash)
        if self._motion != "off":
            self._ember_timer = self.set_interval(0.12, self._tick_ember)
        self._focus_later("#onb-get-started")

    def _tick_ember(self):
        """Advance the splash ember so heat travels across the wordmark (same pace as the forge)."""
        if self._step != "welcome" or not self.is_attached:
            self._stop_greeting_timer()
            return
        if not getattr(self.app, "ambient_awake_now", True):
            return
        self._ember_phase = (self._ember_phase + 0.09) % 1.0
        self._paint_splash()

    def _paint_splash(self):
        """Draw the richest wordmark variant that fits inside the box at the current size.

        The row budget is the box's 90% height cap minus everything on the splash that is
        not the wordmark (six rows of box chrome from ``_fit_body`` plus nine on the
        splash: wordmark margins, tagline, note, button), so a short terminal gets the
        compact mark instead of a box that overflows.
        """
        marks = list(self.query("#onb-wordmark"))
        if not marks:
            return
        body = self.query_one("#onb-body")
        width = int(body.content_size.width or 80)
        rows = int(self.size.height * 0.9) - 15
        lines = choose_wordmark(width, max(rows, 1))
        marks[0].update(render_wordmark(lines, stops=BRAND_GRADIENT, phase=self._ember_phase))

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
        self.call_after_refresh(self._center_language_names)

        hints.update(t("Up/Down choose") + "  " + GLYPHS["dot"] + "  " + t("Enter continue"))
        if self._motion != "off":
            self._greeting_timer = self.set_interval(2.0, self._advance_greeting)
        self._focus_later("#onb-language-list")

    def _center_language_names(self):
        """Center each native language name in its row on the first-run language step.

        Settings keeps its language list left-aligned. This rewrite runs after
        layout so the pad uses the list's real width.
        """
        lists = list(self.query("#onb-language-list"))
        if not lists:
            return
        lang_list = lists[0]
        width = int(lang_list.content_size.width or lang_list.size.width or 0)
        if width < 8:
            return
        highlighted = lang_list.highlighted
        lang_list.clear_options()
        for entry in LANGUAGES:
            lang_list.add_option(Option(centered_label(entry["native"], width), id=entry["id"]))
        if highlighted is not None:
            lang_list.highlighted = highlighted

    def _render_found_step(self, body, hints):
        """Render connections already usable on this machine, with one Connect button.

        The list and status ids are distinct from ``#onb-status`` and ``#onb-links``.
        ``remove_children`` is asynchronous, so reusing those ids can collide when
        the person moves to another step before the old widgets are gone.
        """
        body.mount(Static(t("Already set up on this machine. Pick one to start:"), classes="rail-row"))
        found_list = OptionList(id="onb-found-list", classes="modal-options")
        body.mount(found_list)
        for idx, row in enumerate(self._found_routes or []):
            found_list.add_option(Option(found_route_label(row), id=str(idx)))
        found_list.highlighted = 0
        body.mount(Button(t("Connect"), id="onb-found-connect", classes="onb-primary-btn"))
        body.mount(Static("", id="onb-found-status"))
        links = Horizontal(id="onb-found-links")
        body.mount(links)
        links.mount(Button(t("Set up a different connection"), id="onb-found-other", classes="onb-link-btn"))
        hints.update(
            t("Up/Down choose")
            + "  "
            + GLYPHS["dot"]
            + "  "
            + t("Enter connect")
        )
        self._focus_later("#onb-found-list")

    def _render_route_step(self, body, hints):
        """Render Tier 1: Cloud API vs Local Server cards."""
        body.mount(Static(t("Choose how you want to run models:"), classes="rail-row"))
        cards = Horizontal(id="onb-cards")
        body.mount(cards)
        cards.set_class(route_cards_stacked(self.app.size.width, self.app.size.height), "-stacked")

        api_cls = "onb-card selected" if self._route == "api" else "onb-card"
        api_card = Vertical(id="onb-api-card", classes=api_cls)
        cards.mount(api_card)
        api_card.mount(Static(t("CLOUD API"), classes="onb-card-kicker"))
        api_card.mount(Static(t("OpenRouter or Frontier APIs"), classes="onb-card-name"))
        api_card.mount(Static(t("Paste a key from a provider and pay only for what you use. Best for most people."), classes="onb-card-copy"))
        api_card.mount(Button(t("Connect Cloud API"), id="onb-choose-api", classes="onb-primary-btn"))

        loc_cls = "onb-card selected" if self._route == "local" else "onb-card"
        loc_card = Vertical(id="onb-local-card", classes=loc_cls)
        cards.mount(loc_card)
        loc_card.mount(Static(t("LOCAL SERVER"), classes="onb-card-kicker"))
        loc_card.mount(Static("MLX / Ollama / vLLM", classes="onb-card-name"))
        loc_card.mount(Static(t("Use a model that is already running on this computer."), classes="onb-card-copy"))
        loc_card.mount(Button(t("Connect Local Server"), id="onb-choose-local", classes="onb-primary-btn"))

        hints.update(t("Left/Right switch card") + "  " + GLYPHS["dot"] + "  " + t("Enter continue"))
        target = "#onb-choose-api" if self._route == "api" else "#onb-choose-local"
        self._focus_later(target)
        # Textual has no stretch align, so equal size is applied after layout, twice:
        # the second pass measures the copy again at the equalized width.
        self.call_after_refresh(self._match_route_card_heights)
        self.call_after_refresh(lambda: self.call_after_refresh(self._match_route_card_heights))

    def _match_route_card_heights(self):
        """Give both route cards the same width and the same content height.

        Copy length changes with language and window width. The cards differ only in
        their copy text, so giving both copy blocks the taller one's rows makes the
        cards equal and puts the two buttons on one row, without stretching either
        card past what it holds. Widths are matched because an odd leftover cell can
        leave one card wider.
        """
        boxes = list(self.query("#onb-cards"))
        if boxes and boxes[0].has_class("-stacked"):
            return
        cards = list(self.query("#onb-api-card, #onb-local-card"))
        copies = list(self.query("#onb-cards .onb-card-copy"))
        if len(cards) != 2 or len(copies) != 2:
            return
        narrowest = min(card.outer_size.width for card in cards)
        if narrowest < 1 or min(copy.content_size.width for copy in copies) < 1:
            return
        rows = max(
            copy.get_content_height(copy.container_size, self.app.size, copy.content_size.width)
            for copy in copies
        )
        for copy in copies:
            copy.styles.height = rows
        for card in cards:
            card.styles.width = narrowest

    def _sync_route_cards(self):
        """Stack the two route cards when the window is too small to show them side by side."""
        boxes = list(self.query("#onb-cards"))
        if not boxes:
            return
        stacked = route_cards_stacked(self.app.size.width, self.app.size.height)
        boxes[0].set_class(stacked, "-stacked")
        if not stacked:
            self._match_route_card_heights()

    def _match_tour_tile_heights(self):
        """Give the three Make Hotfix Yours tiles the same height.

        Copy length changes with language. The tiles share width on a wide
        window and stack on a narrow one; matching the tallest tile keeps the
        row even either way.
        """
        tiles = list(self.query(".onb-tour-tile"))
        if len(tiles) != 3:
            return
        if min(tile.content_size.width for tile in tiles) < 1:
            return
        rows = max(
            tile.get_content_height(tile.container_size, self.app.size, tile.content_size.width)
            for tile in tiles
        )
        # Padding sits inside the tile, so a bare content height clips the last line.
        # A measurement under three rows is too early; leave height auto until then.
        if rows < 3:
            return
        height = rows + 2
        for tile in tiles:
            tile.styles.height = height

    def _render_provider_step(self, body, hints):
        """Render the cloud provider list as one line per row, with key status in one column.

        Each named provider shows ``key saved`` (ok color) or ``no key`` (error color).
        Custom has no single key, so its row is the name alone. Names are padded to the
        longest label so the status words start at the same cell on every row.
        """
        body.mount(Static(t("Which provider do you have a key for?"), classes="rail-row"))
        plist = OptionList(id="onb-provider-list", classes="modal-options")
        body.mount(plist)
        pal = get_palette(self._selected_palette)
        hi = 0
        name_width = 0
        named = named_cloud_providers()
        for prov in named:
            name_width = max(name_width, cell_len(prov["label"]))
        for idx, prov in enumerate(named):
            if prov["id"] == self._provider["id"]:
                hi = idx
            label = prov["label"]
            pad = name_width - cell_len(label)
            prompt = Text(label + (" " * pad), style="bold")
            prompt.append("  ")
            if self._saved_key(prov["id"]):
                prompt.append(t("key saved"), style=pal["ok"])
            else:
                prompt.append(t("no key"), style=pal["error"])
            plist.add_option(Option(prompt, id=prov["id"]))
        plist.highlighted = hi
        hints.update(t("Up/Down choose") + "  " + GLYPHS["dot"] + "  " + t("Enter continue"))
        self._focus_later("#onb-provider-list")

    def _render_config_step(self, body, hints):
        """Render the cloud Connect step: (custom URL), key field, Connect, status, and key link.

        Top to bottom, so the eye lands on the one thing to do: the key field, the Connect
        button right under it, the status (checking, error, or how to fix it), then the
        "Get a key" link. The model is chosen after the key checks out, from the live list.
        """
        pid = self._provider["id"]
        has_saved = self._saved_key(pid) if pid != "custom_api" else ""
        if pid == "openrouter":
            body.mount(Static(t("Paste your OpenRouter API key, then click Connect."), classes="rail-row"))
        else:
            body.mount(Static(t("Paste your %(provider)s API key, then click Connect.", provider=self._provider_name()), classes="rail-row"))
        if pid == "custom_api":
            body.mount(
                NeoInput(
                    value=self._custom_url,
                    placeholder=t("Base URL (e.g. https://api.z.ai/api/paas/v4)"),
                    id="onb-api-url",
                    classes="onb-input",
                )
            )
            body.mount(
                NeoInput(
                    placeholder=t("Name for this provider (optional)"),
                    id="onb-api-name",
                    classes="onb-input",
                )
            )
        if has_saved:
            key_placeholder = t("Key already saved. Leave blank to keep it, or paste a new one.")
        elif pid == "openrouter":
            key_placeholder = t("Paste your key here (it starts with sk-or-v1-)")
        else:
            key_placeholder = t("Paste your key here")
        body.mount(NeoInput(placeholder=key_placeholder, password=True, id="onb-api-key", classes="onb-input"))
        status = Static("", id="onb-status")
        body.mount(status)
        status.display = False
        keys_url = self._keys_url(pid)
        if keys_url:
            if pid == "openrouter":
                link_label = t("Get a key at openrouter.ai/keys")
            else:
                link_label = t("Get a key at %(site)s", site=_url_site(keys_url))
            body.mount(Button(link_choice_label(link_label), id="onb-get-key", classes="onb-link-btn"))
        # Browser sign-in is a second way to connect OpenRouter, and only on this step.
        if pid == "openrouter" and self._engine is not None:
            body.mount(Button(link_choice_label(t("Or sign in with your browser")), id="onb-browser-signin", classes="onb-link-btn"))
        body.mount(Button(link_choice_label(t("How do I get a key?")), id="onb-key-help", classes="onb-link-btn"))
        hints.update(t("Enter connect"))
        first = "#onb-api-url" if pid == "custom_api" else "#onb-api-key"
        self._focus_later(first)

    def _render_local_step(self, body, hints):
        """Render the local server form: detected servers, address, optional key, and Check.

        The list reads the real ``list_local_provider_options`` keys (``name``, ``ready``,
        ``reachable``, ``detail``, ``detected_models``, ``default_model``). "Connect anyway"
        appears only after a check finds the server unreachable.
        """
        self._local_options = self._load_local_options()
        body.mount(Static(t("Pick a server Hotfix found, or enter its address."), classes="rail-row"))
        loc_list = OptionList(id="onb-local-list", classes="modal-options")
        body.mount(loc_list)
        for idx, opt in enumerate(self._local_options):
            loc_list.add_option(Option("%s  (%s)" % (opt["name"], _local_status_label(opt)), id=str(idx)))
        first_url = self._local_options[0]["base_url"] if self._local_options else ""
        body.mount(
            NeoInput(
                value=self._custom_url or first_url,
                placeholder=t("Base URL (e.g. http://localhost:8080/v1)"),
                id="onb-local-url",
                classes="onb-input",
            )
        )
        body.mount(
            NeoInput(
                placeholder=t("Name for this provider (optional)"),
                id="onb-local-name",
                classes="onb-input",
            )
        )
        body.mount(NeoInput(placeholder=t("Optional local API key"), password=True, id="onb-local-key", classes="onb-input"))
        body.mount(Static("", id="onb-status"))
        body.mount(Button(t("Connect anyway"), id="onb-local-anyway", classes="onb-link-btn hidden"))
        hints.update(t("Up/Down pick server") + "  " + GLYPHS["dot"] + "  " + t("Enter connect"))
        self._focus_later("#onb-local-list")

    def _render_models_step(self, body, hints):
        """Render Choose a Model: filter, one-row table, Chat with Hotfix, and Test Again.

        Enter or a click on a row certifies that model in place. Chat with Hotfix
        closes setup only when the highlighted row is already certified.
        """
        pal = get_palette(self._selected_palette)
        if self._connected_note:
            note = Text(GLYPHS["bullet_done"] + " ", style=pal["ok"])
            note.append(self._connected_note, style="bold " + pal["ok"])
            body.mount(Static(note, id="onb-connected"))
        # Always mount the status line so Checking, errors, and Pick a model
        # have a place to land before the first certification finishes.
        if self._models_note:
            note = Text(GLYPHS["bullet_done"] + " ", style=pal["ok"])
            note.append(self._models_note, style=pal["ok"])
        else:
            note = Text("")
        body.mount(Static(note, id="onb-models-note"))
        body.mount(NeoInput(placeholder=t("Filter, or type any model id"), id="onb-model-filter", classes="onb-input"))
        table = DataTable(id="onb-model-table", classes="modal-options")
        body.mount(table)
        table.cursor_type = "row"
        table.add_column(t("mark"), key="mark")
        table.add_column(t("Model"), key="model")
        table.add_column(t("ID"), key="id")
        if models_table_shows_prices(self.app.size.width):
            table.add_column(t("$ in"), key="price_in")
            table.add_column(t("$ out"), key="price_out")
        hints.update(t("Type to filter") + "  " + GLYPHS["dot"] + "  " + t("Up/Down choose") + "  " + GLYPHS["dot"] + "  " + t("Enter use model"))
        self.call_after_refresh(self._fill_model_list, "")
        self._focus_later("#onb-model-filter")

    def _render_switch_step(self, body, hints):
        """Render the "Switch to <new> now / Keep <current>" question after an add."""
        pal = get_palette(self._selected_palette)
        new_name = self._friendly_model(self._added.get("model", ""))
        note = Text(GLYPHS["bullet_done"] + " ", style=pal["ok"])
        note.append(t("%(model)s is saved and ready.", model=new_name), style="bold " + pal["ok"])
        body.mount(Static(note, id="onb-connected"))
        body.mount(Button(t("Switch to %(model)s now", model=new_name), id="onb-switch-now", classes="onb-primary-btn"))
        body.mount(Button(t("Keep %(model)s", model=self._current_model_name()), id="onb-keep", classes="onb-primary-btn"))
        # Config already owns ``#onb-status``. ``remove_children`` is async, so a skip
        # from config straight to switch would collide if this reused that id.
        body.mount(Static("", id="onb-switch-status"))
        hints.update(t("Enter choose"))
        self._focus_later("#onb-switch-now")

    def _render_theme_step(self, body, hints):
        """Render Choose Your Theme: the list, a live preview, and Continue.

        This step sits right after language on first run. Highlighting a row
        previews that palette. Enter or a click keeps the highlight and moves
        focus to Continue. Continue saves the palette and walks on to the tour.
        """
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
        body.mount(Button(t("Continue"), id="onb-theme-continue", classes="onb-primary-btn"))

        hints.update(t("Up/Down preview theme") + "  " + GLYPHS["dot"] + "  " + t("Enter continue"))
        self._focus_later("#onb-theme-list")

    def _set_status(self, message, kind="muted", detail=""):
        """Show ``message`` in ``#onb-status``, wrapped over as many lines as it needs.

        ``kind`` is ``muted``, ``ok``, ``warn``, or ``err``. ``detail`` (optional) is the
        raw reason from the server, shown dimmer on its own line under the plain message.
        """
        pal = get_palette(self._selected_palette)
        colors = {"err": pal["error"], "warn": pal["warn"], "ok": pal["ok"]}
        text = Text(str(message), style=colors.get(kind, pal["muted"]))
        if detail:
            text.append("\n" + str(detail), style=pal["faint"])
        status_widgets = list(self.query("#onb-status"))
        status_widgets.extend(self.query("#onb-switch-status"))
        status_widgets.extend(self.query("#onb-found-status"))
        for st in status_widgets:
            st.update(text)
            st.display = bool(str(message or "").strip() or detail)
            if kind in ("err", "warn"):
                # On a short window the message can sit below the fold; bring it into view.
                self.call_after_refresh(st.scroll_visible, animate=False)

    # Catalog, keys, and names
    def _cwd(self):
        """The live session's workspace, or ``None`` without an engine."""
        if self._engine is None or getattr(self._engine, "session", None) is None:
            return None
        return getattr(self._engine.session, "cwd", None)

    def _config(self):
        """The live session's config (the serving policy every save is checked against)."""
        if self._engine is None or getattr(self._engine, "session", None) is None:
            return None
        return getattr(self._engine.session, "config", None)

    def _provider_entry(self, provider_id):
        """Return the merged catalog entry for ``provider_id`` (``{}`` when unknown)."""
        try:
            from hotfix_harness.llm_factory import load_models_catalog

            return load_models_catalog(cwd=self._cwd()).get(provider_id) or {}
        except Exception:
            return {}

    def _secret_slot(self, provider_id):
        """Return the secret name (``ANTHROPIC_API_KEY``...) the catalog uses for ``provider_id``."""
        try:
            from hotfix_harness.onboarding import provider_secret_slot

            return provider_secret_slot(provider_id, self._provider_entry(provider_id))
        except Exception:
            return "OPENROUTER_API_KEY" if provider_id == "openrouter" else ""

    def _saved_key(self, provider_id):
        """Return the key already saved for ``provider_id`` (secrets.json, env, or workspace .env).

        The Keychain is skipped on purpose: asking it can raise a macOS permission dialog,
        and this check only decides whether a blank key field is allowed. Aliases apply,
        so a saved ``GOOGLE_API_KEY`` counts for Gemini.
        """
        slot = self._secret_slot(provider_id)
        if not slot:
            return ""
        try:
            from hotfix_harness.sovereignty.secrets import get_secret

            return get_secret(slot, check_keychain=False).strip()
        except Exception:
            return os.environ.get(slot, "").strip()

    def _keys_url(self, provider_id):
        """Where a person creates a key for ``provider_id`` (``""`` for custom endpoints)."""
        if provider_id == "openrouter":
            return OPENROUTER_KEYS_URL
        try:
            from hotfix_harness.onboarding import CLOUD_PROVIDER_HELP

            return CLOUD_PROVIDER_HELP.get(provider_id, ("", ""))[1]
        except Exception:
            return ""

    def _catalog_rows(self, provider_id):
        """Catalog model rows for ``provider_id`` from the engine's (policy-filtered) list."""
        rows = []
        for item in self._catalog:
            if str(item.get("provider") or "openrouter") == provider_id and item.get("id"):
                rows.append(item)
        return rows

    def _friendly_model(self, model_id):
        """A short display name for ``model_id`` (catalog name when known)."""
        if model_id == _recommended_model_id():
            return "DeepSeek V4.1"
        for item in self._catalog:
            if str(item.get("id") or "") == model_id and item.get("name") and item["name"] != model_id:
                return str(item["name"])
        return short_model_name(model_id)

    def _current_model_name(self):
        """Display name of the model the session uses right now (for "Keep <current>")."""
        if self._engine is not None and hasattr(self._engine, "current_model"):
            try:
                current = self._engine.current_model() or {}
                if current.get("name") or current.get("model"):
                    return str(current.get("name") or short_model_name(current["model"]))
            except Exception:
                pass
        session = getattr(self._engine, "session", None)
        config = getattr(session, "config", None) or {}
        model_id = str(config.get("default_model") or getattr(session, "model", "") or "")
        return short_model_name(model_id) if model_id else t("current model")

    def _current_route(self):
        """``(provider, model)`` the session uses right now, or ``("", "")`` when unknown."""
        if self._engine is not None and hasattr(self._engine, "current_model"):
            try:
                current = self._engine.current_model() or {}
                return str(current.get("provider") or ""), str(current.get("model") or "")
            except Exception:
                pass
        session = getattr(self._engine, "session", None)
        return str(getattr(session, "provider", "") or ""), str(getattr(session, "model", "") or "")

    def _load_found_routes(self):
        """Return connections this machine can already use, or ``[]`` when discovery must not run.

        Fixture engines and ``--shots`` do not use the runtime LLM builder, so they
        never probe the host. The add-model flow also skips discovery.
        """
        if self._single_purpose or self._engine is None:
            return []
        try:
            from hotfix_harness.onboarding import discover_ready_routes, uses_runtime_llm_builder

            if not uses_runtime_llm_builder(self._engine):
                return []
            home_dir = None
            session = getattr(self._engine, "session", None)
            if session is not None:
                home_dir = getattr(session, "home_dir", None)
            return list(
                discover_ready_routes(
                    config=self._config(),
                    home_dir=home_dir,
                    cwd=self._cwd(),
                    timeout=0.25,
                )
                or []
            )
        except Exception:
            return []

    def _first_connect_step(self):
        """Return ``found`` when something is already usable, otherwise ``route``.

        The lookup is lazy on purpose. On a brand-new install it happens when the
        person leaves the language step, not while the splash is painting.
        """
        if self._single_purpose:
            return "route"
        if self._found_routes is None:
            self._found_routes = self._load_found_routes()
        if self._found_routes:
            return "found"
        return "route"

    def _connect_found(self):
        """Connect the highlighted found route through the same check and certification as any other."""
        if self._connecting or not self._found_routes:
            return
        index = 0
        for found_list in self.query("#onb-found-list"):
            if found_list.highlighted is not None:
                index = found_list.highlighted
        if index >= len(self._found_routes):
            return
        pending = pending_from_found_route(self._found_routes[index])
        self._via_found = True
        self._route = "local" if pending["local"] else "api"
        if not pending["local"]:
            # Status lines read the provider label, so a provider outside the packaged
            # list (a saved custom endpoint) gets a stand-in entry with its own name.
            chosen = {"id": pending["provider"], "label": pending["label"], "fast": False}
            for prov in API_PROVIDERS:
                if prov["id"] == pending["provider"]:
                    chosen = prov
            self._provider = chosen
        self._pending = pending
        key = self._saved_key(pending["provider"]) if pending["slot"] else ""
        timeout = 3.0 if pending["local"] else 8.0
        self._run_check(pending["provider"], pending["base_url"], key, timeout)

    def _start_browser_signin(self):
        """Open OpenRouter in the browser and wait for the returned key.

        The key is held in memory only. It is checked the same way a pasted key is,
        and it is saved only after a model answers.
        """
        if self._connecting or self._engine is None:
            return
        self._signin_cancel = threading.Event()
        self._set_connecting(True)
        self._set_status(t("Your browser is opening OpenRouter. Approve Hotfix there, then return here."))
        attempt = self._connect_attempt
        worker = threading.Thread(
            target=self._signin_in_thread,
            args=(self._signin_cancel, attempt),
            daemon=True,
        )
        worker.start()

    def _signin_in_thread(self, cancel, attempt):
        """Ask the harness for an OpenRouter key, then hand the result back to the interface thread."""
        try:
            from hotfix_harness.onboarding import request_openrouter_oauth_key

            result = request_openrouter_oauth_key(
                timeout=180.0,
                cancel_event=cancel,
            )
        except Exception as exc:
            result = {"ok": False, "key": "", "message": str(exc)}
        try:
            self.app.call_from_thread(self._after_signin, result, attempt)
        except Exception:
            # The app closed while sign-in was still waiting. The answer has nowhere to go.
            pass

    def _after_signin(self, result, attempt):
        """Treat a returned browser key exactly like a pasted key, or show why sign-in failed."""
        if not self.is_mounted or attempt != self._connect_attempt:
            return
        self._signin_cancel = None
        self._set_connecting(False)
        if not result.get("ok") or not result.get("key"):
            message = str(result.get("message") or "") or t("The key could not be checked. Click Connect to try again.")
            self._set_status(message, "err")
            return
        # From here the key is treated exactly like a pasted key. It is never shown or logged.
        key = str(result.get("key") or "")
        self._pending = {
            "provider": "openrouter",
            "base_url": "",
            "raw_key": key,
            "slot": self._secret_slot("openrouter"),
            "label": self._provider_name(),
            "custom": False,
            "local": False,
            "default_model": "",
        }
        self._run_check("openrouter", "", key, timeout=8.0)

    def _load_local_options(self):
        """Probe policy-allowed local servers via ``hotfix_harness.onboarding.list_local_provider_options``.

        Each option keeps the harness keys. When the harness cannot be asked, the packaged
        presets are listed unprobed so the form still works.
        """
        try:
            from hotfix_harness.onboarding import list_local_provider_options

            options = list(list_local_provider_options(config=self._config(), probe=True, timeout=0.25, cwd=self._cwd()) or [])
        except Exception:
            options = []
            for preset in LOCAL_PROVIDERS:
                if preset["id"] == "local-custom":
                    continue
                options.append({"provider": preset["id"], "name": preset["label"], "base_url": "http://localhost:%d/v1" % preset["port"]})
        clean = []
        for opt in options:
            row = dict(opt)
            row.setdefault("name", row.get("provider") or "")
            row.setdefault("base_url", "")
            row.setdefault("detected_models", [])
            row.setdefault("default_model", "")
            row.setdefault("ready", False)
            row.setdefault("reachable", False)
            row.setdefault("detail", "")
            clean.append(row)
        return clean

    # Cloud: provider, key, and check
    def _choose_provider(self, provider_id):
        """Make ``provider_id`` the cloud provider and open its key step."""
        for prov in API_PROVIDERS:
            if prov["id"] == provider_id:
                self._provider = prov
        self._step = "config"
        self._render_step()

    def _set_connecting(self, busy):
        """Lock the inputs and main button while a check runs, and say so."""
        self._connecting = bool(busy)
        for inp in self.query("#onb-api-key, #onb-api-url, #onb-local-url, #onb-local-key"):
            inp.disabled = self._connecting
        for btn in self.query("#onb-connect"):
            btn.disabled = self._connecting
            btn.label = t("Checking...") if self._connecting else t("Connect")
        for btn in self.query("#onb-save-local"):
            btn.disabled = self._connecting
            btn.label = t("Checking...") if self._connecting else t("Check & Continue")
        for btn in self.query("#onb-found-connect"):
            btn.disabled = self._connecting
            btn.label = t("Checking...") if self._connecting else t("Connect")
        for btn in self.query("#onb-browser-signin"):
            btn.disabled = self._connecting
        if not self._connecting:
            return
        if self._route == "local":
            self._set_status(t("Checking the server..."))
        elif self._provider["id"] == "openrouter":
            self._set_status(t("Checking your key with OpenRouter..."))
        else:
            self._set_status(t("Checking your key with %(provider)s...", provider=self._provider_name()))

    def _start_connect(self):
        """Check the cloud key; the Connect button and Enter both land here.

        Obvious OpenRouter copy mistakes are answered instantly by ``openrouter_key_problem``.
        A blank field reuses the saved key. The check itself runs on a worker thread, so the
        box keeps painting "Checking..." instead of freezing; ``_after_verify`` picks it up.
        """
        if self._connecting:
            return
        pid = self._provider["id"]
        raw_key = ""
        for inp in self.query("#onb-api-key"):
            # Pasting can drag along a trailing newline or wrapped spaces; no key contains whitespace.
            raw_key = "".join(inp.value.split())
        saved_key = self._saved_key(pid) if pid != "custom_api" else ""

        base_url = ""
        typed_name = ""
        if pid == "custom_api":
            for inp in self.query("#onb-api-url"):
                base_url = inp.value.strip().rstrip("/")
            for inp in self.query("#onb-api-name"):
                typed_name = inp.value.strip()
            self._custom_url = base_url
            if not base_url.startswith(("http://", "https://")):
                self._set_status(t("Enter the endpoint's base URL first (it starts with https://)."), "err")
                return
            target_id = custom_provider_id(base_url)
        else:
            target_id = pid

        if pid == "openrouter":
            problem = openrouter_key_problem(raw_key, has_saved_key=bool(saved_key))
        elif not raw_key and not saved_key and pid != "custom_api":
            problem = t("Paste your %(provider)s API key first.", provider=self._provider_name())
        else:
            problem = ""
        if problem:
            self._set_status(problem, "err")
            for inp in self.query("#onb-api-key"):
                inp.focus()
            return

        self._pending = {
            "provider": target_id,
            "base_url": base_url,
            "raw_key": raw_key,
            "slot": custom_secret_slot(target_id) if pid == "custom_api" else self._secret_slot(pid),
            "label": (typed_name or provider_label_from_url(base_url)) if pid == "custom_api" else self._provider_name(),
            "custom": pid == "custom_api",
            "local": False,
            "default_model": "",
        }
        if self._engine is None:
            self._connection_ready([], "")
            return
        self._run_check(target_id, base_url, raw_key or saved_key, timeout=8.0)

    def _run_check(self, provider_id, base_url, api_key, timeout):
        """Start ``verify_provider_connection`` on a worker thread for the current step."""
        self._set_connecting(True)
        attempt = self._connect_attempt
        self.run_worker(
            lambda: self._verify_in_thread(provider_id, base_url, api_key, timeout, attempt),
            thread=True,
            exclusive=True,
            group="onb-connect",
        )

    def _verify_in_thread(self, provider_id, base_url, api_key, timeout, attempt):
        """Worker body: run the check and hand the answer back to the UI thread."""
        try:
            from hotfix_harness.onboarding import verify_provider_connection

            check = verify_provider_connection(provider_id, base_url=base_url, api_key=api_key, timeout=timeout)
        except Exception as exc:
            check = {"ok": False, "message": str(exc), "network_error": True}
        try:
            self.app.call_from_thread(self._after_verify, check, attempt)
        except Exception:
            # The app closed while the provider was answering; nothing is left to update.
            pass

    def _after_verify(self, check, attempt):
        """Turn the check's answer into the model step or a message that says what to do.

        ``attempt`` is the rebuild counter when the check started; if the person pressed
        Back (or anything else rebuilt the step) since then, the answer is dropped.
        """
        if not self.is_attached or attempt != self._connect_attempt:
            return
        self._set_connecting(False)
        if self._route == "local":
            self._after_local_verify(check)
            return
        detail = str(check.get("message") or "")
        is_openrouter = self._provider["id"] == "openrouter"
        if check.get("ok"):
            self._connection_ready(check.get("models") or [], detail)
            return
        if check.get("network_error"):
            # One retry is offered; if the provider is still unreachable, continue and check later.
            if self._allow_offline:
                self._connection_ready([], "")
                return
            self._allow_offline = True
            if is_openrouter:
                message = t(
                    "Could not reach OpenRouter. Check your internet connection, then click Connect "
                    "again. If it still cannot connect, Hotfix saves the key and checks it later."
                )
            else:
                message = t(
                    "Could not reach %(provider)s. Check your internet connection, then click Connect "
                    "again. If it still cannot connect, Hotfix saves the key and checks it later.",
                    provider=self._pending.get("label") or self._provider_name(),
                )
            self._set_status(message, "warn", detail)
        elif check.get("auth_required") and is_openrouter:
            self._set_status(
                t(
                    "OpenRouter did not accept this key. It may be mistyped, cut off, or deleted. "
                    "Create a new key at openrouter.ai/keys and paste the whole thing."
                ),
                "err",
                detail,
            )
        else:
            self._set_status(detail or t("The key could not be checked. Click Connect to try again."), "err")
        for inp in self.query("#onb-api-key"):
            inp.focus()

    # Local: server, check, and connect anyway
    def _open_local_custom(self):
        """Treat the local form as a custom OpenAI-compatible server and focus the URL."""
        self._local_custom = True
        custom_url = self._custom_url if self._custom_url and not self._is_preset_url(self._custom_url) else "http://localhost:8000/v1"
        for field in self.query("#onb-local-url"):
            field.value = custom_url
        self._set_status(t("Enter the server's address, for example http://localhost:8000/v1."))
        self._focus_later("#onb-local-url")

    def _local_selection(self):
        """Return the highlighted local option dict, or ``None`` for Custom."""
        if self._local_custom:
            return None
        for loc_list in self.query("#onb-local-list"):
            idx = loc_list.highlighted if loc_list.highlighted is not None else 0
            if 0 <= idx < len(self._local_options):
                return self._local_options[idx]
        return None

    def _connect_local(self, anyway=False):
        """Check the local server (or, with ``anyway``, skip the check after it was unreachable)."""
        if self._connecting:
            return
        url = self.query_one("#onb-local-url", Input).value.strip().rstrip("/")
        typed_name = ""
        for inp in self.query("#onb-local-name"):
            typed_name = inp.value.strip()
        raw_key = "".join(self.query_one("#onb-local-key", Input).value.split())
        if not url.startswith(("http://", "https://")):
            self._set_status(t("Enter the server's base URL first (for example http://localhost:8080/v1)."), "err")
            return
        self._custom_url = url
        preset = self._local_selection()
        if preset is not None:
            prov_id = preset["provider"]
            label = preset["name"]
            slot = self._secret_slot(prov_id)
            custom = False
            default_model = (preset.get("detected_models") or [preset.get("default_model") or ""])[0]
        else:
            prov_id = custom_provider_id(url, local=True)
            label = typed_name or provider_label_from_url(url)
            slot = custom_secret_slot(prov_id) if raw_key else ""
            custom = True
            default_model = ""
        self._pending = {
            "provider": prov_id,
            "base_url": url,
            "raw_key": raw_key,
            "slot": slot,
            "label": label,
            "custom": custom,
            "local": True,
            "default_model": default_model,
        }
        if self._engine is not None:
            try:
                from hotfix_harness.config import assert_policy_safe_provider

                assert_policy_safe_provider(prov_id, base_url=url, model_id=default_model or "default", config=self._config())
            except ValueError as exc:
                self._set_status(str(exc), "err")
                return
        if anyway or self._engine is None:
            self._connection_ready([], "")
            return
        key = raw_key or (self._saved_key(prov_id) if slot else "")
        self._run_check(prov_id, url, key, timeout=3.0)

    def _after_local_verify(self, check):
        """Local check answer: models on success, "Connect anyway" only when unreachable."""
        detail = str(check.get("message") or "")
        if check.get("ok"):
            self._connection_ready(check.get("models") or [], detail)
            return
        if check.get("auth_required"):
            self._set_status(detail + " " + t("Paste the server's API key above, then check again."), "err")
            return
        if check.get("network_error"):
            for btn in self.query("#onb-local-anyway"):
                btn.remove_class("hidden")
            self._set_status(detail or t("No server answered at that address."), "warn", t("Start the server, then check again, or connect anyway."))
            return
        # Reachable but not ready (for example no model mounted): connecting anyway would fail.
        self._set_status(detail, "warn")

    # Models, save, and switch
    def _connection_ready(self, models, note):
        """The check passed (or was waived): open the model step.

        The person chooses the model even when the key can use only a few. The one
        exception is a found connection (``auto_pick``), which already names its model.
        """
        from hotfix_harness.onboarding import filter_chat_models

        chat = filter_chat_models(models)
        self._live_models = [row["id"] for row in chat]
        self._listed_rows = list(chat)
        self._models_note = str(note or "")
        self._skipped_models = False
        # A found route already names its model. Certify it directly when the live list
        # has it (or the provider listed nothing), so one click reaches the first chat.
        wanted = str(self._pending.get("default_model") or "")
        if self._pending.get("auto_pick") and wanted:
            if not self._live_models or wanted in self._live_models:
                self._skipped_models = True
                self._save_connection(wanted)
                return
        # Nothing is written until the chosen model answers.
        self._step = "models"
        self._render_step()

    def _model_candidates(self):
        """Return ``[{"id", "label"}]`` for the model step and the id to highlight first.

        With a live list: the catalog's models the key can use come first (they carry names
        and prices), then the rest of the live list in the provider's order. Without one
        (offline, no engine, or a provider that does not list), the catalog's models.
        """
        pid = self._pending.get("provider") or self._provider["id"]
        catalog_rows = self._catalog_rows(pid)
        live = list(self._live_models)
        live_set = set(live)
        rows = []
        seen = set()
        for item in catalog_rows:
            mid = str(item["id"])
            if live and mid not in live_set:
                continue
            name = str(item.get("name") or "") or short_model_name(mid)
            cost = item.get("cost") or {}
            price_in = ""
            price_out = ""
            if cost.get("input") is not None:
                price_in = "$%.2f" % float(cost.get("input"))
            if cost.get("output") is not None:
                price_out = "$%.2f" % float(cost.get("output"))
            rows.append({
                "id": mid,
                "name": name,
                "label": name,
                "price_in": price_in,
                "price_out": price_out,
                "certified": bool(item.get("certified")),
            })
            seen.add(mid)
        for mid in live:
            if mid not in seen:
                rows.append({
                    "id": mid,
                    "name": mid,
                    "label": mid,
                    "price_in": "",
                    "price_out": "",
                    "certified": False,
                })
                seen.add(mid)
        # A server's configured default (for example a local preset's model) is offered even
        # when the check listed nothing, so "Connect anyway" still has a one-Enter path.
        default_model = str(self._pending.get("default_model") or "")
        if default_model and default_model not in seen:
            rows.insert(0, {"id": default_model, "label": default_model})
            seen.add(default_model)
        preferred = ""
        if pid == "openrouter" and _recommended_model_id() in seen:
            preferred = _recommended_model_id()
        elif self._pending.get("default_model") in seen:
            preferred = self._pending["default_model"]
        elif rows:
            preferred = rows[0]["id"]
        try:
            from hotfix_harness.onboarding import RECOMMENDED_OPENROUTER_MODELS
            recommended = list(RECOMMENDED_OPENROUTER_MODELS)
        except Exception:
            recommended = []
        rows = sort_setup_models(rows, recommended if pid == "openrouter" else [])
        if rows and not preferred:
            preferred = rows[0]["id"]
        elif rows and rows[0].get("certified"):
            preferred = rows[0]["id"]
        return rows, preferred

    def _fill_model_list(self, query):
        """Repaint the model table for ``query``; unknown typed text becomes a "Use: <id>" row."""
        tables = list(self.query("#onb-model-table"))
        if not tables:
            return
        table = tables[0]
        table.clear()
        rows, preferred = self._model_candidates()
        needle = str(query or "").strip()
        lowered = needle.lower()
        self._typed_model = ""
        self._model_table_ids = []
        show_prices = models_table_shows_prices(self.app.size.width)
        name_width = 28 if show_prices else 22
        id_width = 28 if show_prices else 18
        if needle and needle not in set(row["id"] for row in rows):
            self._typed_model = needle
            typed_label = t("Use: %(model)s", model=needle)
            cells = ["", fit_cell(typed_label, name_width), fit_cell(needle, id_width)]
            if show_prices:
                cells.extend(["", ""])
            table.add_row(*cells, key="__typed__")
            self._model_table_ids.append("__typed__")
        shown = 0
        highlight_key = ""
        pal = get_palette(self._selected_palette)
        for row in rows:
            hay = ("%s %s" % (row.get("name") or "", row.get("id") or "")).lower()
            if lowered and lowered not in hay:
                continue
            if shown >= self.MAX_MODEL_ROWS:
                break
            if row.get("certified"):
                mark = Text(GLYPHS["check"], style=pal["ok"])
            else:
                mark = Text("x", style=pal["faint"])
            cells = [
                mark,
                fit_cell(row.get("name") or row.get("id"), name_width),
                fit_cell(row.get("id"), id_width),
            ]
            if show_prices:
                cells.extend([row.get("price_in") or "", row.get("price_out") or ""])
            key = "m:" + row["id"]
            table.add_row(*cells, key=key)
            self._model_table_ids.append(key)
            if not needle and row["id"] == preferred:
                highlight_key = key
            shown += 1
        if highlight_key:
            try:
                table.move_cursor(row=self._model_table_ids.index(highlight_key))
            except Exception:
                pass
        self._sync_models_action()

    def _highlighted_model_id(self):
        """Return the highlighted model id, or the typed id, or ``""``."""
        tables = list(self.query("#onb-model-table"))
        if not tables:
            return ""
        table = tables[0]
        try:
            key = str(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)
        except Exception:
            return ""
        if key == "__typed__":
            return self._typed_model
        if key.startswith("m:"):
            return key[2:]
        return ""

    def _highlighted_model_certified(self):
        """Return True when the highlighted Choose a Model row is certified."""
        model_id = self._highlighted_model_id()
        if not model_id:
            return False
        rows, _preferred = self._model_candidates()
        for row in rows:
            if row.get("id") == model_id:
                return bool(row.get("certified"))
        return bool(self._added.get("model") == model_id)

    def _sync_models_action(self):
        """Update the Choose a Model primary button from the highlighted row."""
        certified = self._highlighted_model_certified()
        for btn in self.query("#onb-use-model"):
            btn.label = models_action_label(certified)

    def _use_highlighted_model(self):
        """Close setup when the highlighted row is certified; otherwise ask for a pick."""
        if self._connecting:
            return
        model_id = self._highlighted_model_id()
        if model_id and self._highlighted_model_certified():
            if self._engine is not None:
                try:
                    pid = self._pending.get("provider") or self._provider["id"]
                    self._engine.set_model(pid, model_id)
                except Exception as exc:
                    self._set_model_status(str(exc))
                    return
            if "dictation" in self._step_order() and self._step_order()[-1] == "dictation":
                self._step = "dictation"
                self._render_step()
                return
            self.dismiss(self._dismiss_payload(skipped=False))
            return
        self._set_model_status(t("Pick a model from the list to test it."))

    def _certify_highlighted_model(self):
        """Certify the highlighted or typed model and stay on Choose a Model."""
        if self._connecting:
            return
        model_id = self._highlighted_model_id()
        if not model_id:
            self._set_model_status(t("Type a model id, or pick one from the list."))
            return
        self._save_connection(model_id)

    def _pick_option(self, option_id):
        """Turn a model-list option id into a model id and save the connection."""
        oid = str(option_id or "")
        if oid == "__typed__":
            model_id = self._typed_model
        elif oid.startswith("m:"):
            model_id = oid[2:]
        else:
            model_id = ""
        if model_id:
            self._save_connection(model_id)

    def _set_model_status(self, message):
        """Show ``message`` on the Choose a Model status line."""
        for note in self.query("#onb-models-note"):
            note.update(Text(str(message), style=get_palette(self._selected_palette)["error"]))
            return
        # The picking step was skipped, so the connect step is still on screen.
        self._set_status(message, "err")

    def _wake_status(self, message, error=False):
        """Show the wake-check line on the model step, or on the connect step if picking was skipped."""
        if error:
            self._set_model_status(message)
            return
        pal = get_palette(self._selected_palette)
        for note in self.query("#onb-models-note"):
            note.update(Text(str(message), style=pal["muted"]))
            return
        self._set_status(message)

    def _save_connection(self, model_id):
        """Ask the chosen model the wake question, then save only if the reply contains 12.

        The URL check only proved the endpoint answered. The connected sentence waits
        for ``connect_provider``. The call runs on a worker so the box keeps painting.
        A failure stays on this step and writes nothing.
        """
        if self._connecting:
            return
        try:
            from hotfix_harness.onboarding import model_outputs_images
        except Exception:
            model_outputs_images = None
        if callable(model_outputs_images) and model_outputs_images(model_id, getattr(self, "_listed_rows", None)):
            self._set_model_status(t("That model makes images. Hotfix needs a text model."))
            return
        pending = dict(self._pending)
        pid = pending.get("provider") or self._provider["id"]
        key = str(pending.get("raw_key") or "").strip()
        # A found route passes no key, so the harness resolves it in place and
        # ``connect_provider`` copies nothing into ``secrets.json``.
        if not key and not pending.get("stored_key"):
            key = self._saved_key(pid)
        home_dir = None
        session = getattr(self._engine, "session", None) if self._engine is not None else None
        if session is not None:
            home_dir = getattr(session, "home_dir", None)
        self._connecting = True
        self._wake_status(t("Checking %(model)s...", model=model_id))
        attempt = self._connect_attempt
        self.run_worker(
            lambda: self._probe_in_thread(
                pid,
                model_id,
                key,
                pending,
                home_dir,
                attempt,
            ),
            thread=True,
            exclusive=True,
            group="onb-wake",
        )

    def _probe_in_thread(self, provider_id, model_id, api_key, pending, home_dir, attempt):
        """Worker body: certify the model and hand the answer back to the UI thread."""
        try:
            from hotfix_harness.certification import connect_provider

            result = connect_provider(
                provider_id,
                model_id,
                api_key=api_key,
                base_url=pending.get("base_url") or "",
                name=(pending.get("label") or "") if pending.get("custom") else "",
                api_key_slot=pending.get("slot") or "",
                local=bool(pending.get("local")),
                listed_models=list(getattr(self, "_listed_rows", None) or []),
                home_dir=home_dir,
                config=self._config(),
            )
        except Exception as exc:
            result = {"ok": False, "message": str(exc)}
        try:
            self.app.call_from_thread(self._after_probe, result, model_id, attempt)
        except Exception:
            # The app closed while the model was answering; nothing is left to update.
            pass

    def _after_probe(self, result, model_id, attempt):
        """Save and continue only when the wake check passed; otherwise stay and say why."""
        if not self.is_attached or attempt != self._connect_attempt:
            return
        self._connecting = False
        if not result.get("ok"):
            self._wake_status(str(result.get("message") or t("The model did not answer.")), error=True)
            return
        self._pending["levels"] = list(result.get("levels") or [])
        self._commit_connection(model_id)

    def _commit_connection(self, model_id):
        """Switch the session to the certified model, then ask Switch/Keep or finish setup.

        ``connect_provider`` already saved the provider, the model, the key, and
        the certification record. This step writes nothing.
        """
        pending = dict(self._pending)
        pid = pending.get("provider") or self._provider["id"]
        if self._engine is not None:
            self._catalog = _catalog_models(self._engine)
        self._model_id = model_id
        self._added = {"provider": pid, "model": model_id}

        if self._single_purpose:
            if (pid, model_id) == self._current_route():
                self._finish_add(switch=True)
                return
            self._step = "switch"
            self._render_step()
            return
        if self._engine is not None:
            try:
                self._engine.set_model(pid, model_id)
            except Exception as exc:
                self._set_model_status(str(exc))
                return
        levels = list(pending.get("levels") or [])
        level_text = ", ".join(levels) if levels else "NA"
        self._connected_note = t(
            "Connected through %(provider)s to %(model)s. Thinking levels: %(levels)s.",
            provider=self._provider_name() if pid == self._provider.get("id") else pid,
            model=self._friendly_model(model_id),
            levels=level_text,
        )
        # Theme already happened after language. Stay on Choose a Model so the
        # confirmation and Chat with Hotfix can live on this page (HC-031, HC-033).
        self._step = "models"
        self._render_step()

    def _finish_add(self, switch):
        """Close the add flow; ``switch`` moves the session to the new model first."""
        if switch and self._engine is not None and self._added:
            try:
                self._engine.set_model(self._added["provider"], self._added["model"])
            except Exception as exc:
                self._set_status(str(exc), "err")
                return
        payload = self._dismiss_payload(skipped=False)
        payload["switched"] = bool(switch)
        self.dismiss(payload)

    # Navigation and events
    def _choose_route(self, route):
        """Pick ``route`` (``api`` or ``local``) and open its next step."""
        self._route = route
        self._local_custom = False
        self._step = "provider" if route == "api" else "config"
        self._render_step()

    def _offer_dictation(self):
        """Return True when the optional dictation page should appear."""
        if self._single_purpose or self._language_only or self._yolo_only:
            return False
        return not bool(self._settings.get("dictation_offered"))

    def _save_dictation_offered(self):
        """Remember that the dictation offer was shown."""
        self._settings["dictation_offered"] = True
        if callable(self._save_settings):
            self._save_settings({"dictation_offered": True})

    def _skip_dictation_offer(self):
        """Save the offer as seen and walk on."""
        self._save_dictation_offered()
        self._leave_dictation_offer()

    def _open_dictation_setup(self):
        """Open setup, then walk on when it closes."""
        from hotfix_coder.neo_v7.dictation_ui import DictationSetupScreen

        self._save_dictation_offered()
        self.app.push_screen(
            DictationSetupScreen(
                self._settings,
                save_settings=self._save_settings,
                motion=self._settings.get("motion", "full"),
            ),
            lambda result: self._leave_dictation_offer(),
        )

    def _leave_dictation_offer(self):
        """Move to the next step after the dictation offer, or dismiss."""
        # The offer is already saved, so ``_step_order`` no longer lists it.
        # First run still has theme ahead. A found-route finish dismisses.
        if self._started_at_language and not self._language_only:
            self._step = "theme"
            self._render_step()
            return
        self.dismiss(self._dismiss_payload(skipped=False))

    def _render_dictation_step(self, body, hints):
        """Render the optional dictation offer. Focus starts on Not Now."""
        body.mount(
            Static(
                t("Hold Ctrl+Space, speak, and your words appear in the prompt. The microphone is on only while you hold the key.")
            )
        )
        row = Horizontal(classes="onb-primary-row")
        body.mount(row)
        row.mount(Button(t("Set Up Dictation"), id="onb-dictation-setup", classes="onb-primary-btn"))
        row.mount(Button(t("Not Now"), id="onb-dictation-skip", classes="onb-primary-btn"))
        hints.update(t("Enter skip"))
        self._focus_later("#onb-dictation-skip")

    def _yolo_acknowledged(self):
        """Return True when the person has already accepted YOLO mode."""
        return bool(self._settings.get("yolo_acknowledged"))

    def _save_yolo_ack(self):
        """Record the YOLO acknowledgment in settings."""
        self._settings["yolo_acknowledged"] = True
        if callable(self._save_settings):
            self._save_settings({"yolo_acknowledged": True})

    def _tour_forward(self):
        """Move to the next tour or key-help page."""
        if self._step == "tour_what":
            self._step = "tour_more"
        elif self._step == "tour_more":
            self._step = "tour_yolo"
        elif self._step == "tour_yolo":
            self._save_yolo_ack()
            if self._yolo_only:
                self.dismiss(self._dismiss_payload(skipped=False))
                return
            self._step = self._first_connect_step()
        elif self._step == "key_help_1":
            self._step = "key_help_2"
        elif self._step == "key_help_2":
            self._leave_key_help()
            return
        self._render_step()

    def _leave_key_help(self):
        """Return from key help to the Connect page that opened it."""
        self._step = self._key_help_return or "config"
        self._render_step()

    def _open_key_help(self):
        """Open key help for the chosen provider, starting on the matching page."""
        self._key_help_return = self._step
        if self._provider.get("id") == "openrouter":
            self._step = "key_help_1"
        else:
            self._step = "key_help_2"
        self._render_step()

    def _tour_back(self):
        """Move to the previous tour or key-help page."""
        if self._step == "tour_what":
            # First run put the theme step immediately before the tour.
            if "theme" in self._step_order():
                self._step = "theme"
            elif self._started_at_language:
                self._step = "language"
        elif self._step == "tour_more":
            self._step = "tour_what"
        elif self._step == "tour_yolo" and not self._yolo_only:
            self._step = "tour_more"
        elif self._step == "key_help_2" and self._provider.get("id") == "openrouter":
            self._step = "key_help_1"
        elif self._step in ("key_help_1", "key_help_2"):
            self._leave_key_help()
            return
        self._render_step()

    def _render_tour_step(self, body, hints, title, footer):
        """Render one welcome-tour page.

        The primary button sits in the footer so it stays on screen at 80x24
        while the teaching copy scrolls in the body.
        """
        self.query_one("#onb-top").display = True
        footer.display = True
        pal = get_palette(self._selected_palette)
        if self._step == "tour_what":
            title.update(t("What Hotfix Can Do"))
            body.mount(Static(t("Hotfix is an AI teammate that works in a folder on your computer. You say what you want, and it does the work.")))
            for label, mode_id, sentence in tour_capability_rows():
                row = Text(label, style="bold " + MODE_COLORS.get(mode_id, pal["paper"]))
                row.append("  " + sentence, style=pal["paper"])
                body.mount(Static(row, classes="onb-tour-cap"))
            body.mount(Static(t("After setup, just ask Hotfix to set any of these up.")))
            # ``remove_children`` is asynchronous, so each tour page needs its own
            # Continue id. Reusing ``onb-tour-next`` hangs the next paint.
            footer.mount(Button(t("Continue"), id="onb-tour-what-next", classes="onb-primary-btn"))
        elif self._step == "tour_more":
            title.update(t("Make Hotfix Yours"))
            tiles = Horizontal(id="onb-tour-tiles")
            stacked = int(self.app.size.width or 0) < 100
            tiles.set_class(stacked, "-stacked")
            body.mount(tiles)
            tiles.mount(Static(t("Skills") + "\n" + t("Add skills. Bring in know-how from anywhere, or have Hotfix write it down, so it can repeat complex work your way."), classes="onb-tour-tile -skills"))
            tiles.mount(Static(t("Tools") + "\n" + t("Ask for tools. Tell Hotfix what tool you wish it had. It builds the tool and improves it as you guide it."), classes="onb-tour-tile -tools"))
            tiles.mount(Static(t("Apps (MCP)") + "\n" + t("Connect your apps. Link GitHub, Linear, and more through MCP connections that Hotfix sets up with you."), classes="onb-tour-tile -mcp"))
            body.mount(Static(t("Ask Hotfix in the chat, or open Settings, Customize.")))
            footer.mount(Button(t("Continue"), id="onb-tour-more-next", classes="onb-primary-btn"))
            self.call_after_refresh(self._match_tour_tile_heights)
            self.call_after_refresh(lambda: self.call_after_refresh(self._match_tour_tile_heights))
        else:
            title.update(t("YOLO by Default - User Warning"))
            body.mount(Static(t("Hotfix runs in YOLO mode by default. It edits files and runs commands in your folder without stopping to ask, because Hotfix is built for speed. Speed is Hotfix's job. Safety is yours. Use Hotfix in folders that are safe to change or that are backed up regularly, so a mistake stays contained and can be undone. Smaller and less capable models make more mistakes, so take extra care with them. You can stop a reply at any time with the Stop button, and every turn that changes files has a Restore button.")))
            footer.mount(Button(t("I Understand"), id="onb-yolo-ok", classes="onb-primary-btn"))
        if self._step == "tour_yolo":
            hints.update(t("Enter continue"))
        else:
            hints.update(t("Enter continue") + "  " + GLYPHS["dot"] + "  " + t("Left back"))
        # Theme sits before the tour on first run, so the first tour page can go Back.
        if not self._yolo_only:
            footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
        if self._step == "tour_yolo":
            focus_id = "#onb-yolo-ok"
        elif self._step == "tour_more":
            focus_id = "#onb-tour-more-next"
        else:
            focus_id = "#onb-tour-what-next"
        self._focus_later(focus_id)

    def _render_key_help_step(self, body, hints, title, footer):
        """Render one of the two key-help pages.

        Page 1 appears only for OpenRouter and recommends that service. Page 2
        is the numbered path for the chosen provider. Back to setup returns to
        the Connect page stored in ``_key_help_return``.
        """
        self.query_one("#onb-top").display = True
        footer.display = True
        footer.set_class(True, "-stack")
        pid = self._provider.get("id") or "openrouter"
        if self._step == "key_help_1":
            title.update(t("Hotfix Recommends OpenRouter"))
            body.mount(Static(t("An API key is a password that lets Hotfix use an AI model on your account. Hotfix recommends OpenRouter for your first key. OpenRouter is a widely used service where one key reaches hundreds of models from many AI labs. You pay only for what you use, you can set a spending limit, and you can switch models inside Hotfix at any time.")))
            footer.mount(Button(t("How do I get an OpenRouter key?"), id="onb-key-next-1", classes="onb-primary-btn"))
            hints.update(t("Enter continue") + "  " + GLYPHS["dot"] + "  " + t("Left back"))
            footer.mount(Button(t("Back"), name="onb-back", classes="onb-foot-btn"))
            self._focus_later("#onb-key-next-1")
            return
        if pid == "openrouter":
            title.update(t("Get an OpenRouter Key"))
        else:
            title.update(t("Get a %(provider)s Key", provider=self._provider_name()))
        for line in key_help_instruction_lines(pid):
            body.mount(Static(line, classes="onb-key-step"))
        keys_url = self._keys_url(pid)
        if keys_url:
            site = _url_site(keys_url)
            footer.mount(Button(t("Open %(site)s", site=site), id="onb-open-key-page", classes="onb-primary-btn"))
        footer.mount(Button(t("Back to setup"), id="onb-key-back-setup", classes="neo-pipe-btn"))
        hints.update(t("Left back"))
        focus_id = "#onb-open-key-page" if keys_url else "#onb-key-back-setup"
        self._focus_later(focus_id)

    def _go_back(self):
        """Step back one step in ``_step_order`` (the first step stays put)."""
        order = self._step_order()
        if self._step in order:
            idx = order.index(self._step)
            if idx > 0:
                self._step = order[idx - 1]
                # A short detected list skipped the picking step; Back should too.
                if self._step == "models" and getattr(self, "_skipped_models", False):
                    self._step = "found" if self._via_found else "config"
        self._render_step()

    def on_key(self, event):
        """Left/Right on the route cards; Down from the model filter into the list and Up back."""
        tour_steps = ("tour_what", "tour_more", "tour_yolo", "key_help_1", "key_help_2")
        if self._step in tour_steps and event.key in ("left", "right", "enter"):
            if self._step == "tour_yolo" and event.key in ("right", "enter"):
                # Only the I Understand button, or Enter on it, goes forward.
                focused = self.focused
                if event.key == "enter" and getattr(focused, "id", "") == "onb-yolo-ok":
                    return
                if event.key == "right":
                    event.stop()
                    return
            if self._step == "key_help_2" and event.key in ("right", "enter"):
                # Enter on this page opens the key site or returns to setup; it
                # does not skip the numbered steps.
                return
            if event.key == "left":
                event.stop()
                self._tour_back()
                return
            if event.key in ("right", "enter") and self._step != "tour_yolo":
                event.stop()
                self._tour_forward()
                return
        if self._step == "route" and event.key in ("left", "right"):
            self._route = "local" if self._route == "api" else "api"
            self.query_one("#onb-api-card").set_class(self._route == "api", "selected")
            self.query_one("#onb-local-card").set_class(self._route == "local", "selected")
            target = "#onb-choose-api" if self._route == "api" else "#onb-choose-local"
            self.query_one(target, Button).focus()
            event.stop()
            return
        if self._step != "models":
            return
        focused = self.focused
        if event.key == "down" and isinstance(focused, Input):
            event.stop()
            tables = list(self.query("#onb-model-table"))
            if tables:
                tables[0].focus()
        elif event.key == "up" and isinstance(focused, DataTable):
            event.stop()
            self.query_one("#onb-model-filter", Input).focus()
        elif event.key == "enter" and isinstance(focused, DataTable):
            event.stop()
            self._certify_highlighted_model()

    def _advance_from_language(self):
        """Confirm the chosen language and either dismiss or advance to the next step."""
        if self._language_only:
            self.dismiss(self._dismiss_payload(skipped=False))
            return
        order = self._step_order()
        if "language" in order:
            index = order.index("language")
            if index + 1 < len(order):
                self._step = order[index + 1]
                self._render_step()
                return
        self._step = "theme"
        self._render_step()

    def _advance_from_theme(self):
        """Save the previewed palette and walk on to the first tour page."""
        self._opening_palette = self._selected_palette
        if callable(self._save_settings):
            self._save_settings({"neo_palette": self._selected_palette})
        self._step = "tour_what"
        self._render_step()

    def on_option_list_option_highlighted(self, event):
        """Preview theme or language on highlight, follow the provider, or fill the local URL."""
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
                        btn.label = t("Skip for now. Hotfix cannot answer until a model is connected.")
        elif lid == "onb-theme-list":
            key = str(event.option.id)
            if key in PALETTES:
                self._selected_palette = key
                self._on_palette_preview(key)
                for prev in self.query("#onb-theme-preview"):
                    prev.update(render_theme_preview(key))
        elif lid == "onb-provider-list":
            for prov in named_cloud_providers():
                if prov["id"] == str(event.option.id):
                    self._provider = prov
        elif lid == "onb-local-list":
            oid = str(event.option.id)
            self._local_custom = False
            for btn in self.query("#onb-local-anyway"):
                btn.add_class("hidden")
            if oid.isdigit() and int(oid) < len(self._local_options):
                opt = self._local_options[int(oid)]
                for u in self.query("#onb-local-url"):
                    u.value = opt.get("base_url") or ""
                self._set_status(opt.get("detail") or "")

    def _is_preset_url(self, url):
        """True when ``url`` is one of the detected servers' addresses."""
        return any(opt.get("base_url") == url for opt in self._local_options)

    def on_option_list_option_selected(self, event):
        """Enter on a list row: language, theme, provider, local server, or model."""
        lid = event.option_list.id
        if lid == "onb-language-list":
            self._selected_language = str(event.option.id)
            if callable(self._on_language_preview):
                self._on_language_preview(self._selected_language)
            self._advance_from_language()
        elif lid == "onb-theme-list":
            # Enter or a click picks the theme but keeps setup open; Continue walks on.
            self._selected_palette = str(event.option.id)
            self._on_palette_preview(self._selected_palette)
            buttons = list(self.query("#onb-theme-continue"))
            if buttons:
                buttons[0].focus()
        elif lid == "onb-provider-list":
            self._choose_provider(str(event.option.id))
        elif lid == "onb-found-list":
            self._connect_found()
        elif lid == "onb-local-list":
            self.query_one("#onb-local-url", Input).focus()
        elif lid == "onb-model-list":
            self._pick_option(event.option.id)

    def on_data_table_row_selected(self, event):
        """Enter or a click on a Choose a Model row certifies that model in place."""
        if getattr(event.data_table, "id", "") != "onb-model-table":
            return
        if self._connecting:
            return
        self._certify_highlighted_model()

    def on_data_table_row_highlighted(self, event):
        """Keep the primary button label in step with the highlighted row."""
        if getattr(event.data_table, "id", "") != "onb-model-table":
            return
        self._sync_models_action()

    def on_input_changed(self, event):
        """Filter the model list as the person types."""
        if event.input.id == "onb-model-filter":
            self._fill_model_list(event.value)

    def on_input_submitted(self, event):
        """Enter in a field does what that step's main button does."""
        iid = event.input.id
        if iid in ("onb-api-key", "onb-api-url"):
            self._start_connect()
        elif iid in ("onb-local-url", "onb-local-key"):
            self._connect_local()
        elif iid == "onb-model-filter":
            self._certify_highlighted_model()

    def on_button_pressed(self, event):
        """Handle all onboarding buttons."""
        bid = event.button.id or event.button.name or ""
        if bid == "onb-skip":
            if not self._yolo_acknowledged() and not self._single_purpose:
                self._step = "tour_yolo"
                self._render_step()
                return
            self.dismiss(self._dismiss_payload(skipped=True))
        elif bid == "onb-get-started":
            self._step = "language"
            self._render_step()
        elif bid == "onb-lang-continue":
            self._advance_from_language()
        elif bid == "onb-theme-continue":
            self._advance_from_theme()
        elif bid == "onb-dictation-setup":
            self._open_dictation_setup()
        elif bid == "onb-dictation-skip":
            self._skip_dictation_offer()
        elif bid in ("onb-tour-what-next", "onb-tour-more-next") or bid.startswith("onb-key-next-"):
            self._tour_forward()
        elif bid == "onb-yolo-ok":
            self._tour_forward()
        elif bid == "onb-key-back-setup":
            self._leave_key_help()
        elif bid == "onb-key-help":
            self._open_key_help()
        elif bid == "onb-open-key-page":
            keys_url = self._keys_url(self._provider.get("id"))
            if keys_url:
                self.app.open_url(keys_url)
        elif bid == "onb-custom-connection":
            self._choose_provider("custom_api")
        elif bid == "onb-local-custom":
            self._open_local_custom()
        elif bid == "onb-back":
            if self._step.startswith("tour_") or self._step.startswith("key_help_"):
                self._tour_back()
            else:
                self._go_back()
        elif bid == "onb-found-connect":
            self._connect_found()
        elif bid == "onb-found-other":
            self._via_found = False
            self._pending = {}
            self._step = "route"
            self._render_step()
        elif bid == "onb-choose-api":
            self._choose_route("api")
        elif bid == "onb-choose-local":
            self._choose_route("local")
        elif bid == "onb-provider-continue":
            self._choose_provider(self._provider["id"])
        elif bid == "onb-connect":
            self._start_connect()
        elif bid == "onb-browser-signin":
            self._start_browser_signin()
        elif bid == "onb-get-key":
            keys_url = self._keys_url(self._provider["id"])
            self.app.open_url(keys_url)
            if self._provider["id"] == "openrouter":
                self._set_status(t("Opened openrouter.ai/keys in your browser. Create a key, copy it, and paste it above."))
            else:
                self._set_status(t("Opened %(site)s in your browser. Create a key, copy it, and paste it above.", site=_url_site(keys_url)))
        elif bid == "onb-save-local":
            self._connect_local()
        elif bid == "onb-local-anyway":
            self._connect_local(anyway=True)
        elif bid == "onb-use-model":
            self._use_highlighted_model()
        elif bid == "onb-test-again":
            self._certify_highlighted_model()
        elif bid == "onb-switch-now":
            self._finish_add(switch=True)
        elif bid == "onb-keep":
            self._finish_add(switch=False)
        elif bid == "onb-done":
            self.dismiss(self._dismiss_payload(skipped=False))

    def action_skip_onboarding(self):
        """Escape closes onboarding; on the switch question it keeps the current model."""
        if self._step == "switch" and self._added:
            self._finish_add(switch=False)
            return
        if not self._yolo_acknowledged() and not self._single_purpose:
            self._step = "tour_yolo"
            self._render_step()
            return
        if self._selected_palette != self._opening_palette:
            self._selected_palette = self._opening_palette
            self._on_palette_preview(self._opening_palette)
        self.dismiss(self._dismiss_payload(skipped=True))


class ResumeSessionModal(TablePickerModal):
    """Session-resume dialog backed by ``engine.list_sessions()``."""

    def __init__(self, sessions, on_select, active_id=None, motion="full"):
        """Normalize session records into When / Name / Title / Turns table rows."""
        rows = []
        for sess in sessions or []:
            sid = str(sess.get("session_id") or sess.get("id") or "")
            when = friendly_time(sess.get("updated_at") or sess.get("created_at") or sess.get("local_time") or "-")
            name = str(sess.get("name") or "")[:60]
            title = str(sess.get("title") or sid or "Session")
            if title.startswith(NOTICE_HEADER):
                title = name or t("Untitled chat")
            title = title[:60]
            turns = str(sess.get("turn_count") or sess.get("turns") or "-")
            rows.append({"id": sid, "cells": [when, name, title, turns], "search": sid})
        super().__init__(
            t("Chat History"),
            [t("When"), t("Name"), t("Title"), t("Turns")],
            rows,
            active_id=active_id,
            on_select=lambda row: on_select(row["id"]),
            motion=motion,
        )

    def compose(self):
        """Compose Chat History: New Chat and Rename above the table, then Close."""
        with Vertical(classes="modal-shell-picker"):
            yield Static(self._title, classes="modal-title")
            with Horizontal(classes="modal-footer -tall"):
                yield Button(t("New Chat"), id="history-new", classes="neo-pipe-btn")
                yield Button(t("Rename This Chat"), id="history-rename", classes="neo-pipe-btn")
            yield NeoInput(placeholder=t("Filter..."), id="tbl-filter", classes="modal-filter")
            yield PickerTable(id="tbl-picker", classes="modal-table", cursor_type="row")
            yield Static(
                t("Up/Down move") + "  " + GLYPHS["dot"] + "  " + t("Enter or click select"),
                classes="modal-hints",
            )
            with Horizontal(classes="modal-footer"):
                yield Button(t("Close"), id="tbl-close", classes="modal-close-btn")

    def on_button_pressed(self, event):
        """Start a new chat, rename this chat, or close."""
        bid = event.button.id or ""
        if bid == "history-new":
            self.dismiss("new-chat")
            return
        if bid == "history-rename":
            self.dismiss("rename")
            return
        super().on_button_pressed(event)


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
    """Forge welcome screen: animated ember wordmark, mode chip rows, and three action buttons.

    The card is the transcript's crown. It starts full; ``condense`` shrinks it to the
    wordmark and tagline once a conversation begins, and ``expand`` restores it.
    """

    # ``TranscriptScroll`` keeps a crown above the turns and never releases or clears it.
    is_crown = True

    # (button id, label) for the action row, in display order.
    _ACTIONS = [
        ("neo-welcome-new", mark("New chat")),
        ("neo-welcome-resume", mark("Switch Session")),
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
        palette_name="flame",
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
        yield Static("Move FAST and FIX things.", id="neo-welcome-tagline")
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

    def condense(self):
        """Keep only the wordmark and tagline (the stylesheet hides the rest)."""
        self.add_class("condensed")

    def expand(self):
        """Show the full welcome card again."""
        self.remove_class("condensed")

    def _tick_ember(self):
        """Shift the ember phase so heat travels left to right across the wordmark."""
        if not self.is_attached or self._motion == "off":
            return
        if not getattr(self.app, "ambient_awake_now", True):
            return
        stage = self.parent
        if stage is not None and stage.scroll_y > self.outer_size.height:
            # Scrolled off the top: repainting it would cost time nobody can see.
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
        color = MODE_COLORS.get(mode_id, MODE_COLORS["coder"])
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

    def __init__(self, diffs, initial_path=None, palette_name="flame", motion="full"):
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
            yield Static(t("Up/Down switch file"), classes="modal-hints")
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
        target = self.query_one("#rev-diff-text", Static)
        if not self._diffs:
            target.update(t("No files edited in this chat yet."))
            return
        item = self._diffs[self._active_idx]
        header = Content.styled(item["path"] + "\n\n", "bold $neo-paper")
        target.update(Content.assemble(header, diff_content(item.get("hunks") or [], item["path"])))

    def on_option_list_option_highlighted(self, event):
        """Switch diff preview as selection moves."""
        if event.option_list.id == "rev-files":
            self._active_idx = int(event.option.id)
            self._paint_diff()

    def on_button_pressed(self, event):
        """Close on Close button."""
        if event.button.id == "rev-close":
            self.dismiss(None)
