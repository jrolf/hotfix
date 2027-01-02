"""Main Textual application and launcher for the live, shippable ``hotfix neo-v7`` interface."""

import argparse
from datetime import datetime
import os
from pathlib import Path
import shlex
import sys
import time
import traceback

from rich.cells import cell_len
from rich.text import Text
import textual
from textual import events
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen, Screen
from textual.widget import Widget
from textual.widgets import Button, Static

from hotfix_harness.conversation.modes import canonical_mode, get_mode_spec
from hotfix_harness.conversation.store import new_session_id
from hotfix_coder import __version__ as coder_version
from hotfix_coder.neo_v7.bridge import EngineBridge
from hotfix_coder.neo_v7.i18n import (
    language_entry,
    language_ids,
    localized,
    mark,
    normalize_language,
    relabel,
    set_language,
    t,
)
from hotfix_coder.neo_v7.kit import (
    CredentialEditModal,
    HeatLine,
    AttachmentTray,
    CommandList,
    LogsModal,
    NeoComposer,
    NeoInput,
    NewChatConfirmModal,
    OptionPickerModal,
    service_picker_items,
    SettingsModal,
    RestoreFilesModal,
    ShortcutsModal,
    MODEL_PICKER_CLOUD_ORDER,
    ModelPickerModal,
    TablePickerModal,
    TerminalInputGuard,
    ThinkingPulse,
    TranscriptScroll,
    StopLink,
    TurnLiveRow,
    WHEEL_LINES,
    accept_wheel_event,
    apply_one_row_scroll,
    ambient_awake,
    copy_native_clipboard,
    flash_press,
    activity_label,
    filter_app_commands,
    format_help_text,
    format_info_report,
    merge_file_change,
    open_terminal_window,
    carried_model,
    restore_result_text,
    running_harness,
    secret_card_prompt,
    unknown_command_text,
    export_folder,
    write_export,
    write_review_lines,
)
from hotfix_coder.neo_v7.onboarding import (
    OnboardingScreen,
    ResumeSessionModal,
    ReviewModal,
    WelcomeForge,
    _shorten_home,
)
from hotfix_coder.neo_v7.header import NeoHeader
from hotfix_coder.neo_v7.header import format_header_date as _format_header_date
from hotfix_coder.neo_v7.header import format_header_time as _format_header_time
from hotfix_coder.neo_v7.rail import NeoRail
from hotfix_coder.neo_v7.routines_ui import RoutineCard, RoutinesMixin
from hotfix_coder.neo_v7.server_ui import ServerMixin
from hotfix_coder.neo_v7.dictation_ui import DictationMixin
from hotfix_coder.neo_v7.model import (
    append_segment,
    copy_chat_from_model,
    drop_turns_from,
    engine_turn_index,
    extend_segment_text,
    has_turn,
    thinking_view_for,
    prose_text_for_segment,
    quote_from_model,
    replace_segment_with_blocks,
    reply_text_for_turn,
    segment_by_id,
    set_segment_expanded,
    turns_at_or_after,
    user_text_for_segment,
    is_work_member,
    work_row_from_segment,
)
from hotfix_coder.neo_v7.selection import InputRecorder, NeoScreen
from hotfix_coder.neo_v7.script import SCENARIOS, ScriptReplayer
from hotfix_coder.neo_v7.streamer import RevealQueue
from hotfix_coder.neo_v7.tokens import (
    BRAND_GRADIENT,
    DEFAULT_SETTINGS,
    GLYPHS,
    APP_ACTIONS,
    HEADER_TOOLTIPS,
    header_icon_width,
    LINKEDIN_URL,
    MODES,
    PALETTE_ALIASES,
    PALETTES,
    THINK_LEVELS,
    accent_roles,
    build_textual_theme,
    get_palette,
    resolve_palette_id,
    gradient_text,
    palette_css_variables,
    model_chip_label,
    short_model_name,
    think_chip_label,
)
from hotfix_coder.neo_v7.transcript import (
    ArtifactCard,
    CodeBlockCard,
    DelegationGroup,
    DiffCard,
    LaneCard,
    LaunchOfferCard,
    NextStepChips,
    ModeSwitchCard,
    NoticeLine,
    PipeFrame,
    PlanCard,
    ProseBlock,
    QuestionCard,
    RecoveryCard,
    SteerCard,
    ThoughtBlock,
    ToolRow,
    FileLinksLine,
    TurnFooter,
    WorkGroup,
    split_trailing_next_steps,
    sync_user_message_tooltips,
    TurnPipe,
    UserMessage,
    local_hhmmss_cc,
)
from hotfix_coder.neo_v7.window import built_margins, next_action, turn_offsets


def _format_header_clock(dt=None):
    """Format local date and time as ``Mon Sept 03 ~ 14:23:43``."""
    now = dt or datetime.now()
    text = now.strftime("%a %b %d ~ %H:%M:%S")
    return text.replace(" Sep ", " Sept ")


def client_versions():
    """Return the versions only the interface knows, for the saved full record."""
    return {"coder_version": coder_version, "textual_version": textual.__version__}


def neo_argv(*options):
    """Return the command that starts another Neo V7 with this same Python.

    Example: ``neo_argv("--resume", "abc")`` ends with ``neo-v7 --resume abc``.
    """
    return [sys.executable, "-m", "hotfix_coder", "neo-v7"] + list(options)


def header_fit(room, label, clock):
    """Return ``(name, clock)`` as they fit in ``room`` cells between the badge and icons.

    The clock is shown whole or not at all, so a clipped time never appears. A long
    name gives way to it first, shortening with ``...`` down to 8 characters.

    Example::

        header_fit(14, "Fri Dec 25", "14:05:09")   # ("Fri Dec 25", "")
    """
    # The shortest the name can get: itself, or 8 characters plus the three dots.
    shortest = min(cell_len(label), 11)
    if shortest + cell_len(clock) > room:
        clock = ""
    shown = label
    longest = room - cell_len(clock)
    if len(label) > 11 and cell_len(label) > longest:
        shown = label[: max(8, longest - 3)] + "..."
    return shown, clock


def hyperlog_recording():
    """Return True when this launch is writing a Hyperlog record."""
    return bool(os.environ.get("HOTFIX_HYPERLOG_DIR"))


def header_badge_label(harness_label):
    """Return the top-bar badge, with HYPERLOG appended while recording."""
    label = str(harness_label or "")
    if hyperlog_recording():
        return (label + " HYPERLOG").strip()
    return label


def header_icons_collapsed(width, badge_label, icon_labels):
    """Return True when the right-hand icons cannot all fit on the header row.

    Settings stays, because it is the catch-all for every action the hidden icons open.
    """
    icons = 0
    for label in icon_labels or []:
        icons += max(3, cell_len(str(label)) + 2)
    # Same chrome as ``header_fixed_cells``, plus a 16-cell name and the icons.
    chrome = header_fixed_cells(badge_label, icon_labels) + 16
    return int(width or 0) < chrome


def header_fixed_cells(badge_label, icon_labels):
    """Return the header cells that are not the chat name or the clock.

    Measured on a painted Neo V7 row: edge padding, the rail button and its
    margin, the brand, the harness badge, the name button's two margins, and
    each icon. The name button is at least 16 cells wide, so a 16-character
    name does not need extra padding counted against the label. The earlier
    formula reserved six cells for that padding and cut ``reset-hour-proof``
    at 80 columns while the button still had room.

    Example::

        header_fixed_cells("NEO-04B", ["+", "☰"])  # a small integer
    """
    icons = 0
    slot = header_icon_width()
    for label in icon_labels or []:
        icons += max(slot, cell_len(str(label)) + 2)
    badge = cell_len(str(badge_label or "")) + 5
    # Edge padding 2, rail 6, brand 16, badge, name margins 2. Room is for the
    # label itself; the name button is 18 cells so those 16 characters paint.
    return 2 + 6 + 16 + badge + 2 + icons


def header_tooltip(entry):
    """Return the hover card for one ``HEADER_TOOLTIPS`` entry in the active language.

    The name is bold with its shortcut beside it; the description sits below, dimmed.
    """
    card = Text()
    card.append(t(entry["name"]), style="bold")
    if entry["keys"]:
        card.append("  " + entry["keys"], style="dim")
    card.append("\n" + t(entry["text"]), style="dim")
    return card


def _model_row_id(provider, model):
    """The model picker's row key: the same id can live under two providers, so both are in it."""
    return "%s::%s" % (provider, model)


def _picker_route_label(item):
    """Short route name for a picker row: ``Local :8080`` for local servers, else the provider name.

    ``item`` is a ``list_catalog_models`` row (``provider``, ``provider_name``, ``base_url``,
    ``is_local``, ``pinned_providers``). Example: ``{"provider": "anthropic", "provider_name":
    "Anthropic"}`` is ``"Anthropic"``; ``{"is_local": True, "base_url":
    "http://localhost:8080/v1"}`` is ``"Local :8080"``. An OpenRouter row the catalog pins to
    an upstream provider names it, ``"OpenRouter (z-ai/fp8)"``, because that pin decides who
    actually serves the request.
    """
    if item.get("is_local"):
        base_url = str(item.get("base_url") or "")
        port = ""
        if ":" in base_url.split("//", 1)[-1]:
            port = base_url.split("//", 1)[-1].split("/", 1)[0].rsplit(":", 1)[-1]
        return "Local :%s" % port if port.isdigit() else "Local"
    label = str(item.get("provider_name") or item.get("provider") or "openrouter")
    pinned = item.get("pinned_providers") or []
    if pinned:
        label = "%s (%s)" % (label, ", ".join(pinned))
    return label


def _thinking_cell(item):
    """Return the Thinking column text for one catalog or picker row.

    Certified levels are joined by spaces. A certified model with no level is
    ``NA``. Anything else is ``-``.
    """
    if not item.get("certified"):
        return "-"
    levels = list(item.get("thinking_levels") or [])
    if not levels:
        return "NA"
    return " ".join(str(level) for level in levels)


def _model_picker_row(item, live=False):
    """Turn one catalog row into a model picker row (``None`` without an id).

    Cells: display name, route, wire id, ``$in / $out`` per million tokens,
    context window, and certified thinking levels. ``live`` marks a model a
    running local server reported (not in the catalog).
    """
    model_id = str(item.get("id") or "")
    if not model_id:
        return None
    provider = str(item.get("provider") or "openrouter")
    name = str(item.get("name") or "") or short_model_name(model_id)
    cost = item.get("cost") or {}
    if cost.get("input") is not None and cost.get("output") is not None:
        price = "$%.2f / $%.2f" % (float(cost["input"]), float(cost["output"]))
    else:
        price = "-"
    context = item.get("contextWindow")
    context_label = ("%dk" % (int(context) // 1000)) if context else "-"
    route = _picker_route_label(item)
    if live:
        route = "%s (%s)" % (route, t("live"))
    thinking = _thinking_cell(item)
    return {
        "id": _model_row_id(provider, model_id),
        "provider": provider,
        "model": model_id,
        "cells": [name, route, model_id, price, context_label, thinking],
        "name": name,
        "price_in": ("$%.2f" % float(cost["input"])) if cost.get("input") is not None else "",
        "price_out": ("$%.2f" % float(cost["output"])) if cost.get("output") is not None else "",
        "context": context_label if context else "",
        "thinking": thinking,
        "certified": bool(item.get("certified")),
        "thinking_levels": list(item.get("thinking_levels") or []),
        "shortName": str(item.get("shortName") or item.get("provider_name") or provider),
    }


class _CreditLink(Static):
    """Clickable composer footer credit linking to James Rolfsen's LinkedIn."""

    def on_click(self):
        """Open James Rolfsen's LinkedIn profile."""
        self.app.open_url(LINKEDIN_URL)


class _ControlsRow(Horizontal):
    """Composer controls row that refits the credit whenever its own width changes.

    The row narrows without an app resize when the rail opens or a chip label grows, so
    the app-level ``on_resize`` alone would leave a stale (possibly clipped) credit.
    """

    def on_resize(self):
        """Refit the credit for the new row width."""
        painter = getattr(self.app, "_paint_credit", None)
        if callable(painter):
            painter()


class NeoV7App(ServerMixin, RoutinesMixin, DictationMixin, App):
    """Live Neo V7 interface bound to ``SessionEngine`` (with fixture mode for tests/shots)."""

    CSS_PATH = "neo.tcss"
    ENABLE_COMMAND_PALETTE = False

    # Seconds Stop waits for the engine's own turn end before closing the turn locally.
    STOP_WATCHDOG_S = 5.0

    # Crash-loop cutoff for ``_handle_exception``: more than this many contained UI
    # errors inside this many seconds falls back to Textual's normal exit.
    UI_ERROR_BURST = 5
    UI_ERROR_WINDOW_S = 10.0

    # Turn-content events dropped once Stop was pressed: the person asked for silence,
    # so late deltas, tool rows, lanes, and cards from the aborting turn never render.
    # ``file_changed`` and ``usage`` still apply because those edits and costs happened.
    LATE_EVENT_KINDS = (
        "thinking_delta", "lane_text", "delegation_open", "delegation_close",
        "tool_start", "tool_end", "tool_error", "parallel_open", "lane_open",
        "lane_step", "lane_close", "parallel_fold", "prose_delta", "prose_end",
        "code_open", "code_delta", "code_end", "diff_open", "diff_line", "diff_end",
        "question", "hotfix_plan", "hotfix_decision", "hotfix_verifier_gate",
        "hotfix_artifact", "observation_spill", "hotfix_next_steps",
        "steer_open", "steer_received", "steer_delta", "steer_reply_end",
    )

    # Presentation timeline (see ``_on_ui_event``). Agent prose has a speed limit
    # (``RevealQueue``), so events that change the transcript's shape wait behind any
    # prose still being written; otherwise a fast model's backlog would be dumped in one
    # block the moment a tool row or the turn end arrived. Streaming deltas join the
    # wait only when other events are already waiting, which keeps their order intact.
    # Telemetry (``usage``, ``file_changed``, ``*_changed``) never waits.
    STREAM_DELTA_KINDS = ("prose_delta", "thinking_delta", "lane_text", "steer_delta")
    ORDERED_EVENT_KINDS = LATE_EVENT_KINDS + ("turn_end",)

    BINDINGS = [
        Binding("ctrl+p", "open_model_modal", "Models", priority=True, id="model"),
        Binding("ctrl+m", "open_mode_modal", "Mode", priority=True, id="mode-picker"),
        Binding("shift+tab", "cycle_mode", "Cycle Mode", priority=True, id="mode"),
        # Cmd+T on macOS terminals that forward it (super+t) and Ctrl+T everywhere both
        # cycle the theme; the Thinking picker moved to Ctrl+R (and the Think chip).
        Binding("ctrl+t,super+t", "cycle_theme", "Theme", priority=True, id="theme"),
        # Ctrl+L is already View Logs (and Cmd+L is intercepted by macOS terminals), so Ctrl+O cycles languages.
        Binding("ctrl+o", "cycle_language", "Language", priority=True, id="language"),
        Binding("ctrl+r", "open_think_modal", "Thinking", priority=True, id="thinking"),
        Binding("ctrl+b", "toggle_rail", "Panel", priority=True, id="rail"),
        Binding("ctrl+k", "open_shortcuts_modal", "Shortcuts", priority=True, id="shortcuts"),
        Binding("ctrl+l", "open_logs_modal", "Logs", priority=True, id="logs"),
        Binding("ctrl+s", "open_settings_modal", "Settings", priority=True, id="settings"),
        Binding("ctrl+y", "copy_full_chat", "Copy Chat", priority=True, id="save-chat"),
        Binding("ctrl+g", "quote_selection", "Quote Selection", priority=True, id="quote"),
        Binding("end", "jump_latest", "Jump to latest", id="end"),
        Binding("ctrl+q", "quit_app", "Quit", priority=True, id="quit"),
        Binding("escape", "handle_escape", "Stop / Close", priority=True, id="escape"),
        Binding("ctrl+@,ctrl+at,ctrl+space,super+space", "dictation_key", "Dictate", priority=True, show=False),
    ]

    def __init__(
        self,
        engine=None,
        settings=None,
        skip_onboarding=False,
        speed=1.0,
        start_scenario=None,
        save_settings=None,
        open_engine=None,
    ):
        """Build the app.

        ``save_settings`` is a callable taking an updates dict (normally the harness
        ``save_user_settings``) used to persist the chosen theme as ``neo_palette``. It
        is None by default so tests and fixture runs never write the real settings file;
        ``launch_neo_v7`` passes the real writer. ``open_engine`` opens another
        harness's engine for a live switch (see ``launch_neo_v7``).
        """
        self._engine = engine
        self._open_engine = open_engine
        # The id being switched to while its engine starts; empty otherwise.
        self._switching_harness = ""
        self._save_settings = save_settings
        self._settings = dict(DEFAULT_SETTINGS)
        self._saved_language = None
        if engine is not None and getattr(engine, "session", None) is not None:
            cfg = getattr(engine.session, "config", None) or {}
            self._saved_language = normalize_language(cfg.get("language"))
            # ``neo_palette`` is Neo's own persisted choice; the harness ``theme`` key uses
            # a different id set, so it only counts when it happens to name a Neo palette.
            for key in ("neo_palette", "theme"):
                theme = str(cfg.get(key) or "").strip().lower()
                resolved = resolve_palette_id(theme) if theme else ""
                if theme and (theme in PALETTES or theme in PALETTE_ALIASES):
                    self._settings["palette"] = resolved
                    break
            # ``neo_rail`` is the last open/closed state of the sidebar. Missing means a
            # new install, which keeps DEFAULT_SETTINGS["rail"] ("hidden").
            saved_rail = str(cfg.get("neo_rail") or "").strip().lower()
            if saved_rail in ("left", "hidden"):
                self._settings["rail"] = saved_rail
            if cfg.get("yolo_acknowledged"):
                self._settings["yolo_acknowledged"] = True
            for key in ("dictation_enabled", "dictation_provider", "dictation_model", "dictation_offered"):
                if key in cfg:
                    self._settings[key] = cfg.get(key)
            saved_keymap = cfg.get("keymap")
            if isinstance(saved_keymap, dict):
                self._settings["keymap"] = dict(saved_keymap)
        if settings:
            self._settings.update(settings)
        from hotfix_coder.neo_v7.tokens import current_keymap

        self._keymap = current_keymap(self._settings.get("keymap"))
        active_lang = normalize_language(self._settings.get("language")) or self._saved_language or "en"
        self._settings["language"] = active_lang
        set_language(active_lang)
        self._dictation_start_state()
        super().__init__()
        # Error containment (see ``_handle_exception``): None means "contain unless
        # headless"; tests set True to exercise the boundary.
        self.contain_ui_errors = None
        self._ui_ready = False
        self._ui_error_times = []
        self._skip_onboarding = bool(skip_onboarding)
        self._speed = float(speed)
        self._start_scenario = start_scenario
        self._boot_ts = time.monotonic()
        self._bridge = EngineBridge(engine, self) if engine is not None else None
        self._replayer = ScriptReplayer(self, speed=self._speed)
        self._turn_counter = 0
        # Editing a sent message (see ``begin_edit``): the turn being edited (0 for none),
        # the unsent draft it set aside, and True while an edited message waits for the
        # old turn to stop.
        self._editing_tid = 0
        self._edit_draft = ""
        self._resending = False
        self._active_turn_id = 0
        self._active_turn_pipe = None
        # Stop bookkeeping (see ``stop_run``): the turn being stopped, the turn the
        # watchdog already closed locally, and the pending watchdog timer.
        self._stopping_tid = None
        self._abandoned_tid = None
        self._stop_timer = None
        self._active_prose = None
        self._prose_queue = None
        # Transcript events held until the prose ahead of them is fully revealed, and
        # a guard so a replay never starts a nested replay (which would reorder events).
        self._ui_backlog = []
        self._replaying = False
        self._active_thought = None
        # Open hop-0 thought/tool stretch. Closed when a non-work widget mounts,
        # and collapsed when the agent produces user-facing text.
        self._active_work = None
        self._active_work_id = None
        self._lane_thoughts = {}
        self._thought_queues = {}
        self._thinking_pulse = None
        # Steer cards of the running turn, oldest first (see ``SteerCard``).
        self._steer_cards = []
        self._live_row = None
        self._live_pipe = None
        # Where the user-card border gradient starts (0..1 around the perimeter).
        self.user_border_phase = 0.0
        # Monotonic time until which the header clock shows a flashed message instead.
        self._clock_flash_until = 0.0
        # Widgets the animation clock repaints. The clock iterates this set and
        # never walks the tree.
        self._animated = set()
        self._anim_timer = None
        self._drain_timer = None
        # Inputs to ``ambient_awake`` and its last answer (see ``_sync_ambient``).
        # Every decorative tick reads ``ambient_awake_now`` and paints nothing when False.
        self._terminal_focused = True
        self._last_input_ts = time.monotonic()
        self.ambient_awake_now = True
        # Routes already asked to certify in this session, so launch does not loop.
        self._certify_attempted = set()
        self._stage_widget = None
        self._header_name_btn = None
        self._header_clock = None
        self._header_rename = None
        self._rail = None
        # Permanent rule: the smallest wheel move is one row, on every scrollable
        # surface. Textual's default is two. The notch gate drops the twin event
        # some terminals emit for one physical click of the wheel.
        self.scroll_sensitivity_y = WHEEL_LINES
        apply_one_row_scroll(self)
        self._last_stream_ts = 0.0
        # Set when a new message is mounted before the engine echoes it.
        self._pending_echo_text = ""
        # Files and screenshots staged on the current draft. Cleared on send and
        # when the session id changes. A harness switch keeps the same session,
        # so the chips stay.
        self._attachments = []
        self._attach_counter = 0
        self._send_after_reading = False
        # Attachment block of each sent turn, kept so Edit then Send can put the
        # same files back on the replacement message.
        self._turn_blocks = {}
        # Routes that already refused image input. A later screenshot on the
        # same route fails at once instead of calling the model again.
        self._vision_refused = set()
        self._active_lanes = {}
        self._active_groups = {}
        self._open_group_id = None
        self._active_codes = {}
        self._active_diffs = {}
        self._active_tools = {}
        self._turn_diffs = []
        self._turn_file_paths = []
        self._turn_widgets = {}
        self._turn_replies = {}
        self._turn_prompts = {}
        # The conversation as segment dicts. Copy, Undo, Fork, and quote read this
        # list; widgets are only the current rendering of it.
        self._segments = []
        self._segment_seq = [0]
        self._active_prose_id = None
        self._active_thought_id = None
        self._lane_thought_ids = {}
        self._lane_text_ids = {}
        self._code_segment_ids = {}
        self._diff_segment_ids = {}
        self._tool_segment_ids = {}
        self._lane_segment_ids = {}
        self._group_segment_ids = {}
        self._steer_segment_id = None
        # Steps from ``hotfix_next_steps`` wait here until ``turn_end`` mounts them as
        # ``NextStepChips``; the mounted row is kept so the next message can remove it.
        self._pending_next_steps = []
        self._next_step_chips = None
        # The open mode-switch card, if any. Esc and a new composer message stay.
        self._mode_switch_card = None
        # The question card still waiting for an answer, if any.
        self._open_question_card = None
        self._selected_text = ""
        self._last_prompt = ""
        # Held when the person sends before a model is connected. Restored to
        # the composer, then sent once a connection succeeds.
        self._pending_prompt = ""
        # Transcript window (see ``window.py`` and ``sync_transcript_window``). ``band``
        # is the contiguous run of turns that is built, ``heights`` remembers the
        # measured height of every turn so a released one can be stood in for, and the
        # two sums are the released heights on each side of the band.
        self._band = []
        self._turn_heights = {}
        self._released_turns = set()
        self._band_above_rows = 0
        self._band_below_rows = 0
        self._window_slice_scheduled = False
        self._window_syncs = 0
        self._logs = [
            {"time": local_hhmmss_cc(), "kind": "boot", "message": "Session initialized (hotfix_coder.neo_v7)"},
        ]
        self._state = self._initial_state()
        self._input_recorder = InputRecorder()

    def _engine_current_model(self):
        """Return the engine's ``current_model()`` dict, or one derived from session config.

        ``SessionEngine.current_model()`` is the single source of truth for the active model
        (provider, model id, display name, base URL, local or cloud). Older or fake engines
        without it fall back to ``session.config``; there is no attribute probing on the
        session object, which is what used to leave the chip stale after a switch.
        """
        engine = self._engine
        if engine is None or getattr(engine, "session", None) is None:
            return None
        if hasattr(engine, "current_model"):
            try:
                current = engine.current_model()
            except Exception as exc:
                self._log("model", "Could not read the current model: %s" % exc)
                current = None
            if isinstance(current, dict) and current.get("model"):
                return current
        cfg = getattr(engine.session, "config", None) or {}
        model_id = str(cfg.get("default_model") or "deepseek/deepseek-v4.1-flash-1017")
        return {
            "provider": str(cfg.get("default_provider") or "openrouter"),
            "model": model_id,
            "name": model_id,
            "is_local": False,
        }

    def _apply_current_model(self, current):
        """Copy a ``current_model()`` dict into ``self._state`` (provider, model, name, is_local)."""
        if not isinstance(current, dict):
            return
        self._state["provider"] = str(current.get("provider") or "openrouter")
        self._state["model"] = str(current.get("model") or "")
        self._state["model_name"] = str(current.get("name") or current.get("model") or "")
        self._state["is_local"] = bool(current.get("is_local"))
        cfg = {}
        if self._engine is not None and getattr(self._engine, "session", None) is not None:
            cfg = getattr(self._engine.session, "config", None) or {}
        view = thinking_view_for(current, cfg)
        self._state["thinking"] = view["thinking"]
        self._state["thinking_levels"] = list(view["levels"])
        self._state["thinking_reason"] = view["reason"]
        self._state["certified"] = bool(view["certified"])

    def _initial_state(self):
        """Build initial state dict from ``self._engine`` when present."""
        if self._engine is not None and getattr(self._engine, "session", None) is not None:
            sess = self._engine.session
            cfg = getattr(sess, "config", None) or {}
            current = self._engine_current_model() or {}
            thinking = thinking_view_for(current, cfg)
            return {
                "provider": str(current.get("provider") or "openrouter"),
                "model": str(current.get("model") or ""),
                "model_name": str(current.get("name") or current.get("model") or ""),
                "is_local": bool(current.get("is_local")),
                "mode": canonical_mode(getattr(sess, "mode", None) or "coder"),
                "thinking": thinking["thinking"],
                "thinking_levels": list(thinking["levels"]),
                "thinking_reason": thinking["reason"],
                "cwd": str(getattr(sess, "cwd", None) or "."),
                "session_id": str(getattr(sess, "session_id", None) or ""),
                "tokens_used": 0,
                "tokens_limit": 128000,
                "cost_total": 0.0,
                "cost_history": [],
                "session_cost_known": bool(self._engine.session_cost_known()) if hasattr(self._engine, "session_cost_known") else True,
                "turns": 0,
                "session_elapsed": "00:00",
                "running": False,
                "team": [],
                "files": [],
                "model_ready": True,
            }
        return {
            "provider": "openrouter",
            "model": "deepseek/deepseek-v4.1-flash-1017",
            "model_name": "deepseek/deepseek-v4.1-flash-1017",
            "is_local": False,
            "mode": "coder",
            "thinking": "medium",
            "thinking_levels": [],
            "thinking_reason": "",
            "cwd": ".",
            "session_id": "fixture",
            "tokens_used": 0,
            "tokens_limit": 128000,
            "cost_total": 0.0,
            "cost_history": [],
            "session_cost_known": True,
            "turns": 0,
            "session_elapsed": "00:00",
            "running": False,
            "team": [],
            "files": [],
            "model_ready": True,
        }

    def get_css_variables(self):
        """Provide palette CSS variables before ``neo.tcss`` is parsed."""
        variables = super().get_css_variables()
        variables.update(palette_css_variables(self._settings["palette"]))
        return variables

    def _recent_sessions(self):
        """Read real recent sessions from ``self._engine`` when available."""
        if self._engine is not None and hasattr(self._engine, "list_sessions"):
            try:
                return list(self._engine.list_sessions() or [])
            except Exception:
                return []
        return []

    @property
    def engine(self):
        """The engine in use now; a live harness switch replaces it."""
        return self._engine

    def compose(self):
        """Compose top bar with centered clock, heat line, left rail, stage, and aligned dock."""
        yield NeoHeader()
        yield HeatLine(id="neo-heatline")
        with Horizontal(id="neo-body"):
            yield NeoRail(id="neo-rail")
            with Vertical(id="neo-stage-wrap"):
                with TranscriptScroll(id="neo-stage", on_follow_change=self._on_follow_change):
                    yield WelcomeForge(
                        self._focus_composer,
                        self.open_resume_modal,
                        self.open_add_connection,
                        self._set_mode,
                        cwd=self._state.get("cwd", "."),
                        model=model_chip_label(self._state),
                        mode=self._state.get("mode", "coder"),
                        palette_name=self._settings["palette"],
                        motion=self._settings["motion"],
                    )
                    # Docked to the stage, not the composer, so the pill floats over the
                    # transcript. A child of the dock with a negative offset is clipped
                    # away and never appears.
                    yield localized(Button("", id="neo-jump-latest"), "Jump to latest", suffix=" " + GLYPHS["arrow_down"])
                with Vertical(id="neo-selection-wrap"):
                    with Horizontal(id="neo-selection-bar"):
                        yield Static("", id="neo-selection-text")
                        yield localized(Button("", id="neo-sel-copy", classes="neo-sel-btn"), "Copy text")
                        yield localized(Button("", id="neo-sel-quote", classes="neo-sel-btn"), "Quote text")
                        yield localized(Button("", id="neo-sel-clear", classes="neo-sel-btn"), "Clear")
                with Vertical(id="neo-dock"):
                    yield CommandList()
                    with Vertical(id="neo-composer-box"):
                        yield Static("", id="neo-dictation-status")
                        yield AttachmentTray()
                        with Horizontal(id="neo-composer-main"):
                            yield NeoComposer(
                                "",
                                placeholder=t(self.COMPOSER_PLACEHOLDER_IDLE),
                                id="neo-composer",
                            )
                            yield localized(Button("", id="neo-cancel-edit"), "Cancel")
                            yield localized(Button("", id="neo-primary-btn"), "Send")
                        with _ControlsRow(id="neo-controls-inside"):
                            yield Button("", id="neo-mode-btn", classes="neo-chip-btn")
                            yield Button("", id="neo-model-btn", classes="neo-chip-btn")
                            yield Button("", id="neo-think-btn", classes="neo-chip-btn")
                            yield Button("", id="neo-mic-btn", classes="neo-chip-btn")
                            yield Static("", id="neo-controls-spacer")
                            yield Static(t("Session: %(amount)s", amount="$0.0000"), id="neo-session-cost")
                            yield _CreditLink("", id="neo-credit-link")

    def on_mount(self):
        """Register themes, attach bridge, rebuild history, and check readiness."""
        self._ensure_scratch_folder()
        for name in PALETTES:
            self.register_theme(build_textual_theme(name))
        self._sync_model_ready(probe_local=True)
        self._apply_settings()
        self.apply_keymap()
        self._sync_rail()
        self._sync_responsive()
        # The welcome card has no "end of chat" to mark, so the tail pad starts hidden.
        self._stage_widget = self.query_one("#neo-stage", TranscriptScroll)
        self._stage_widget.on_scroll = self.schedule_transcript_window
        header = self._chat_header()
        self._header_name_btn = header.name_button()
        self._header_clock = header.clock()
        self._header_rename = header.rename_field()
        self._rail = self.query_one("#neo-rail")
        self._stage_widget.set_tail_pad(all(card.has_class("condensed") for card in self.query("#neo-empty")))
        self._tick_clock()
        self._sync_header_icons()
        self._paint_header_identity()
        self.set_interval(1.0, self._tick_clock)
        self.set_interval(0.5, self._check_stream_idle)
        self._anim_timer = self.set_interval(1.0 / self.BORDER_FPS, self._tick_animations)
        self._pause_animation_clock_if_idle()

        if self._bridge is not None:
            self._bridge.attach()
            self._drain_timer = self.set_interval(0.03, self._drain_bridge)
            self._rebuild_history()

        setter = getattr(self._engine, "set_language", None)
        if callable(setter):
            setter(self._settings["language"])

        composer = self.query_one("#neo-composer", NeoComposer)
        composer.mask_fn = getattr(self._engine, "mask_secrets", None)
        composer.focus()
        # From here the screen is usable, so later errors are contained, not fatal.
        self._ui_ready = True
        self._routines_start()
        self._server_start()
        self._sync_mic_chip()
        self._dictation_warm()

        opening_onboarding = False
        if self._start_scenario:
            self._run_starter(self._start_scenario)
        elif not self._skip_onboarding:
            need_lang = self._saved_language is None and callable(self._save_settings)
            need_onboard = self._needs_onboarding()
            if need_lang or need_onboard:
                # A brand new install (no saved language and no model) opens on the splash
                # with one "Get Started" button; an existing install goes straight to the step it lacks.
                if need_lang and need_onboard:
                    start_step = "welcome"
                elif need_lang:
                    start_step = "language"
                else:
                    start_step = "route"
                opening_onboarding = True
                self.push_screen(
                    OnboardingScreen(
                        self._settings,
                        self._preview_palette,
                        engine=self._engine,
                        start_step=start_step,
                        on_language_preview=self._preview_language,
                        language_only=need_lang and not need_onboard,
                        save_settings=self._save_settings,
                    ),
                    self._on_onboarding_done,
                )
            elif not self._settings.get("yolo_acknowledged"):
                # Language and a model already exist. Show the YOLO page once
                # so the acknowledgment is recorded for this install too.
                opening_onboarding = True
                self.push_screen(
                    OnboardingScreen(
                        self._settings,
                        self._preview_palette,
                        engine=self._engine,
                        start_step="tour_yolo",
                        save_settings=self._save_settings,
                    ),
                    self._on_onboarding_done,
                )
        if not opening_onboarding:
            self._certify_active_model_if_needed()

    def _drain_bridge(self):
        """Flush streamed text from the bridge in use now; a harness switch replaces it."""
        if self._bridge is None or self._bridge.drain():
            return
        # Nothing was buffered: sleep until the bridge calls ``wake_drain``.
        if self._drain_timer is not None:
            self._drain_timer.pause()

    def wake_drain(self):
        """Resume the drain timer. Safe to call from the engine's thread.

        ``call_later`` posts a message, which Textual hands to the app's event loop
        from any thread without blocking the caller. The resume is therefore handled
        after any drain already running, so a delta cannot be left stranded.
        """
        self.call_later(self._resume_drain)

    def _resume_drain(self):
        """Resume the drain timer on the app thread."""
        if self._drain_timer is not None:
            self._drain_timer.resume()

    def on_unmount(self):
        """Detach engine listener cleanly."""
        attach = getattr(self, "_server_attach", None)
        if attach:
            try:
                from hotfix_server import client
                from hotfix_server.store import hotfix_home

                client.call(
                    "POST",
                    "/v1/chats/%s/%s/release" % (attach["bot_id"], attach["chat_id"]),
                    home_dir=hotfix_home(),
                )
            except Exception:
                pass
        if self._bridge is not None:
            self._bridge.detach()
        closer = getattr(self._engine, "close", None)
        if callable(closer):
            closer()

    def _needs_onboarding(self):
        """Return True when the live session has no ready model connection."""
        if self._engine is None:
            return True
        try:
            from hotfix_harness.onboarding import check_model_readiness, uses_runtime_llm_builder

            if not uses_runtime_llm_builder(self._engine):
                return False
            return not bool(check_model_readiness(self._engine, probe_local=True).get("ready", True))
        except Exception:
            return False

    def _sync_model_ready(self, probe_local=False):
        """Set ``self._state["model_ready"]`` from the same check the send path uses.

        Fixture sessions and engines that do not use the runtime builder stay
        ready. A live session with no usable connection is not ready, and the
        chip, welcome card, and side panel then read ``No model``.
        """
        ready = True
        if self._engine is not None:
            try:
                from hotfix_harness.onboarding import check_model_readiness, uses_runtime_llm_builder

                if uses_runtime_llm_builder(self._engine):
                    ready = bool(
                        check_model_readiness(self._engine, probe_local=probe_local).get("ready", True)
                    )
            except Exception:
                ready = not self._needs_onboarding()
        self._state["model_ready"] = ready
        return ready

    def _hold_unready_prompt(self, text, edit_tid=0):
        """Keep ``text`` in the composer until a model is connected.

        The send path has already cleared the box. Putting the words back, and
        remembering them as ``_pending_prompt``, means the first question is
        not lost while the person connects a model.
        """
        self._pending_prompt = str(text or "")
        try:
            composer = self.query_one("#neo-composer", NeoComposer)
            composer.load_text(self._pending_prompt)
        except Exception:
            pass
        line = t("Connect a model and Hotfix will send this.")
        notice = NoticeLine(line)
        self._bind_segment(notice, self._record_segment("notice", {"text": line}, turn=0))
        self._mount_to_stage(notice)
        if edit_tid:
            self.begin_edit(edit_tid, text=text)

    def _send_pending_prompt_if_ready(self):
        """Send the held first question once a connection is ready."""
        text = str(self._pending_prompt or "").strip()
        if not text:
            return
        if not self._sync_model_ready():
            return
        self._pending_prompt = ""
        try:
            self.query_one("#neo-composer", NeoComposer).clear()
        except Exception:
            pass
        self._submit_prompt(text)

    def _rebuild_history(self):
        """Render existing ``engine.visible_messages()`` when resuming a session."""
        if self._engine is None or not hasattr(self._engine, "visible_messages"):
            return
        try:
            messages = list(self._engine.visible_messages() or [])
        except Exception:
            return
        if not messages:
            return
        self._clear_empty_state()
        self.query_one("#neo-stage", TranscriptScroll).clear_entries()
        # Turn ids count person messages (1, 2, 3...), exactly like live turns and like
        # ``SessionEngine.rewind``, so Undo on a restored message removes the right turn.
        self._turn_widgets = {}
        self._turn_prompts = {}
        self._turn_replies = {}
        self._reset_window_state()
        self._reset_transcript_model()
        tid = 0
        for msg in messages:
            role = str(msg.get("role") or "")
            content = str(msg.get("content") or "")
            if role == "user":
                tid += 1
                from hotfix_coder.environment_notice import strip_environment_notice

                content = strip_environment_notice(content)
                visible, chips, block = self._visible_attachment_parts(content)
                self._turn_prompts[tid] = visible
                self._turn_blocks[tid] = block
                user = UserMessage(visible, turn_id=tid, allow_undo=True, attachments=chips)
                self._bind_segment(
                    user,
                    self._record_segment(
                        "user",
                        {"text": visible, "stamp": user._stamp, "attachments": chips},
                        turn=tid,
                    ),
                )
                self._mount_to_stage(user, turn_id=tid)
            elif role == "assistant" and content and tid:
                pipe = TurnPipe(turn_id=tid, palette_name=self._settings["palette"])
                self._mount_to_stage(pipe, turn_id=tid)
                pb = ProseBlock(turn_id=tid)
                self._bind_segment(pb, self._record_segment("prose", {"text": content}, turn=tid))
                pipe.mount_block(pb)
                pb.append_delta(content)
                pb.finish()
                pipe.close_turn("Restored", ok=True)
                self._turn_replies[tid] = content
        self._turn_counter = tid
        self._state["turns"] = tid
        self._seen_checkpoints = {row.get("id") for row in self._checkpoint_rows()}
        self._rebuild_review_files()
        self.call_after_refresh(self._resume_follow)
        self.call_after_refresh(self._remount_suspension)

    def _remount_suspension(self):
        """Redraw the card a resumed session is still waiting on."""
        state = getattr(self._engine, "state", None)
        try:
            waiting = (state() or {}).get("suspension") if callable(state) else None
        except Exception:
            waiting = None
        if not waiting:
            return
        pending = waiting.get("pending") or {}
        choices = list(pending.get("choices") or [])
        self._active_turn_id = self._turn_counter
        self._active_turn_pipe = None
        self._render_ui_event(
            {
                "type": "question",
                "request_id": waiting.get("id"),
                "prompt": str(waiting.get("reason") or ""),
                "choices": choices,
                "options": [row.get("label") for row in choices],
                "kind": str(pending.get("kind") or "question"),
            }
        )

    def _checkpoint_rows(self):
        """Return the engine's file checkpoints, newest first; older harnesses have none."""
        lister = getattr(self._engine, "list_checkpoints", None)
        if not callable(lister):
            return []
        try:
            return list(lister() or [])
        except Exception:
            return []

    def _turn_checkpoint(self):
        """Return the id of the checkpoint the turn just took, or ``""`` when it changed nothing."""
        seen = getattr(self, "_seen_checkpoints", set())
        found = ""
        for row in reversed(self._checkpoint_rows()):
            if row.get("id") in seen:
                continue
            seen.add(row.get("id"))
            if not found and not str(row.get("label") or "").startswith("before restoring"):
                found = row.get("id")
        self._seen_checkpoints = seen
        return found

    def restore_files_dialog(self, checkpoint_id):
        """Show what a restore would change and restore on confirmation."""
        try:
            preview = self._engine.preview_restore(checkpoint_id)
        except Exception as exc:
            self.notify(str(exc), severity="error")
            return

        def _apply(confirmed):
            if not confirmed:
                return
            try:
                done = self._engine.restore_files(checkpoint_id)
            except Exception as exc:
                self.notify(str(exc), severity="error")
                return
            self._seen_checkpoints = {row.get("id") for row in self._checkpoint_rows()}
            text = restore_result_text(preview.get("files") or [])
            line = NoticeLine(text)
            self._bind_segment(line, self._record_segment("notice", {"text": text}, turn=0))
            self._mount_to_stage(line)

        self.push_screen(RestoreFilesModal(preview, motion=self._settings["motion"]), _apply)

    def open_launch_command(self, command):
        """Run a ``hotfix launch`` command in a new terminal window, or copy it when none opens."""
        argv = [sys.executable, "-m", "hotfix_coder"] + shlex.split(command)[1:]
        opened, detail = open_terminal_window(argv, self._state.get("cwd") or os.getcwd())
        if opened:
            self.notify(t("Opened in %(terminal)s", terminal=detail))
        else:
            self.copy_text_with_toast(command, t("Command copied. Paste it into a terminal."))

    def _tick_clock(self):
        """Update the centered live date/time clock and session elapsed timer."""
        if not self.is_running or not getattr(self, "_screen_stack", None):
            return
        # A dialog redraws whole whenever the screen behind it changes, so while
        # resting the header clock behind one waits (about 24 to 42 KB/s on setup).
        covered = not self.ambient_awake_now and len(self._screen_stack) > 1
        if not covered and time.monotonic() >= self._clock_flash_until:
            self._paint_header_identity()
        secs = max(int(time.monotonic() - self._boot_ts), 0)
        self._state["session_elapsed"] = "%02d:%02d" % (secs // 60, secs % 60)

    def _on_onboarding_done(self, result):
        """Apply language, theme, and model from setup or the add flow, then focus the composer.

        With a live engine the model state is re-read from ``current_model()``; the result's
        ``model`` is only trusted without one (fixture mode), and never when the person chose
        "Keep current". After an add (``added`` plus ``switched``) the model picker reopens
        with the cursor on the new row, so the person sees where it lives.
        """
        if isinstance(result, dict):
            if result.get("language"):
                self._set_language(result["language"], persist=True)
            if result.get("palette"):
                self._set_palette(result["palette"], apply=False)
            took_model = not result.get("skipped") and result.get("switched", True)
            if self._engine is None and took_model and result.get("model"):
                self._state["model"] = result["model"]
                self._state["model_name"] = result["model"]
                if result.get("provider"):
                    self._state["provider"] = result["provider"]
            self._refresh_from_engine()
            self._apply_settings()
            self._sync_chips()
            self._sync_mic_chip()
            self._sync_rail()
            self._log("onboard", "Completed (%s)" % result.get("model", ""))
            added = result.get("added")
            if isinstance(added, dict) and "switched" in result:
                route = (added.get("provider"), added.get("model"))
                self.call_after_refresh(lambda: self.open_model_modal(cursor_route=route))
                self._certify_active_model_if_needed()
                self._send_pending_prompt_if_ready()
                return
        self._certify_active_model_if_needed()
        if isinstance(result, dict) and result.get("skipped") and self._needs_onboarding():
            try:
                from hotfix_harness.onboarding import check_model_readiness

                readiness = check_model_readiness(self._engine, probe_local=False)
                self._mount_to_stage(RecoveryCard(readiness, can_retry=False))
            except Exception:
                pass
        self._sync_model_ready()
        self._sync_chips()
        self._send_pending_prompt_if_ready()
        self.query_one("#neo-composer", NeoComposer).focus()

    def _set_palette(self, name, persist=True, apply=True):
        """Make ``name`` the active Neo palette, optionally persisting it as ``neo_palette``.

        Every theme change (Ctrl+T / Cmd+T cycling, onboarding, Settings, and the
        ``theme_changed`` event) goes through here so the choice survives a restart.
        Unknown names are ignored. Returns True when the palette was applied.
        """
        name = resolve_palette_id(name)
        if name not in PALETTES:
            return False
        self._settings["palette"] = name
        # The confirmed theme. A preview changes only ``palette``, so it can be undone.
        self._settings["saved_palette"] = name
        if persist and callable(self._save_settings):
            try:
                self._save_settings({"neo_palette": name})
            except Exception as exc:
                self._log("settings", "Could not save theme: %s" % exc)
        if apply:
            self._apply_settings()
        return True

    def _set_language(self, lang_id, persist=True):
        """Make ``lang_id`` the active Neo language, optionally persisting it as ``language``.

        Updates the active catalog, notifies the live engine so subsequent agent turns
        know the preference, and repaints all tagged widgets across open screens.
        Returns True when the language was valid and applied.
        """
        canonical = normalize_language(lang_id)
        if canonical is None:
            return False
        set_language(canonical)
        self._settings["language"] = canonical
        if persist and callable(self._save_settings):
            try:
                self._save_settings({"language": canonical})
            except Exception as exc:
                self._log("settings", "Could not save language: %s" % exc)
        setter = getattr(self._engine, "set_language", None)
        if callable(setter):
            setter(canonical)
        if self.is_mounted:
            for screen in list(self.screen_stack):
                relabel(screen)
                sync_user_message_tooltips(screen)
            self._apply_settings()
            self._refresh_from_engine()
            self._sync_chips()
            self._sync_rail()
            for forge in self.query(WelcomeForge):
                forge.refresh_status(
                    cwd=self._state.get("cwd"),
                    model=model_chip_label(self._state),
                    mode=self._state.get("mode"),
                    palette_name=self._settings["palette"],
                    motion=self._settings["motion"],
                )
                forge._layout_rows()
            running = bool(self._state.get("running"))
            for comp in self.query("#neo-composer"):
                comp.placeholder = t(self.COMPOSER_PLACEHOLDER_RUNNING) if running else t(self.COMPOSER_PLACEHOLDER_IDLE)
        return True

    def action_cycle_language(self):
        """Switch to the next supported language (wrapping around), save it, and flash its native name."""
        ids = language_ids()
        current = self._settings.get("language")
        index = ids.index(current) if current in ids else -1
        following = ids[(index + 1) % len(ids)]
        self._set_language(following)
        self._flash_header(language_entry(following)["native"])
        self._log("settings", "Language -> %s" % following)

    def action_cycle_theme(self):
        """Switch to the next palette (wrapping around), save it, and flash its name.

        No modal and no toast: the header clock shows the theme name for a moment.
        """
        names = list(PALETTES)
        current = self._settings.get("palette")
        index = names.index(current) if current in names else -1
        following = names[(index + 1) % len(names)]
        self._set_palette(following)
        label = PALETTES[following]["label"]
        self._flash_header(t("Theme: %(name)s", name=label))
        self._log("settings", "Theme -> %s" % following)

    def _chat_header(self):
        """Return the top bar on the chat screen, never the Routines copy."""
        stack = getattr(self, "_screen_stack", None)
        if stack:
            found = list(stack[0].query(NeoHeader))
            if found:
                return found[0]
        return self.query_one(NeoHeader)

    def _each_header(self):
        """Yield every mounted top bar, chat first, then any Routines copy."""
        stack = getattr(self, "_screen_stack", None) or []
        seen = []
        for screen in stack:
            for header in screen.query(NeoHeader):
                if header not in seen:
                    seen.append(header)
                    yield header

    def _header_renaming(self):
        """Return True while the header name field is open."""
        field = self._header_rename
        if field is None:
            return False
        return bool(field.display)

    def _header_label(self):
        """Return the session name, or today's date when the session is unnamed."""
        name = str(self._state.get("session_name") or "").strip()
        if name:
            return name
        return _format_header_date()

    def _paint_header_identity(self):
        """Draw the name or date, then the clock if the whole time fits (``header_fit``).

        The clock widget stays in the row when empty, as the spacer that keeps the
        icons against the right edge.
        """
        if not self.is_running or self._header_renaming():
            return
        button = self._header_name_btn
        clock = self._header_clock
        if button is None or clock is None:
            return
        label = self._header_label()
        width = int(self.size.width or 80)
        base = self._screen_stack[0]
        icons = [str(icon.label) for icon in base.query(".neo-hdr-btn") if icon.display]
        fixed = header_fixed_cells(header_badge_label(running_harness(self._engine)["label"]), icons)
        shown, shown_clock = header_fit(width - fixed, label, _format_header_time())
        # A custom Coder from ``hotfix launch --coder`` says which one is on screen.
        coder = os.environ.get("HOTFIX_CODER_NAME", "")
        painted = "%s [%s]" % (shown, coder) if coder else shown
        button.label = painted
        clock.update(shown_clock)
        # The Routines copy shows the same name and clock. Rename stays on the chat bar.
        for header in self._each_header():
            if header is self._chat_header():
                continue
            header.name_button().label = painted
            header.clock().update(shown_clock)

    def _begin_header_rename(self):
        """Swap the header label for an inline field."""
        button = self._header_name_btn
        field = self._header_rename
        button.display = False
        field.display = True
        field.value = str(self._state.get("session_name") or "")
        field.focus()

    def _cancel_header_rename(self):
        """Close the rename field and restore the label."""
        field = self._header_rename
        button = self._header_name_btn
        field.display = False
        button.display = True
        self._paint_header_identity()

    def _commit_header_rename(self, value):
        """Save the typed name. An empty value clears the name."""
        name = str(value or "").strip()[:60]
        if self._engine is not None and hasattr(self._engine, "set_name"):
            name = self._engine.set_name(name)
        self._state["session_name"] = name
        self._cancel_header_rename()

    def on_input_submitted(self, event):
        """Enter in the header rename field saves the name."""
        if getattr(event.input, "id", "") != "neo-header-rename":
            return
        event.stop()
        self._commit_header_rename(event.value)

    def _flash_header(self, text, seconds=1.5):
        """Show ``text`` in the header clock slot for ``seconds``, then resume the clock."""
        self._clock_flash_until = time.monotonic() + seconds
        if self._header_clock is not None:
            self._header_clock.update(text)
        self.set_timer(seconds + 0.05, self._tick_clock)

    def _preview_palette(self, name):
        """Paint a theme without saving it (setup and Settings highlight rows this way)."""
        self._settings["palette"] = name
        self._apply_settings()

    def _preview_language(self, lang_id):
        """Live-preview ``lang_id`` behind the onboarding dialog without persisting."""
        self._set_language(lang_id, persist=False)

    def _log(self, kind, msg):
        """Append a structured log entry."""
        self._logs.append({"time": local_hhmmss_cc(), "kind": kind, "message": msg})

    def get_default_screen(self):
        """Use ``NeoScreen`` so only conversation content can ever be highlighted."""
        return NeoScreen(id="_default")

    def reset_selection_everywhere(self):
        """Clear highlights and half-finished presses on every open screen.

        Called on every transition (a pop-up opening or closing, the window regaining
        focus) so no screen stays armed by a press whose release went elsewhere.
        """
        for screen in list(self._screen_stack):
            resetter = getattr(screen, "reset_selection_state", None)
            if callable(resetter):
                resetter()
            else:
                screen.clear_selection()
                screen._selecting = False
                screen._mouse_down_offset = None

    def push_screen(self, screen, *args, **kwargs):
        """Open a screen after resetting selection state on the ones beneath it."""
        self.reset_selection_everywhere()
        return super().push_screen(screen, *args, **kwargs)

    def pop_screen(self):
        """Close the top screen, then reset selection state on those that remain."""
        result = super().pop_screen()
        self.reset_selection_everywhere()
        return result

    def on_app_focus(self, _event):
        """The window regained focus: a release may have been lost while it was away."""
        self.reset_selection_everywhere()
        self._terminal_focused = True
        self._last_input_ts = time.monotonic()
        self._sync_ambient()

    def on_app_blur(self, _event):
        """The window lost focus: rest the ambient motion unless a turn is running."""
        self._terminal_focused = False
        self._sync_ambient()

    def _note_input(self, typed):
        """Record that the person is here, waking ambient motion if it was resting.

        A key, click, or paste proves the terminal has focus. A bare mouse move does
        not, because some terminals report hover over an unfocused window.
        """
        if typed:
            self._terminal_focused = True
        self._last_input_ts = time.monotonic()
        if not self.ambient_awake_now:
            self._sync_ambient()

    def _sync_ambient(self):
        """Recompute ``ambient_awake_now`` and pause or resume the animation clock."""
        idle_seconds = time.monotonic() - self._last_input_ts
        awake = ambient_awake(self._state.get("running"), self._terminal_focused, idle_seconds)
        if awake == self.ambient_awake_now:
            return
        self.ambient_awake_now = awake
        if self._anim_timer is None:
            return
        if self._needs_frames():
            self._anim_timer.resume()
        else:
            self._anim_timer.pause()

    async def on_event(self, event):
        """Record mouse input for diagnosis; end a selection when no button is held.

        A duplicate wheel notch is dropped here so every scrollable surface keeps
        the one-row minimum.
        """
        if not accept_wheel_event(self, event):
            return
        if isinstance(event, (events.Key, events.Paste, events.MouseDown)):
            self._note_input(typed=True)
        elif isinstance(event, events.MouseEvent):
            self._note_input(typed=False)
        if isinstance(event, events.MouseDown) and self._dictation_mouse_down(event):
            return
        if isinstance(event, events.MouseUp) and self._dictation_mouse_up(event):
            return
        if isinstance(event, events.MouseEvent) and not event.is_forwarded:
            self._input_recorder.note(event, type(self.screen).__name__)
            if isinstance(event, events.MouseMove) and event.button == 0 and getattr(self.screen, "_selecting", False):
                self.reset_selection_everywhere()
        await super().on_event(event)

    def note_stray_selection(self, widgets):
        """Log the recent input events when something outside content was selected."""
        names = ", ".join(type(w).__name__ + "#" + str(w.id) for w in widgets[:5])
        self._log("selection", "dropped selection of %s; recent input: %s" % (names, self._input_recorder.events()[-20:]))

    def _handle_exception(self, error):
        """Contain an unhandled widget, timer, or handler error instead of exiting.

        Textual routes every exception raised inside any widget's message loop, any
        timer callback, or any event handler to ``App._handle_exception``, whose stock
        behavior is to tear the whole app down and print a traceback. For a chat
        interface that turns one bad paint (a card that cannot render a line) into a
        lost session while the agent is mid-task. Here the error is written to View
        Logs with its full traceback, an error toast names it, and the app keeps
        running; only the widget that raised stops processing messages.

        The stock exit still applies when containment would hide a real problem:

        * Before the main screen is up (``_ui_ready`` is set in ``on_mount`` once the
          composer has focus), because a broken startup cannot show a usable screen
          anyway. First-run setup is pushed after that point, so a setup widget error
          is contained like any other.
        * Under headless runs (tests, ``--shot``), unless ``contain_ui_errors`` is set,
          so test suites keep failing loudly on any rendering exception.
        * After more than ``UI_ERROR_BURST`` errors inside ``UI_ERROR_WINDOW_S``
          seconds, because a crash loop (a timer raising every tick) would otherwise
          flood the screen with toasts and never stop.

        This override replaces a private Textual hook; ``test_ui_error_is_contained``
        pins the behavior so a Textual upgrade that renames the hook fails a test
        rather than silently restoring the crash.
        """
        contain = self.contain_ui_errors
        if contain is None:
            contain = not self.is_headless
        if not (contain and self._ui_ready):
            super()._handle_exception(error)
            return
        now = time.monotonic()
        recent = [stamp for stamp in self._ui_error_times if now - stamp < self.UI_ERROR_WINDOW_S]
        recent.append(now)
        self._ui_error_times = recent
        if len(recent) > self.UI_ERROR_BURST:
            super()._handle_exception(error)
            return
        trace = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        self._log("ui_error", trace)
        # Textual stops the raising widget's message loop for good, so it can never
        # repaint or prune itself. Hide it rather than leave a half-drawn card behind.
        culprit = self._widget_in_traceback(error)
        if culprit is not None:
            culprit.display = False
        summary = "%s: %s" % (type(error).__name__, error)
        self.notify(t("Error: %(detail)s", detail=summary[:200]), severity="error", timeout=8)

    def _widget_in_traceback(self, error):
        """Return the innermost non-App widget whose method appears in ``error``'s traceback.

        Walks the frames from the outermost call inward and keeps the last ``self``
        that is a Textual ``Widget`` other than a screen, which is the widget whose
        handler raised (for example the ``DiffCard`` in ``on_mount``). The app itself
        is never chosen because ``App`` is not a ``Widget`` subclass.
        Returns None when the error came from app-level code such as a timer callback.
        """
        culprit = None
        frame_tb = error.__traceback__
        while frame_tb is not None:
            owner = frame_tb.tb_frame.f_locals.get("self")
            if isinstance(owner, Widget) and not isinstance(owner, Screen):
                culprit = owner
            frame_tb = frame_tb.tb_next
        return culprit

    def _refresh_from_engine(self):
        """Sync ``self._state`` fields from ``self._engine.session``."""
        if self._engine is None or getattr(self._engine, "session", None) is None:
            return
        sess = self._engine.session
        cfg = getattr(sess, "config", None) or {}
        self._apply_current_model(self._engine_current_model())
        self._sync_model_ready()
        pinned = cfg.get("openrouter_provider") or cfg.get("provider_order") or ""
        if isinstance(pinned, (list, tuple)):
            pinned = ", ".join(str(x) for x in pinned if x)
        self._state["openrouter_provider"] = str(pinned or "")
        self._state["mode"] = canonical_mode(getattr(sess, "mode", None) or self._state.get("mode") or "coder")
        current = self._engine_current_model() or {}
        engine_state = None
        if hasattr(self._engine, "state"):
            try:
                engine_state = self._engine.state()
            except Exception:
                engine_state = None
        if isinstance(engine_state, dict) and "thinking_effective" in engine_state:
            current = dict(current)
            current["thinking_effective"] = engine_state.get("thinking_effective")
            current["thinking_levels"] = list(engine_state.get("thinking_levels") or [])
            current["thinking_reason"] = str(engine_state.get("thinking_reason") or "")
            if "certified" in engine_state:
                current["certified"] = bool(engine_state.get("certified"))
        view = thinking_view_for(current, cfg)
        self._state["thinking"] = view["thinking"]
        self._state["thinking_levels"] = list(view["levels"])
        self._state["thinking_reason"] = view["reason"]
        self._state["certified"] = bool(view["certified"])
        self._state["cwd"] = str(getattr(sess, "cwd", None) or ".")
        session_id = str(getattr(sess, "session_id", None) or "")
        # The edited-file list belongs to one chat. A harness switch or a rename keeps
        # the session id and so keeps the list; New Chat and History start it over.
        if session_id != self._state.get("session_id"):
            self._state["files"] = []
            # Staged chips belong to one chat. A harness switch or a rename keeps
            # the session id, so the chips stay. Older test stubs have no tray.
            if hasattr(self, "_attachments"):
                self._attachments = []
                self._attach_counter = 0
                self._send_after_reading = False
                self._turn_blocks = {}
                sync = getattr(self, "_sync_attach_tray", None)
                if callable(sync):
                    sync()
        self._state["session_id"] = session_id
        name = ""
        if hasattr(self._engine, "state"):
            try:
                name = str((self._engine.state() or {}).get("name") or "")
            except Exception:
                name = str(getattr(self._engine, "session_name", "") or "")
        self._state["session_name"] = name
        self._paint_header_identity()
        if hasattr(self._engine, "session_cost_known"):
            try:
                self._state["session_cost_known"] = bool(self._engine.session_cost_known())
            except Exception:
                pass
        elif hasattr(self._engine, "state"):
            try:
                engine_state = self._engine.state()
            except Exception:
                engine_state = None
            if isinstance(engine_state, dict) and "session_cost_known" in engine_state:
                self._state["session_cost_known"] = bool(engine_state.get("session_cost_known"))

    def _apply_settings(self):
        """Apply theme, rail visibility, density, and motion across all widgets."""
        pal_name = self._settings["palette"]
        pal = get_palette(pal_name)
        motion = self._settings["motion"]
        self.theme = "neov7-" + pal_name

        for header in self._each_header():
            header.paint_brand()

        for heat in self.query("#neo-heatline"):
            heat.configure(pal_name, motion)
        if self._settings["rail"] == "hidden":
            self.screen.add_class("rail-hidden")
        else:
            self.screen.remove_class("rail-hidden")

        for lane in self.query(LaneCard):
            lane._motion = motion
            lane.set_density(self._settings["density"], pal_name)
        for row in self.query(ToolRow):
            row._motion = motion
            row.refresh_spinner()
        for card in self.query(DiffCard):
            card.restyle(pal_name)
        for foot in self.query(TurnFooter):
            foot.restyle(pal_name)
        for frame in self.query(PipeFrame):
            if not isinstance(frame, LaneCard):
                frame.restyle(pal_name)
        for tb in self.query(ThoughtBlock):
            tb.restyle(pal_name)
        for group in self.query(WorkGroup):
            group.restyle(pal_name)
        for pulse in self.query(ThinkingPulse):
            pulse.configure(pal_name, motion)
        for link in self.query(StopLink):
            link.restyle(pal_name)
        self._sync_chips()
        self._sync_rail()
        self._paint_credit()
        self._sync_tooltips()

    # Credit variants, richest first. Each is shown whole or not at all: if "James
    # Rolfsen" does not fit, "Rolfsen" is dropped; if "James" does not fit, the whole
    # credit disappears. A clipped "by Ja" must never be painted.
    CREDIT_NAMES = ["James Rolfsen", "James"]

    def _paint_credit(self):
        """Fit the composer credit after the next layout pass (sizes are stale before it)."""
        if not self.is_running or not getattr(self, "_screen_stack", None):
            return
        self.call_after_refresh(self._fit_credit)

    def _credit_text(self, name):
        """Return the styled ``Made with <heart> by <name>`` credit."""
        pal = get_palette(self._settings["palette"])
        credit = Text(no_wrap=True)
        credit.append("Made with ", style=pal["faint"])
        credit.append(GLYPHS["heart"], style=pal["heat"][2])
        credit.append(" by ", style=pal["faint"])
        credit.append(name, style="underline " + pal["muted"])
        return credit

    def _chip_free_cells(self, row):
        """Cells left in the controls row after the three chips, from laid-out regions.

        The chips (mode, model, thinking) always show; the 1fr spacer absorbs slack; the
        session cost and the credit are optional trailing items fitted into what is left.
        """
        used = 0
        for child in row.children:
            if child.id in ("neo-controls-spacer", "neo-session-cost", "neo-credit-link"):
                continue
            margin = child.styles.margin
            used += int(child.outer_size.width) + margin.left + margin.right
        # Textual never shrinks a 1fr column below one cell, so the spacer always costs 1.
        spacer_floor = 1
        return int(row.content_region.width) - used - spacer_floor

    def _fit_session_cost(self, row, free):
        """Show the session cost only when it fits whole; return the cells still free."""
        known = bool(self._state.get("session_cost_known", True))
        for cost in self.query("#neo-session-cost"):
            if not known:
                cost.display = False
                continue
            padding = cost.styles.padding
            need = cell_len(str(cost.render())) + padding.left + padding.right
            fits = need <= free
            cost.display = fits
            if fits:
                free -= need
        return free

    def _credit_free_cells(self, row, credit_widget):
        """Cells left for the credit: chip slack minus session cost minus the credit's margins."""
        free = self._fit_session_cost(row, self._chip_free_cells(row))
        credit_margin = credit_widget.styles.margin
        return free - credit_margin.left - credit_margin.right

    def _fit_credit(self, names=None):
        """Show the richest credit variant that fits whole, then verify it after paint."""
        credits = list(self.query("#neo-credit-link"))
        rows = list(self.query("#neo-controls-inside"))
        if not credits or not rows:
            return
        credit_widget = credits[0]
        row = rows[0]
        if not row.content_region.width:
            return
        names = list(self.CREDIT_NAMES if names is None else names)
        free = self._credit_free_cells(row, credit_widget)
        chosen = None
        for name in names:
            if cell_len(self._credit_text(name).plain) <= free:
                chosen = name
                break
        if chosen is None:
            credit_widget.update("")
            credit_widget.display = False
            return
        text = self._credit_text(chosen)
        credit_widget.styles.width = cell_len(text.plain)
        credit_widget.update(text)
        credit_widget.display = True
        remaining = names[names.index(chosen) + 1:]
        self.call_after_refresh(lambda: self._verify_credit(chosen, remaining))

    def _verify_credit(self, name, fallbacks):
        """After paint: if the credit was clipped anyway, step down to the next variant."""
        credits = list(self.query("#neo-credit-link"))
        rows = list(self.query("#neo-controls-inside"))
        if not credits or not rows or not credits[0].display:
            return
        credit_widget = credits[0]
        need = cell_len(self._credit_text(name).plain)
        region = credit_widget.region
        clipped = region.width < need or region.right > rows[0].content_region.right
        if not clipped:
            return
        if fallbacks:
            self._fit_credit(fallbacks)
            return
        credit_widget.update("")
        credit_widget.display = False

    def _mode_label(self, mode_id):
        """Return the display label for a mode ID, without the READ ONLY / PLAN ONLY badge.

        The guard itself is unchanged. The mode picker still explains it in the Promise
        column; the chip and the picker row just show the mode name.
        """
        cid = canonical_mode(mode_id)
        for m in MODES:
            if m["id"] == cid:
                return m["label"]
        return cid.capitalize()

    def _sync_chips(self):
        """Refresh mode, model, thinking, and inline session cost labels inside the composer."""
        mode_id = canonical_mode(self._state["mode"])
        for btn in self.query("#neo-mode-btn"):
            btn.label = self._mode_label(mode_id) + " " + GLYPHS["caret"]
            # Exactly one -mode-<id> class is set; neo.tcss paints the chip in that color.
            for known in MODES:
                btn.set_class(known["id"] == mode_id, "-mode-" + known["id"])
        for btn in self.query("#neo-model-btn"):
            btn.label = model_chip_label(self._state) + " " + GLYPHS["caret"]
            prov = str(self._state.get("provider") or "openrouter")
            btn.tooltip = "%s / %s" % (prov, self._state["model"])
        for btn in self.query("#neo-think-btn"):
            btn.label = think_chip_label(self._state) + " " + GLYPHS["caret"]
        known = bool(self._state.get("session_cost_known", True))
        for sc in self.query("#neo-session-cost"):
            if known:
                sc.update(t("Session: %(amount)s", amount="$%.4f" % float(self._state["cost_total"])))
                sc.display = True
            else:
                sc.update("")
                sc.display = False
        for wf in self.query(WelcomeForge):
            wf.refresh_status(
                cwd=self._state.get("cwd"),
                model=model_chip_label(self._state),
                mode=self._state.get("mode"),
                palette_name=self._settings["palette"],
                motion=self._settings["motion"],
            )
        self._paint_credit()

    def _sync_tooltips(self):
        """Give each top-bar control its hover card in the active language.

        The top bar lives on the base screen, so it is looked up there. ``self.query``
        would search whatever pop-up is open and miss it.
        """
        stack = getattr(self, "_screen_stack", None)
        if not stack:
            return
        from hotfix_coder.neo_v7.tokens import key_text

        for widget_id, entry in HEADER_TOOLTIPS.items():
            painted = dict(entry)
            action_id = str(entry.get("action") or "")
            if action_id:
                painted["keys"] = key_text(action_id, self._keymap)
            for header in self._each_header():
                for widget in header.query("#" + widget_id):
                    widget.tooltip = header_tooltip(painted)

    def _sync_rail(self):
        """Refresh the left rail, and the Review icon beside it, from ``self._state``."""
        for rail in self.query(NeoRail):
            rail.refresh_from_state(
                self._state, self._settings["palette"], self._settings["motion"]
            )
        self._sync_review_icon()

    def _sync_review_icon(self):
        """Dim the Review icon until this chat has an edited file to show.

        The top bar lives on the base screen, so it is looked up there even while a
        pop-up is open.
        """
        stack = getattr(self, "_screen_stack", None)
        if not stack:
            return
        for header in self._each_header():
            for button in header.query("#neo-review-btn"):
                button.set_class(not self._state["files"], "idle")

    def _note_file_change(self, path, added, removed, lines, replaced=False, track_turn=True):
        """Merge one file change into ``self._state["files"]`` for Review Changes."""
        self._state["files"] = merge_file_change(
            self._state.get("files") or [],
            path,
            added,
            removed,
            lines,
            replaced=replaced,
        )
        paths = getattr(self, "_turn_file_paths", None)
        if track_turn and paths is not None and path and path not in paths:
            paths.append(path)
        self._sync_rail()

    def _rebuild_review_files(self):
        """Fill Review Changes from the resumed chat's event log, then from segments.

        History used to leave the list empty, so Review said nothing had changed.
        The event log has every edit and write. When the harness has no log, the
        segments already on screen still fill what they can.
        """
        self._state["files"] = []
        filled = self._review_files_from_log()
        if not filled:
            self._review_files_from_segments()
        self._sync_rail()

    def _review_files_from_log(self):
        """Replay edit and write tool ends from ``engine.log_events``. Return True when any landed."""
        reader = getattr(self._engine, "log_events", None)
        if not callable(reader):
            return False
        try:
            events = list(reader() or [])
        except Exception:
            return False
        from hotfix_coder.rich_repl import edit_diff_lines, interface_tool

        pending = {}
        landed = False
        for event in events:
            etype = str(event.get("type") or "")
            tcid = str(event.get("toolCallId") or "")
            if etype == "tool_execution_start" and tcid:
                pending[tcid] = event
                continue
            if etype != "tool_execution_end" or event.get("isError"):
                continue
            start = pending.get(tcid) or event
            name, args = interface_tool(str(start.get("toolName") or event.get("toolName") or ""), start.get("args") or event.get("args"))
            if name not in ("edit", "write") or not isinstance(args, dict):
                continue
            path = str(args.get("path") or "")
            if not path:
                continue
            if name == "edit":
                diff_lines = list(edit_diff_lines(args))
                lines = [text for _kind, text in diff_lines]
                added = sum(1 for kind, _text in diff_lines if kind == "add")
                removed = sum(1 for kind, _text in diff_lines if kind == "remove")
                self._note_file_change(path, added, removed, lines, replaced=False, track_turn=False)
            else:
                content = str(args.get("content") or "")
                lines = write_review_lines(content)
                self._note_file_change(path, len(content.splitlines()), 0, lines, replaced=True, track_turn=False)
            landed = True
        return landed

    def _review_files_from_segments(self):
        """Fill Review Changes from diff and code segments already recorded."""
        for segment in self._segments:
            kind = segment.get("kind")
            data = segment.get("data") or {}
            if kind == "diff":
                path = str(data.get("path") or "")
                if path:
                    self._note_file_change(
                        path,
                        data.get("added") or 0,
                        data.get("removed") or 0,
                        list(data.get("lines") or []),
                        replaced=False,
                        track_turn=False,
                    )
            elif kind == "code":
                path = str(data.get("path") or data.get("title") or "")
                text = str(data.get("text") or "")
                if path and text:
                    self._note_file_change(
                        path,
                        len(text.splitlines()),
                        0,
                        write_review_lines(text),
                        replaced=True,
                        track_turn=False,
                    )

    def _sync_responsive(self):
        """Mark the screen narrow below 120 columns so the panel can shrink.

        The panel stays in the layout at every width. Below 120 columns it
        narrows from 32 cells to 26. Open or closed is ``self._settings["rail"]``.
        """
        width = int(self.size.width or 120)
        if width < 120:
            self.screen.add_class("narrow")
        else:
            self.screen.remove_class("narrow")

    def on_resize(self):
        """Update responsive rail and measured credit layout when terminal width changes."""
        self._sync_responsive()
        self._sync_header_icons()
        self._paint_credit()
        self._paint_header_identity()

    def _on_follow_change(self, follow):
        """Show the Jump to latest pill exactly when the transcript stops following."""
        for btn in self.query("#neo-jump-latest"):
            if follow:
                btn.remove_class("shown")
            else:
                btn.add_class("shown")

    def _stage(self):
        """Return the ``TranscriptScroll`` stage, or None before compose."""
        if self._stage_widget is not None:
            return self._stage_widget
        stages = list(self.query("#neo-stage"))
        return stages[0] if stages else None

    def _scroll_bottom(self):
        """Keep the newest content visible while the transcript is following."""
        stage = self._stage()
        if stage is not None:
            stage.follow_tail()

    def _resume_follow(self):
        """Re-arm following and jump to the end (submit, Jump to latest, End key)."""
        stage = self._stage()
        if stage is not None:
            stage.resume_follow()

    # ---- transcript window -------------------------------------------------
    # A long conversation keeps one contiguous band of turns built around the
    # reader and stands in for the rest with two spacers (see ``window.py``).
    # Nothing here runs inside a scroll call: the stage's scroll watcher only
    # asks for a slice, and a slice does one round of work after input is done.

    # One slice gets at most this many threshold steps before it yields, so a
    # keypress or a paint is never held up by a long band adjustment.
    WINDOW_STEPS_PER_SLICE = 8

    def _window_enabled(self):
        """Return True when the band window should run: setting on and a usable buffer."""
        if not self._settings.get("transcript_window", True):
            return False
        return self._window_buffer() > 0

    def _window_buffer(self):
        """Return the band size in transcript lines, or 0 when the setting is unusable."""
        try:
            return max(int(self._settings.get("transcript_buffer_lines") or 0), 0)
        except (TypeError, ValueError):
            return 0

    def _built_turns(self):
        """Return every turn id that still has widgets, in transcript order.

        A far-released turn keeps its id (its segments are still in the model) but has
        no widgets, so it is not built and must not re-enter the band.
        """
        return sorted(
            tid
            for tid in self._turn_widgets.keys()
            if tid not in self._released_turns
        )

    def _all_turns(self):
        """Return every turn id the model still has, built or far-released."""
        return sorted(self._turn_widgets.keys())

    def _measure_turn(self, tid):
        """Return the laid-out height of a turn, its margins included.

        A hidden turn lays out at zero, so callers that need a released turn's
        height read the recorded value from ``_turn_heights`` instead.
        """
        total = 0
        for widget in self._turn_widgets.get(tid) or []:
            if not widget.display:
                continue
            margin = widget.styles.margin
            total += widget.outer_size.height + margin.top + margin.bottom
        return total

    def _set_turn_built(self, tid, built):
        """Show or hide every widget of a turn. The widgets themselves are kept."""
        for widget in self._turn_widgets.get(tid) or []:
            widget.display = bool(built)

    def _turn_is_protected(self, tid):
        """Return True when releasing ``tid`` would lose state the reader is using.

        The running turn, any turn while a selection is live, and a turn whose card
        is still awaiting an answer are never released. A released card would take
        its pending question off screen with it. Protection applies only while a run
        is in flight: once the turn is finished, its content is ordinary transcript.
        """
        if self._selected_text:
            return True
        if self._state.get("running") and self._active_turn_id and tid == self._active_turn_id:
            return True
        for widget in self._turn_widgets.get(tid) or []:
            if isinstance(widget, (QuestionCard, ModeSwitchCard, RoutineCard)):
                if any(not button.disabled for button in widget.query(Button)):
                    return True
        return False

    def _turns_with_footer(self):
        """Return the set of turn ids that have a recorded footer segment.

        Built once per slice. ``_turn_is_settled`` is asked about every turn in the
        band on every slice, so scanning the whole segment list per turn would make a
        slice quadratic in conversation length.
        """
        turns = set()
        for segment in self._segments:
            if segment.get("kind") == "footer":
                turns.add(int(segment.get("turn") or 0))
        return turns

    def _turn_is_settled(self, tid, footed=None):
        """Return True when ``tid`` has finished and its reply is fully laid out.

        A turn is only ever released after its footer exists and its prose has split
        into block widgets. Releasing a turn mid-stream would record the height of a
        half-written reply, and the spacer standing in for it would then be wrong for
        the rest of the session, which is the one thing the scrollbar must never do.

        ``footed`` is the result of ``_turns_with_footer`` when a caller already has it;
        passing it keeps a whole-band check linear instead of quadratic.
        """
        if self._state.get("running") and self._active_turn_id and tid == self._active_turn_id:
            return False
        if footed is None:
            footed = self._turns_with_footer()
        if int(tid) not in footed:
            return False
        for widget in self._turn_widgets.get(tid) or []:
            bodies = [widget] if isinstance(widget, ProseBlock) else []
            if isinstance(widget, TurnPipe):
                bodies.extend(widget.query(ProseBlock))
            for body in bodies:
                if not body.is_settled():
                    return False
        return True

    def _fill_missing_heights(self, band, footed=None):
        """Record heights for settled turns that have none yet.

        A missing height means the turn has never been released, so nothing depends on
        the value. Existing records are left alone: overwriting them from a layout that
        is still settling (a block split in flight) is what would leave a spacer wrong.
        """
        if footed is None:
            footed = self._turns_with_footer()
        for tid in band:
            if self._turn_heights.get(tid):
                continue
            if not self._turn_is_settled(tid, footed):
                continue
            height = self._measure_turn(tid)
            if height > 0:
                self._turn_heights[tid] = height

    def _remeasure_turns(self, band, footed=None):
        """Overwrite the recorded height of every settled, built turn in ``band``.

        Used after a restore: a restored turn lays out at its real height, which can
        differ from the height recorded before it was released (a resize, a reflow), and
        that difference is exactly what the correction pass has to absorb.
        """
        if footed is None:
            footed = self._turns_with_footer()
        for tid in band:
            if not self._turn_is_settled(tid, footed):
                continue
            height = self._measure_turn(tid)
            if height > 0:
                self._turn_heights[tid] = height

    def _band_sums(self, turns, band):
        """Return ``(above, below)``: recorded heights of released turns on each side."""
        if not band:
            return 0, 0
        above = sum(self._turn_heights.get(tid, 0) for tid in turns if tid < band[0])
        below = sum(self._turn_heights.get(tid, 0) for tid in turns if tid > band[-1])
        return above, below

    def _reset_window_state(self):
        """Forget the band: a new session, a rewind, or a restored history starts whole."""
        self._band = []
        self._turn_heights = {}
        self._released_turns = set()
        self._window_slice_scheduled = False

    def schedule_transcript_window(self):
        """Ask for one window slice after the current input is handled."""
        if self._window_slice_scheduled or not self._window_enabled():
            return
        self._window_slice_scheduled = True
        self.call_after_refresh(self._run_window_slice)

    def _run_window_slice(self):
        """Run the scheduled slice and clear the pending flag first."""
        self._window_slice_scheduled = False
        self.sync_transcript_window()

    def sync_transcript_window(self):
        """Adjust the built band once: cover the viewport, then build or release by margin.

        This is the only place the band changes. It is called from the stage's scroll
        watcher (through ``schedule_transcript_window``), after a turn ends, and after
        a restore, so a scroll step itself never pays for window work.
        """
        stage = self._stage()
        if stage is None or not self._window_enabled():
            return
        if not self.is_running:
            # A slice can be scheduled just as the app unmounts; the widgets are gone.
            return
        turns = self._all_turns()
        if not turns:
            return
        built = self._built_turns()
        if not self._band:
            self._band = list(built or turns)
        # Undo and new sessions drop turns; the band must stay contiguous over the
        # turns that still exist and are still built.
        self._band = [tid for tid in self._band if tid in built]
        if not self._band:
            self._band = list(built or turns)
        footed = self._turns_with_footer()
        self._fill_missing_heights(self._band, footed)
        anchor = self._window_anchor(stage, turns)
        changed = self._cover_viewport(stage, turns)
        changed = self._band_thresholds(stage, turns, footed) or changed
        above, below = self._band_sums(turns, self._band)
        stage.set_band_rows(above, below)
        self._window_syncs += 1
        if changed:
            # Heights can differ from the recorded ones on a restore (a resize, a
            # reflow), so measure after the layout that this slice caused and put the
            # same row back under the reader.
            self.call_after_refresh(lambda: self._settle_window(stage, anchor))

    def _window_anchor(self, stage, turns):
        """Return ``(turn_id, delta)`` for the row at the top of the viewport, or None.

        ``delta`` is how far into that turn the viewport starts. Rebuilding the band
        changes how much content sits above the viewport, so the settle pass puts the
        anchor's start back at ``scroll_y - delta`` to keep the reader's row still.
        """
        above, _below = self._band_sums(turns, self._band)
        offsets = turn_offsets(self._band, self._turn_heights, above)
        scroll_y = int(stage.scroll_y) - stage.crown_rows()
        fallback = None
        for tid in self._band:
            start, end = offsets[tid]
            if start <= scroll_y < end:
                return tid, scroll_y - start
            if start <= scroll_y:
                fallback = (tid, scroll_y - start)
        return fallback

    def _cover_viewport(self, stage, turns):
        """Restore turns until neither spacer overlaps the visible rows.

        A spacer in view means the reader is looking at rows that stand in for real
        turns. Restoring them is the only acceptable answer, and it must happen before
        any threshold work, or a fast scroll would leave a blank band on screen.
        """
        changed = False
        viewport = max(int(stage.size.height or 0), 1)
        for _ in range(len(turns)):
            above, below = self._band_sums(turns, self._band)
            scroll_y = int(stage.scroll_y) - stage.crown_rows()
            if scroll_y < above and self._band[0] > turns[0]:
                self._restore_turn(self._band[0] - 1, at_top=True)
                changed = True
                continue
            band_bottom = above + sum(self._turn_heights.get(tid, 0) for tid in self._band)
            if scroll_y + viewport > band_bottom and self._band[-1] < turns[-1]:
                self._restore_turn(self._band[-1] + 1, at_top=False)
                changed = True
                continue
            break
        return changed

    def _band_thresholds(self, stage, turns, footed=None):
        """Build toward the reader and release far behind, one turn per step.

        The band settles between half a buffer and one and a half buffers of built
        content on each side. Returns True when anything moved.
        """
        buffer_lines = self._window_buffer()
        viewport = max(int(stage.size.height or 0), 1)
        if footed is None:
            footed = self._turns_with_footer()
        changed = False
        for _ in range(self.WINDOW_STEPS_PER_SLICE):
            above, below = self._band_sums(turns, self._band)
            offsets = turn_offsets(self._band, self._turn_heights, above)
            built_above, built_below = built_margins(offsets, stage.scroll_y - stage.crown_rows(), viewport)
            action = next_action(
                built_above,
                built_below,
                buffer_lines,
                release_above_height=self._turn_heights.get(self._band[0], 0),
                release_below_height=self._turn_heights.get(self._band[-1], 0),
                can_restore_above=self._band[0] > turns[0],
                can_restore_below=self._band[-1] < turns[-1],
                can_release_above=len(self._band) > 1
                and self._turn_is_settled(self._band[0], footed)
                and not self._turn_is_protected(self._band[0]),
                can_release_below=len(self._band) > 1
                and self._turn_is_settled(self._band[-1], footed)
                and not self._turn_is_protected(self._band[-1]),
            )
            if action == "restore_above":
                self._restore_turn(self._band[0] - 1, at_top=True)
            elif action == "restore_below":
                self._restore_turn(self._band[-1] + 1, at_top=False)
            elif action == "release_above":
                self._release_turn(self._band[0], at_top=True, margin=built_above)
            elif action == "release_below":
                self._release_turn(self._band[-1], at_top=False, margin=built_below)
            else:
                break
            changed = True
        return changed

    def _restore_turn(self, tid, at_top):
        """Show a released turn again and put it back at that end of the band."""
        if tid in self._released_turns:
            self._rebuild_turn(tid, at_top)
        else:
            self._set_turn_built(tid, True)
        if at_top:
            self._band.insert(0, tid)
        else:
            self._band.append(tid)

    def _release_turn(self, tid, at_top, margin=0):
        """Record a turn's height, then release it and drop it from that end of the band.

        Two tiers, both driven by the same band. Near the reader a release only hides
        the widgets, so a restore is a flag flip and nothing can replay the etch. Past
        the far threshold (four buffers) the widgets are removed and the turn is
        rebuilt from the model on the way back, which is what keeps memory flat on a
        conversation with thousands of turns.
        """
        height = self._turn_heights.get(tid, 0) or self._measure_turn(tid)
        if height <= 0:
            # A zero-height turn cannot be stood in for; hiding it would only cost
            # the reader a row without buying any memory back.
            return
        self._turn_heights[tid] = height
        if margin > self._window_buffer() * 4:
            self._drop_turn_widgets(tid)
        else:
            self._set_turn_built(tid, False)
        if at_top:
            self._band.pop(0)
        else:
            self._band.pop()

    def _drop_turn_widgets(self, tid):
        """Remove a turn's widgets outright and remember that it needs rebuilding."""
        for widget in self._turn_widgets.get(tid) or []:
            if widget.parent is not None:
                widget.remove()
        self._turn_widgets[tid] = []
        self._released_turns.add(tid)

    def _rebuild_turn(self, tid, at_top):
        """Build a far-released turn from the model and mount it in transcript order.

        The rebuilt widgets are settled: no typing reveal and no etch. Fold state comes
        from each segment's ``expanded`` flag, so a lane the person had opened comes
        back open.
        """
        stage = self._stage()
        if stage is None:
            return
        built = self._widgets_for_turn(tid)
        self._turn_widgets[tid] = []
        self._released_turns.discard(tid)
        anchor = self._mount_anchor(stage, tid, at_top)
        for widget in built:
            # A turn that was released near the reader still has its widgets, and those
            # were hidden rather than removed. A rebuilt turn always comes back shown.
            widget.display = True
            if anchor is not None:
                stage.mount(widget, before=anchor)
            else:
                stage.mount_entry(widget)
            self._turn_widgets[tid].append(widget)

    def _mount_anchor(self, stage, tid, at_top):
        """Return the widget a rebuilt turn should mount before, or None to append.

        The stage keeps its children in transcript order with the two band spacers
        around the band. A turn restored at the top mounts before its next neighbour
        so it lands above the band; a turn restored at the bottom mounts before the
        lower spacer so it lands at the tail.
        """
        if at_top:
            later = [other for other in self._band if other > tid]
            if later:
                widgets = self._turn_widgets.get(min(later)) or []
                if widgets:
                    return widgets[0]
        if stage.band_below.parent is stage:
            return stage.band_below
        return None

    def _widgets_for_turn(self, turn_id):
        """Build the stage widgets for ``turn_id`` from the model.

        Used by the far tier of the window, where a released turn's widgets are gone
        and the turn has to come back from ``self._segments``. Rebuilt widgets are
        settled: no typing reveal and no etch. Fold state comes from each segment's
        ``expanded`` flag, so a lane or diff the person had opened comes back open.

        The order matches a live turn: a user card first, then one ``TurnPipe`` holding
        the tools, lanes, cards, and prose, closed with the recorded footer.
        """
        tid = int(turn_id or 0)
        pal = self._settings["palette"]
        den = self._settings["density"]
        mot = self._settings["motion"]
        widgets = []
        pipe = None
        groups = {}
        lanes = {}
        footer = None
        chips = None
        chips_id = None
        # Split replies are several prose segments that share one ``run``, so only the
        # first of them builds a block. This remembers the run just built.
        prose_run_built = None
        open_work = None
        finished = False
        for segment in self._segments:
            if int(segment.get("turn") or 0) == tid and segment.get("kind") in ("prose", "footer"):
                finished = True
                break

        def ensure_pipe():
            """Return this turn's pipe, creating it on first use."""
            nonlocal pipe
            if pipe is None:
                pipe = TurnPipe(turn_id=tid, palette_name=pal)
                widgets.append(pipe)
            return pipe

        def close_work():
            """End the open rebuilt stretch and fold it when the turn already replied."""
            nonlocal open_work
            if open_work is None:
                return
            # Rebuild happens before mount, so fold by flag rather than auto_collapse,
            # which would try to talk to the app.
            if finished and not open_work._user_set:
                open_work._expanded = False
            open_work = None

        def ensure_work(segment=None):
            """Return the rebuilt work stretch, creating it on first use."""
            nonlocal open_work
            if open_work is None:
                expanded = True
                user_set = False
                if segment is not None:
                    expanded = bool(segment.get("expanded"))
                    user_set = bool((segment.get("data") or {}).get("user_set"))
                elif finished:
                    expanded = False
                open_work = WorkGroup(palette_name=pal, turn_id=tid, expanded=expanded)
                if segment is not None:
                    open_work.segment_id = segment["id"]
                    open_work.set_expanded(expanded, user_set=user_set)
                ensure_pipe().mount_block(open_work)
            return open_work

        for segment in self._segments:
            if int(segment.get("turn") or 0) != tid:
                continue
            kind = segment.get("kind")
            data = segment.get("data") or {}
            if kind != "work" and not is_work_member(segment):
                close_work()
            if kind == "user":
                user = UserMessage(
                    data.get("text") or "",
                    turn_id=tid,
                    stamp=data.get("stamp") or "",
                    allow_undo=not str(data.get("text") or "").startswith("Selected:"),
                    attachments=data.get("attachments") or [],
                )
                user.segment_id = segment["id"]
                user._expanded = bool((segment.get("data") or {}).get("collapse_open"))
                widgets.append(user)
            elif kind == "work":
                close_work()
                ensure_work(segment)
            elif kind == "thought":
                block = ThoughtBlock(
                    role=data.get("role") or "strategist",
                    hop=int(data.get("hop") or 0),
                    palette_name=pal,
                    turn_id=tid,
                )
                block.segment_id = segment["id"]
                block.append_delta(str(data.get("text") or ""))
                host = lanes.get(data.get("agent_id"))
                if host is not None:
                    host.mount_child(block)
                elif int(data.get("hop") or 0) == 0:
                    ensure_work().add_row(block, work_row_from_segment(segment))
                else:
                    ensure_pipe().mount_block(block)
                if segment.get("expanded"):
                    block._collapsed = False
            elif kind == "prose":
                # A split reply is several prose segments sharing one ``run``. Only the
                # first one builds a block; the rest are that block's Markdown pieces,
                # which ``restore_finished`` renders from the run text.
                run = str(data.get("run") or data.get("text") or "")
                if run and run == prose_run_built:
                    continue
                body = ProseBlock(turn_id=tid)
                body.segment_id = segment["id"]
                body._collapse_expanded = bool((segment.get("data") or {}).get("collapse_open"))
                body.restore_finished(run)
                close_work()
                ensure_pipe().mount_block(body)
                prose_run_built = run
            elif kind == "tool":
                row = ToolRow(
                    data.get("id") or data.get("name") or "tool",
                    data.get("name") or "tool",
                    data.get("detail") or "",
                    palette_name=pal,
                    motion=mot,
                )
                row.segment_id = segment["id"]
                row.finish(data.get("summary") or "", ok=bool(data.get("ok", True)))
                if data.get("spill"):
                    row.attach_spill(data.get("spill"))
                ensure_work().add_row(row, work_row_from_segment(segment))
            elif kind == "group":
                group = DelegationGroup(data.get("id"), label=data.get("label") or "", palette_name=pal, turn_id=tid)
                group.segment_id = segment["id"]
                groups[data.get("id")] = group
                ensure_pipe().mount_block(group)
            elif kind == "lane":
                lane = LaneCard(
                    data.get("id"),
                    data.get("role"),
                    data.get("label"),
                    palette_name=pal,
                    density=den,
                    motion=mot,
                    turn_id=tid,
                    pending=bool(data.get("pending")),
                )
                lane.segment_id = segment["id"]
                lanes[data.get("id")] = lane
                parent = lanes.get(data.get("parent"))
                group = groups.get(data.get("group"))
                if parent is not None:
                    parent.mount_child(lane)
                elif group is not None:
                    group.add_lane(lane)
                    clones = group.lanes and all(
                        str(getattr(item, "role", "") or "").lower() == "clone" for item in group.lanes
                    )
                    if clones and len(group.lanes) == 1:
                        group.add_class("-solo")
                    elif len(group.lanes) > 1:
                        group.remove_class("-solo")
                else:
                    ensure_pipe().mount_block(lane)
                for step in data.get("steps") or []:
                    lane.add_step(step)
            elif kind == "lane_text":
                lane = lanes.get(data.get("agent_id"))
                if lane is not None:
                    lane.append_text(data.get("text") or "")
            elif kind == "code":
                card = CodeBlockCard(data.get("lang") or "text", data.get("text") or "", turn_id=tid)
                card.segment_id = segment["id"]
                ensure_pipe().mount_block(card)
                # Window remounts must not merge again: files are already filled live
                # or by ``_rebuild_review_files``. An empty list means History left it blank.
                if not self._state.get("files"):
                    path = str(data.get("path") or data.get("title") or "")
                    text = str(data.get("text") or "")
                    if path and text:
                        self._note_file_change(
                            path,
                            len(text.splitlines()),
                            0,
                            write_review_lines(text),
                            replaced=True,
                            track_turn=False,
                        )
            elif kind == "diff":
                card = DiffCard(
                    data.get("path"),
                    data.get("added") or 0,
                    data.get("removed") or 0,
                    list(data.get("lines") or []),
                    palette_name=pal,
                    turn_id=tid,
                )
                card.segment_id = segment["id"]
                if segment.get("expanded"):
                    card._expanded = True
                ensure_pipe().mount_block(card)
                if not self._state.get("files"):
                    path = str(data.get("path") or "")
                    if path:
                        self._note_file_change(
                            path,
                            data.get("added") or 0,
                            data.get("removed") or 0,
                            list(data.get("lines") or []),
                            replaced=False,
                            track_turn=False,
                        )
            elif kind == "notice":
                if data.get("hidden"):
                    continue
                notice = NoticeLine(data.get("text") or "")
                notice.segment_id = segment["id"]
                ensure_pipe().mount_block(notice)
            elif kind == "artifact":
                card = ArtifactCard(data.get("title"), data.get("content"), turn_id=tid)
                card.segment_id = segment["id"]
                ensure_pipe().mount_block(card)
            elif kind == "plan":
                card = PlanCard(data.get("path"), data.get("markdown"), palette_name=pal, turn_id=tid)
                card.segment_id = segment["id"]
                ensure_pipe().mount_block(card)
            elif kind == "steer":
                card = SteerCard(data.get("text") or "", turn_id=tid)
                card.segment_id = segment["id"]
                ensure_pipe().mount_block(card)
            elif kind == "question":
                options = data.get("choices") or data.get("options") or []
                secret = data.get("kind") == "secret_input"
                prompt = data.get("prompt")
                if secret:
                    prompt = secret_card_prompt(data.get("secret_name"), prompt)
                card = QuestionCard(
                    prompt,
                    options,
                    lambda ans, rid=data.get("request_id"), hidden=secret: self._on_question_answered(ans, rid, secret=hidden),
                    turn_id=tid,
                    answer_with_id=(data.get("kind") == "plan_approval"),
                    secret=secret,
                    secret_name=data.get("secret_name") or "",
                )
                card.segment_id = segment["id"]
                ensure_pipe().mount_block(card)
            elif kind == "mode_switch":
                choices = data.get("choices") or []
                switch_label = t("Switch")
                stay_label = t("Stay")
                if len(choices) >= 2:
                    switch_label = str(choices[0].get("label") or switch_label)
                    stay_label = str(choices[1].get("label") or stay_label)
                card = ModeSwitchCard(
                    data.get("prompt"),
                    switch_label,
                    stay_label,
                    lambda ans, rid=data.get("request_id"): self._on_question_answered(ans, rid),
                    turn_id=tid,
                )
                card.segment_id = segment["id"]
                ensure_pipe().mount_block(card)
            elif kind == "footer":
                footer = data
            elif kind == "next_steps":
                chips = data.get("steps") or []
                chips_id = segment["id"]
        close_work()
        if pipe is not None:
            for lane in lanes.values():
                if not lane.closed and (lane.summary or footer is not None):
                    recorded = None
                    for segment in self._segments:
                        if segment.get("kind") == "lane" and (segment.get("data") or {}).get("id") == lane.lane_id:
                            recorded = segment
                            break
                    data = (recorded or {}).get("data") or {}
                    lane.finish_lane(
                        summary=data.get("summary") or "done",
                        duration=data.get("duration"),
                        actions=data.get("actions"),
                        ok=bool(data.get("ok", True)),
                    )
                    if recorded is not None and recorded.get("expanded"):
                        lane.set_folded(False)
            for group in groups.values():
                group.finish_group()
            if isinstance(footer, dict):
                tail = TurnFooter(
                    checkpoint_id=footer.get("checkpoint_id") or "",
                    files=footer.get("files") or [],
                    status=footer.get("status") or "Done",
                    duration=int(footer.get("duration") or 0),
                    turn_cost=float(footer.get("turn_cost") or 0.0),
                    session_cost=float(footer.get("session_cost") or 0.0),
                    trace_id=footer.get("trace_id") or "",
                    ok=bool(footer.get("ok", True)),
                    palette_name=pal,
                    turn_id=tid,
                    allow_fork=self._engine is not None and hasattr(self._engine, "fork"),
                    turn_cost_known=bool(footer.get("turn_cost_known", True)),
                    session_cost_known=bool(footer.get("session_cost_known", True)),
                )
                self._close_turn_pipe(
                    pipe,
                    tail,
                    footer.get("files") or [],
                    footer.get("status") or "Done",
                    bool(footer.get("ok", True)),
                )
            else:
                pipe.close_turn("Done", ok=True)
        if chips:
            row = NextStepChips(chips, self._pick_next_step, turn_id=tid)
            if chips_id:
                row.segment_id = chips_id
            widgets.append(row)
        return widgets

    def _settle_window(self, stage, anchor):
        """Measure the band after a slice, restate the spacers, and keep the reader's row.

        A restored turn lays out at its real height, which can differ from the height
        recorded before it was released (a resize, or a translation reflow). The
        spacers are restated from the measured heights, and the scroll position is
        moved by exactly the difference so the row under the reader does not jump.
        """
        turns = self._all_turns()
        if not turns:
            return
        self._band = [tid for tid in self._band if tid in self._turn_widgets]
        if not self._band:
            self._band = list(self._built_turns() or turns)
        self._remeasure_turns(self._band)
        above, below = self._band_sums(turns, self._band)
        stage.set_band_rows(above, below)
        if anchor is None:
            return
        anchor_tid, delta = anchor
        if anchor_tid not in self._band:
            return
        offsets = turn_offsets(self._band, self._turn_heights, above)
        start, _end = offsets[anchor_tid]
        target = max(start + delta + stage.crown_rows(), 0)
        if round(stage.scroll_y) != round(target):
            stage.scroll_to(y=target, animate=False)

    def _ensure_live_row(self):
        """Return the running turn's ``TurnLiveRow``, mounting it as the pipe's live row if needed.

        The row is the turn pipe's last line for the whole turn: tools, lanes, thoughts,
        and prose mount above it, so "still working" and Stop always read at the bottom
        of the activity instead of being stranded under the user's message.
        """
        row = self._live_row
        pipe = self._ensure_turn_pipe(turn_id=self._active_turn_id)
        if row is not None and self._live_pipe is pipe:
            return row
        self._clear_live_row()
        row = TurnLiveRow(palette_name=self._settings["palette"])
        pipe.set_live_row(row)
        self._live_row = row
        self._live_pipe = pipe
        return row

    def _clear_live_row(self):
        """Remove the turn's live row (turn end, Undo, new session)."""
        self._hide_thinking_pulse()
        pipe = self._live_pipe
        self._live_row = None
        self._live_pipe = None
        if pipe is not None:
            pipe.clear_live_row()

    def _show_thinking_pulse(self):
        """Show the evolving-hash ``ThinkingPulse`` in the running turn's live row."""
        if self._thinking_pulse is not None or not self._state.get("running"):
            return
        # After Stop the row says "Stopping..."; a pulse would contradict it.
        if self._stopping_tid is not None:
            return
        pulse = ThinkingPulse(
            palette_name=self._settings["palette"],
            motion=self._settings["motion"],
        )
        self._thinking_pulse = pulse
        self._ensure_live_row().set_pulse(pulse)
        self.call_after_refresh(self._scroll_bottom)

    def _set_activity(self, label):
        """Show the live row at once with ``label``, unless prose is streaming."""
        if not self._state.get("running") or self._stopping_tid is not None:
            return
        if self._prose_pending():
            return
        self._show_thinking_pulse()
        pulse = self._thinking_pulse
        if pulse is not None:
            pulse.set_label(label)

    def _hide_thinking_pulse(self):
        """Stop the active ``ThinkingPulse`` and take it out of the live row (the row stays)."""
        pulse = self._thinking_pulse
        if pulse is None:
            return
        self._thinking_pulse = None
        try:
            pulse.stop()
        except Exception:
            pass
        if self._live_row is not None:
            self._live_row.clear_pulse(pulse)
        elif pulse.parent is not None:
            pulse.remove()

    def _check_stream_idle(self):
        """Show ``ThinkingPulse`` if a turn is running with 1s of stream silence."""
        if not self.is_running or not getattr(self, "_screen_stack", None):
            return
        # This half-second tick is also what notices the input window expiring.
        self._sync_ambient()
        if not self._state.get("running") or self._thinking_pulse is not None:
            return
        # Text being written is itself the activity; the pulse returns after it.
        if self._prose_pending():
            return
        if (time.monotonic() - self._last_stream_ts) >= 1.0:
            self._show_thinking_pulse()

    def _flush_stream_queues(self):
        """Make the view instantly current: reveal all pending text, then every held event.

        This is the fast-forward used when the person moves on (a new message, Stop,
        Undo, a new session) and by headless captures. Normal turns never call it; their
        text paces out and held events follow through ``_on_prose_drained``.
        """
        if self._prose_queue is not None:
            self._prose_queue.flush()
        for q in list(self._thought_queues.values()):
            q.flush()
        self._replay_backlog(paced=False)

    def etch_colors(self):
        """Return the laser-etch stops ``(background, primary, text)``, or None when motion is off.

        The newest revealed character starts at the stage background, passes through
        the theme's primary heat hue, and lands on the prose text color (``paper``).
        """
        if self._settings.get("motion") == "off":
            return None
        pal = get_palette(self._settings["palette"])
        return (pal["stage"], pal["heat"][1], pal["paper"])

    # Seconds for the user-card border gradient to travel once around the card, per
    # motion setting; motion off leaves the phase at 0 (a static gradient).
    BORDER_LOOP_SECONDS = {"full": 6.0, "subtle": 12.0}
    BORDER_FPS = 12.0

    def user_border_stops(self):
        """Return the closed-loop border colors: brass, dark red, dark yellow (then brass again)."""
        accents = accent_roles(self._settings["palette"])
        return (accents["brass"], accents["ember_deep"], accents["brass_deep"])

    def register_animated(self, widget):
        """Track ``widget`` for the shared animation clock and resume that clock."""
        self._animated.add(widget)
        timer = self._anim_timer
        if timer is not None and self._needs_frames():
            timer.resume()

    def unregister_animated(self, widget):
        """Stop tracking ``widget`` and pause the clock when nothing still moves."""
        self._animated.discard(widget)
        self._pause_animation_clock_if_idle()

    def _pause_animation_clock_if_idle(self):
        """Pause the animation interval when no registered widget needs a frame."""
        timer = self._anim_timer
        if timer is None:
            return
        if self._needs_frames():
            return
        timer.pause()

    def _needs_frames(self):
        """Return True when the animation clock has something worth painting.

        User cards only carry a decorative border, so while resting they do not keep
        the clock alive. Spinners (lanes, tool rows) report real work and always do.
        """
        if self.ambient_awake_now:
            return bool(self._animated)
        return any(not isinstance(widget, UserMessage) for widget in self._animated)

    def _tick_animations(self):
        """One shared clock for the transcript's ambient motion (``BORDER_FPS``).

        Advances the user-card border gradient and turns every visible spinner (running
        lanes, running tool rows, the rail TEAM list). Only widgets inside the stage's
        viewport repaint, and nothing repaints when nothing moves.
        """
        stage = self._stage()
        if stage is None:
            return
        window = stage.content_region
        if self.ambient_awake_now:
            self._advance_user_border(window)
        if self._settings.get("motion") == "off":
            return
        for widget in list(self._animated):
            if isinstance(widget, LaneCard) and not widget.closed and widget.region.overlaps(window):
                widget.paint_head()
            elif isinstance(widget, ToolRow) and widget.running() and widget.region.overlaps(window):
                widget.refresh_spinner()
        # TEAM left the rail. Clone lanes in the transcript carry that work now.

    def _advance_user_border(self, window):
        """Step the border phase and repaint only the user cards inside ``window``."""
        loop = self.BORDER_LOOP_SECONDS.get(self._settings.get("motion"))
        if loop is None:
            if self.user_border_phase:
                self.user_border_phase = 0.0
                for card in list(self._animated):
                    if isinstance(card, UserMessage):
                        card.refresh()
            return
        self.user_border_phase = (self.user_border_phase + 1.0 / (loop * self.BORDER_FPS)) % 1.0
        for card in list(self._animated):
            if isinstance(card, UserMessage) and card.region.overlaps(window):
                card.refresh()

    def _prose_pending(self):
        """Return True while agent prose is still being revealed."""
        return self._prose_queue is not None and bool(self._prose_queue.pending)

    def _new_prose_queue(self, block):
        """Return a paced ``RevealQueue`` writing into prose ``block``."""
        return RevealQueue(block.append_delta, app=self, on_drained=self._on_prose_drained)

    def _on_prose_drained(self):
        """Release held events once the prose ahead of them is written (next idle tick)."""
        self.call_later(self._replay_backlog)

    def _discard_backlog(self):
        """Forget held events (Undo and new session remove the turn they belonged to)."""
        self._ui_backlog = []

    def _replay_backlog(self, paced=True):
        """Render held events in arrival order.

        Paced replay stops as soon as a replayed event starts new prose (for example a
        held ``prose_delta`` or a ``turn_end`` that reveals its reply), and resumes when
        that prose drains. Unpaced replay reveals everything immediately.
        """
        if self._replaying:
            return
        self._replaying = True
        try:
            while self._ui_backlog:
                if self._prose_pending():
                    if paced:
                        return
                    self._prose_queue.flush()
                ev = self._ui_backlog.pop(0)
                self._render_ui_event(ev)
            if not paced and self._prose_queue is not None:
                self._prose_queue.flush()
        finally:
            self._replaying = False

    def _clear_empty_state(self):
        """Shrink the welcome card to its wordmark before mounting a turn."""
        for empty in self.query("#neo-empty"):
            empty.condense()
        for stage in self.query("#neo-stage"):
            stage.set_tail_pad(True)

    def _reset_transcript_model(self):
        """Drop every recorded segment and the maps that point at the live ones."""
        self._segments = []
        self._segment_seq = [0]
        self._clear_live_segment_maps()

    def _clear_live_segment_maps(self):
        """Forget which segments the current turn is still writing into."""
        self._active_prose_id = None
        self._active_thought_id = None
        self._lane_thought_ids = {}
        self._lane_text_ids = {}
        self._code_segment_ids = {}
        self._diff_segment_ids = {}
        self._tool_segment_ids = {}
        self._lane_segment_ids = {}
        self._group_segment_ids = {}
        self._steer_segment_id = None

    def _record_segment(self, kind, data=None, turn=None, expanded=True):
        """Append one segment for a widget this event just mounted, and return it."""
        tid = self._active_turn_id if turn is None else turn
        return append_segment(self._segments, self._segment_seq, tid or 0, kind, data=data, expanded=expanded)

    def _spill_payload(self, ev):
        """Return the spill fields stored on a lane step or tool row."""
        return {
            "line_count": ev.get("line_count") or 0,
            "path": str(ev.get("path") or ""),
            "artifact_id": str(ev.get("artifact_id") or ""),
        }

    def _spill_tool_name(self, ev):
        """Return the tool name used to match an older spill that has no call id."""
        name = str(ev.get("toolName") or "").strip()
        if name:
            return name
        source = str(ev.get("source") or "").strip()
        if source and "/" not in source and "\\" not in source:
            return source
        summary = str(ev.get("summary") or "")
        if " output (" in summary:
            return summary.split(" output (")[0].strip()
        if summary.startswith("raw file "):
            return "read_slice"
        return ""

    def _persist_lane_steps(self, lane):
        """Rewrite the lane segment from the live step records, including spills."""
        recorded = segment_by_id(
            self._segments,
            self._lane_segment_ids.get(getattr(lane, "lane_id", None)) or getattr(lane, "segment_id", None),
        )
        if recorded is None:
            return
        stored = []
        for step in getattr(lane, "_steps", []) or []:
            item = {
                "text": str(step.get("text") or ""),
                "toolCallId": str(step.get("toolCallId") or ""),
                "toolName": str(step.get("toolName") or ""),
            }
            if step.get("spill"):
                item["spill"] = dict(step.get("spill") or {})
            stored.append(item)
        recorded["data"]["steps"] = stored

    def _attach_observation_spill(self, ev):
        """Hang a spilled observation on the command that produced it.

        A specialist spill updates that lane's matching step. A hop-0 spill
        updates the matching ``ToolRow``. An older event with no agent id
        attaches to the latest step whose text starts with the tool name.
        Observation spills never become path cards.
        """
        spill = self._spill_payload(ev)
        agent_id = str(ev.get("agent_id") or "")
        tool_call_id = str(ev.get("toolCallId") or "")
        tool_name = self._spill_tool_name(ev)

        lane = self._active_lanes.get(agent_id) if agent_id else None
        if lane is None and not agent_id:
            lane = self._lane_for_legacy_spill(tool_name)
        if lane is not None:
            step = lane.attach_spill(spill, tool_call_id=tool_call_id, tool_name=tool_name)
            if step is not None:
                self._persist_lane_steps(lane)
                self._scroll_bottom()
            return

        # A named specialist with no open lane should not land on a hop-0 row.
        if agent_id and agent_id != "strategist_hop0":
            return

        row = self._tool_row_for_spill(tool_call_id, tool_name)
        if row is None:
            return
        row.attach_spill(spill)
        recorded = segment_by_id(
            self._segments,
            self._tool_segment_ids.get(row.tool_id) or getattr(row, "segment_id", None),
        )
        if recorded is not None:
            recorded["data"]["spill"] = spill
        self._scroll_bottom()

    def _lane_for_legacy_spill(self, tool_name):
        """Return the open lane whose latest matching step starts with ``tool_name``."""
        prefix = str(tool_name or "").strip()
        chosen = None
        for lane in self._active_lanes.values():
            steps = getattr(lane, "_steps", []) or []
            if not prefix:
                if steps:
                    chosen = lane
                continue
            for step in reversed(steps):
                text = str(step.get("text") or "")
                if text == prefix or text.startswith(prefix + " ") or text.startswith("FAIL " + prefix):
                    chosen = lane
                    break
        return chosen

    def _tool_row_for_spill(self, tool_call_id, tool_name):
        """Return the hop-0 tool row that should own this spill."""
        wanted_id = str(tool_call_id or "")
        if wanted_id:
            row = self._active_tools.get(wanted_id)
            if row is not None:
                return row
            for candidate in self.query(ToolRow):
                if str(getattr(candidate, "tool_id", "") or "") == wanted_id:
                    return candidate
        prefix = str(tool_name or "").strip()
        matched = None
        for candidate in self.query(ToolRow):
            name = str(getattr(candidate, "_name", "") or "")
            if not prefix or name == prefix:
                matched = candidate
        return matched

    def _bind_segment(self, widget, segment):
        """Remember which model segment a mounted widget is drawing."""
        if widget is not None and segment is not None:
            widget.segment_id = segment["id"]
        return widget

    def note_collapse_open(self, segment_id, opened):
        """Remember whether a long user or agent message is showing its full text."""
        segment = segment_by_id(self._segments, segment_id)
        if segment is None:
            return
        segment.setdefault("data", {})["collapse_open"] = bool(opened)

    def note_segment_expanded(self, segment_id, expanded):
        """Record a fold or expand so a later rebuild can restore it."""
        set_segment_expanded(self._segments, segment_id, expanded)
        segment = segment_by_id(self._segments, segment_id)
        if segment is not None and segment.get("kind") == "work":
            segment["data"]["user_set"] = True
        if expanded:
            self.split_finished_thought(segment_id)

    def split_finished_prose(self, segment_id, text=None):
        """Split a finished reply into one model segment per Markdown block."""
        segment = segment_by_id(self._segments, segment_id)
        if segment is None:
            return
        if text is not None:
            segment["data"]["text"] = str(text)
        replace_segment_with_blocks(self._segments, segment_id, "prose")

    def split_finished_thought(self, segment_id):
        """Split a thought into one model segment per Markdown block."""
        replace_segment_with_blocks(self._segments, segment_id, "thought")

    def _split_open_thoughts(self):
        """Split every thought segment that is still one run of source text."""
        for segment in list(self._segments):
            if segment.get("kind") != "thought":
                continue
            if segment.get("data", {}).get("run"):
                continue
            self.split_finished_thought(segment["id"])

    def _mount_to_stage(self, widget, turn_id=None):
        """Mount ``widget`` into ``#neo-stage`` and track it under its turn (for Undo) if ``turn_id`` is set."""
        stages = list(self.query("#neo-stage"))
        if not stages:
            return widget
        self._clear_empty_state()
        stages[0].mount_entry(widget)
        if turn_id:
            self._turn_widgets.setdefault(turn_id, []).append(widget)
        self.call_after_refresh(self._scroll_bottom)
        return widget

    def _ensure_turn_pipe(self, turn_id=None):
        """Return the active ``TurnPipe``, creating and mounting it when needed."""
        tid = turn_id or self._active_turn_id
        if self._active_turn_pipe is None or self._active_turn_pipe.turn_id != tid:
            pipe = TurnPipe(turn_id=tid, palette_name=self._settings["palette"])
            self._active_turn_pipe = pipe
            self._mount_to_stage(pipe, turn_id=tid)
        return self._active_turn_pipe

    def _mount_to_turn(self, widget, turn_id=None):
        """Mount ``widget`` inside the active ``TurnPipe`` so the outer pipe spans the turn.

        Anything that is not a ``WorkGroup`` ends the open thought/tool stretch, so a
        later thought or tool starts a new group.
        """
        tid = turn_id or self._active_turn_id
        if not isinstance(widget, WorkGroup):
            self._close_work_group()
        pipe = self._ensure_turn_pipe(turn_id=tid)
        pipe.mount_block(widget)
        self.call_after_refresh(self._scroll_bottom)
        return widget

    def _ensure_work_group(self, turn_id):
        """Return the open hop-0 work stretch, creating it on the first thought or tool."""
        if self._active_work is not None:
            return self._active_work
        pal = self._settings["palette"]
        group = WorkGroup(palette_name=pal, turn_id=turn_id, expanded=True)
        recorded = self._record_segment("work", {"user_set": False}, turn=turn_id, expanded=True)
        self._active_work = group
        self._active_work_id = recorded["id"]
        self._bind_segment(group, recorded)
        self._mount_to_turn(group, turn_id=turn_id)
        return group

    def _mount_work_row(self, widget, row, turn_id):
        """Mount a hop-0 thought or tool inside the open work stretch."""
        group = self._ensure_work_group(turn_id)
        group.add_row(widget, row)
        self.call_after_refresh(self._scroll_bottom)
        return widget

    def _close_work_group(self):
        """Forget the open stretch so the next thought or tool starts a new group."""
        self._active_work = None
        self._active_work_id = None

    def _collapse_turn_work(self, turn_id=None):
        """Fold every finished work stretch on this turn after user-facing text.

        A stretch the person already toggled keeps that choice. Follow stays at
        the tail; a reader who scrolled up is left where they are.
        """
        tid = turn_id or self._active_turn_id
        pipe = self._active_turn_pipe
        if pipe is None or pipe.turn_id != tid:
            return
        groups = list(pipe.query(WorkGroup))
        for group in groups:
            group.auto_collapse()
            recorded = segment_by_id(self._segments, getattr(group, "segment_id", ""))
            if recorded is not None and not group._user_set:
                recorded["expanded"] = bool(group._expanded)
        self._close_work_group()
        self._scroll_bottom()

    # The composer placeholder says what Enter does right now. During a run Enter
    # interrupts and sends. Stop lives in the turn's live row. Escape still stops,
    # but the placeholder never names that key.
    COMPOSER_PLACEHOLDER_IDLE = mark("Ask anything, / for commands  |  Enter send  |  Shift+Enter newline")
    COMPOSER_PLACEHOLDER_RUNNING = mark("Enter interrupts and sends")

    def _set_running(self, running):
        """Track run state: composer border and placeholder, HeatLine, and the rail."""
        self._state["running"] = bool(running)
        self._routines_running(running)
        # A turn can start from a resting window (a queued or scripted send), so wake
        # now rather than on the next half-second tick.
        self._sync_ambient()
        boxes = list(self.query("#neo-composer-box"))
        heats = list(self.query("#neo-heatline"))
        comps = list(self.query("#neo-composer"))
        if not boxes or not heats:
            return
        box, heat = boxes[0], heats[0]
        if running:
            box.add_class("running")
            heat.start_run()
        else:
            box.remove_class("running")
        for comp in comps:
            comp.placeholder = t(self.COMPOSER_PLACEHOLDER_RUNNING) if running else t(self.COMPOSER_PLACEHOLDER_IDLE)
        self._sync_rail()

    def _run_starter(self, key):
        """Run one of the fixture scenarios by key (``--shots`` / tests)."""
        prompts = {
            "retry": "Fix the retry ceiling test and keep cancel polling responsive.",
            "question": "Wire the unknown-flag rule in config_loader.py.",
            "steer": "Make session saves crash-safe.",
        }
        if key not in prompts:
            return
        self._begin_fixture_turn(prompts[key], scenario_key=key)

    def _focus_composer(self):
        """Focus the composer input from the welcome screen."""
        for comp in self.query("#neo-composer"):
            comp.focus()

    def open_resume_modal(self):
        """Open the ``ResumeSessionModal`` dialog backed by ``engine.list_sessions()``."""
        sessions = self._recent_sessions()

        def _after_history(choice):
            if choice == "new-chat":
                self.confirm_new_chat()
            elif choice == "rename":
                self._begin_header_rename()

        self.push_screen(
            ResumeSessionModal(
                sessions,
                on_select=self._load_session,
                active_id=self._state.get("session_id"),
                motion=self._settings["motion"],
            ),
            _after_history,
        )

    def _load_session(self, session_id):
        """Load a real session by ID through ``self._engine``."""
        if self._engine is not None and hasattr(self._engine, "load_session"):
            try:
                self._engine.load_session(session_id)
                self._refresh_from_engine()
                self._rebuild_history()
                self._sync_chips()
                self._sync_rail()
                self.notify(t("Loaded session %(id)s", id=session_id[:12]))
            except Exception as exc:
                self.notify(str(exc), severity="error")

    def _new_session(self):
        """Start a fresh session via ``self._engine.new_session()`` and show ``WelcomeForge``."""
        self._discard_backlog()
        self._flush_stream_queues()
        self._clear_live_row()
        if self._engine is not None and hasattr(self._engine, "new_session"):
            try:
                self._engine.new_session()
            except Exception as exc:
                self.notify(str(exc), severity="error")
                return
        self._refresh_from_engine()
        self._clear_conversation_view()

    def _clear_conversation_view(self):
        """Forget the transcript on screen and show the welcome card."""
        self._end_edit()
        self._active_turn_pipe = None
        self._active_prose = None
        self._active_thought = None
        self._close_work_group()
        self._lane_thoughts = {}
        self._turn_counter = 0
        self._turn_widgets = {}
        self._turn_prompts = {}
        self._turn_replies = {}
        self._reset_window_state()
        self._reset_transcript_model()
        self.query_one("#neo-stage", TranscriptScroll).clear_entries()
        self._mount_welcome()
        self._sync_chips()
        self._sync_rail()

    def _mount_welcome(self):
        """Show the full ``WelcomeForge`` card (fresh session, or an Undo that emptied the chat)."""
        stage = self.query_one("#neo-stage", TranscriptScroll)
        stage.set_tail_pad(False)
        crowns = list(self.query("#neo-empty"))
        if crowns:
            for crown in crowns:
                crown.expand()
            return
        stage.mount_crown(
            WelcomeForge(
                self._focus_composer,
                self.open_resume_modal,
                self.open_add_connection,
                self._set_mode,
                cwd=self._state.get("cwd", "."),
                model=model_chip_label(self._state),
                mode=self._state.get("mode", "coder"),
                palette_name=self._settings["palette"],
                motion=self._settings["motion"],
            )
        )

    def _attachments_folder(self):
        """Return the folder that holds this session's attachment copies."""
        from hotfix_coder.neo_v7.attachments import attachments_dir
        from hotfix_harness.conversation import store

        session = getattr(self._engine, "session", None)
        cwd = getattr(session, "cwd", None) or self._state.get("cwd") or "."
        sessions_dir = getattr(self._engine, "sessions_dir", None) or store.default_sessions_dir()
        session_id = self._state.get("session_id") or getattr(session, "session_id", "") or ""
        return attachments_dir(sessions_dir, cwd, session_id)

    def _sync_attach_tray(self):
        """Redraw the composer tray from the staged attachments."""
        try:
            tray = self.query_one("#neo-attach-tray")
        except Exception:
            return
        setter = getattr(tray, "set_items", None)
        if callable(setter):
            setter(self._attachments)

    def _attachment_refusal_text(self, reason, name):
        """Return the toast for a file that cannot be attached."""
        if reason == "secret":
            return t("%(name)s cannot be attached.", name=name)
        if reason == "too_large" or reason == "text_too_large":
            return t("%(name)s is too large to attach.", name=name)
        if reason == "pdf":
            return t("PDF files cannot be attached yet.")
        if reason == "missing":
            return t("%(name)s is gone.", name=name)
        return t("Only text files and images can be attached.")

    def _accept_dropped_paths(self, paths):
        """Stage each dropped path as a chip. Copying runs off the UI thread."""
        from hotfix_coder.neo_v7.attachments import MAX_ATTACHMENTS, classify_file

        for path in list(paths or []):
            if len(self._attachments) >= MAX_ATTACHMENTS:
                self.notify(t("You can attach at most %(count)d files.", count=MAX_ATTACHMENTS), severity="warning")
                return
            name = os.path.basename(path)
            verdict = classify_file(path)
            if not verdict.get("ok"):
                self.notify(self._attachment_refusal_text(verdict.get("reason"), name), severity="warning")
                continue
            self._attach_counter += 1
            number = self._attach_counter
            kind = verdict.get("kind") or "text"
            label_kind = "Image" if kind == "image" else "File"
            item = {
                "number": number,
                "kind": kind,
                "name": name,
                "label": "%s #%d" % (label_kind, number),
                "path": "",
                "chars": 0,
                "status": "reading",
                "reading": "",
                "reader": "",
                "image_format": verdict.get("image_format") or "",
                "source": path,
            }
            self._attachments.append(item)
            self._sync_attach_tray()
            self.run_worker(
                lambda staged=item: self._stage_attachment_worker(staged),
                thread=True,
                group="attach",
            )

    def _stage_attachment_worker(self, item):
        """Copy one staged file into the session folder, then start an image reading."""
        from hotfix_coder.neo_v7.attachments import stage_file

        try:
            staged = stage_file(
                item.get("source") or "",
                self._attachments_folder(),
                item.get("number") or 0,
                item.get("kind") or "text",
                name=item.get("name"),
            )
        except Exception as exc:
            self.call_from_thread(self._attachment_stage_failed, item.get("number"), str(exc))
            return
        self.call_from_thread(self._attachment_stage_done, item.get("number"), staged)

    def _attachment_stage_failed(self, number, detail):
        """Drop a chip whose copy failed and say so."""
        self._drop_attachment_number(number)
        self.notify(t("Could not attach that file: %(detail)s", detail=detail), severity="warning")

    def _attachment_stage_done(self, number, staged):
        """Record the vault path. Text is ready; an image still needs a reading."""
        item = self._attachment_by_number(number)
        if item is None:
            return
        item["path"] = staged.get("path") or ""
        item["chars"] = staged.get("chars") or 0
        if item.get("kind") == "image":
            item["status"] = "reading"
            self._sync_attach_tray()
            self._start_image_reading(item)
            return
        item["status"] = "ready"
        self._sync_attach_tray()
        self._maybe_send_after_reading()

    def _attachment_by_number(self, number):
        """Return the staged attachment with ``number``, or None."""
        for item in self._attachments:
            if int(item.get("number") or 0) == int(number or 0):
                return item
        return None

    def _drop_attachment_number(self, number):
        """Remove the staged attachment with ``number`` and redraw the tray."""
        kept = []
        for item in self._attachments:
            if int(item.get("number") or 0) != int(number or 0):
                kept.append(item)
        self._attachments = kept
        self._sync_attach_tray()

    def on_neo_composer_files_dropped(self, event):
        """Stage files dropped or pasted as paths into the composer."""
        self._accept_dropped_paths(getattr(event, "paths", None) or [])

    def on_neo_composer_clipboard_image_requested(self, event):
        """Attach a clipboard image after an empty paste."""
        self._attach_counter += 1
        number = self._attach_counter
        item = {
            "number": number,
            "kind": "image",
            "name": "Screenshot.png",
            "label": "Image #%d" % number,
            "path": "",
            "chars": 0,
            "status": "reading",
            "reading": "",
            "reader": "",
            "image_format": "png",
            "source": "",
        }
        self._attachments.append(item)
        self._sync_attach_tray()
        self.run_worker(
            lambda: self._clipboard_image_worker(number),
            thread=True,
            group="attach",
        )

    def _clipboard_image_worker(self, number):
        """Save the clipboard image, then hand the result back to the UI thread."""
        from hotfix_coder.neo_v7.image_reading import grab_clipboard_image

        folder = self._attachments_folder()
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, "att_%02d.png" % int(number))
        ok = grab_clipboard_image(dest)
        self.call_from_thread(self._clipboard_image_done, number, ok, dest)

    def _clipboard_image_done(self, number, ok, dest):
        """Keep the clipboard image, or drop the placeholder when none was found."""
        item = self._attachment_by_number(number)
        if item is None:
            return
        if ok:
            item["path"] = dest
            item["source"] = dest
            self._start_image_reading(item)
            return
        self._drop_attachment_number(number)

    def _start_image_reading(self, item):
        """Ask the active model to read one staged image, off the UI thread."""
        if self._engine is None:
            item["status"] = "failed"
            item["reason"] = "no engine"
            self._sync_attach_tray()
            return
        try:
            from hotfix_harness.onboarding import uses_runtime_llm_builder

            if not uses_runtime_llm_builder(self._engine):
                item["status"] = "failed"
                item["reason"] = "this session cannot call a model"
                self._sync_attach_tray()
                self.notify(
                    t("%(model)s could not read %(label)s. Remove it, or switch to a model that accepts images.",
                      model="This session", label=item.get("label") or "the image"),
                    severity="warning",
                    timeout=8,
                )
                return
        except Exception:
            item["status"] = "failed"
            self._sync_attach_tray()
            return
        current = self._engine_current_model() or {}
        route = "%s/%s" % (current.get("provider") or "", current.get("model") or "")
        if route in self._vision_refused:
            item["status"] = "failed"
            item["reason"] = "image input refused"
            self._sync_attach_tray()
            self.notify(
                t("%(model)s could not read %(label)s. Remove it, or switch to a model that accepts images.",
                  model=current.get("model") or route, label=item.get("label") or "the image"),
                severity="warning",
                timeout=8,
            )
            return
        item["status"] = "reading"
        self._sync_attach_tray()
        self.run_worker(
            lambda staged=item, model=current, route_key=route: self._image_reading_worker(staged, model, route_key),
            thread=True,
            group="attach-read",
        )

    def _image_reading_worker(self, item, current, route):
        """Convert the image if needed and call the model. Runs on a worker thread."""
        from hotfix_coder.neo_v7.image_reading import (
            mime_for_format,
            pick_reading_level,
            read_image_with_model,
            to_model_image,
        )

        path = item.get("path") or ""
        image_format = item.get("image_format") or "png"
        model_path = to_model_image(path, image_format, os.path.dirname(path) or ".")
        if not model_path:
            result = {"ok": False, "reason": "this image format cannot be read on this computer"}
        else:
            session = getattr(self._engine, "session", None)
            result = read_image_with_model(
                model_path,
                mime_for_format("png" if model_path.endswith(".png") else image_format),
                current.get("provider") or "",
                current.get("model") or "",
                pick_reading_level(current),
                home_dir=getattr(session, "home_dir", None),
                cwd=getattr(session, "cwd", None),
            )
        self.call_from_thread(self._after_image_reading, item.get("number"), result, route)

    def _after_image_reading(self, number, result, route):
        """Store a finished reading, or mark the chip failed."""
        item = self._attachment_by_number(number)
        if item is None:
            return
        if result and result.get("ok"):
            item["status"] = "ready"
            item["reading"] = result.get("text") or ""
            current = self._engine_current_model() or {}
            item["reader"] = current.get("model") or ""
            self._sync_attach_tray()
            self._maybe_send_after_reading()
            return
        item["status"] = "failed"
        reason = str((result or {}).get("reason") or "")
        lowered = reason.lower()
        if "image" in lowered or "vision" in lowered or "multimodal" in lowered:
            self._vision_refused.add(route)
        current = self._engine_current_model() or {}
        self.notify(
            t("%(model)s could not read %(label)s. Remove it, or switch to a model that accepts images.",
              model=current.get("model") or route, label=item.get("label") or "the image"),
            severity="warning",
            timeout=8,
        )
        self._sync_attach_tray()
        self._maybe_send_after_reading()

    def _maybe_send_after_reading(self):
        """Send the draft that was waiting on an image reading, once none are still reading."""
        if not self._send_after_reading:
            return
        for item in self._attachments:
            if item.get("status") == "reading":
                return
        self._send_after_reading = False
        try:
            composer = self.query_one("#neo-composer")
            self._send_from_composer(composer.text)
        except Exception:
            return

    def remove_last_attachment(self):
        """Remove the last staged chip. Return True when one was removed."""
        if not self._attachments:
            return False
        self._attachments.pop()
        self._sync_attach_tray()
        return True

    def _remove_attachment_button(self, button_id):
        """Remove the chip whose button id is ``neo-attach-<number>``."""
        text = str(button_id or "")
        if not text.startswith("neo-attach-"):
            return
        try:
            number = int(text.split("-")[-1])
        except ValueError:
            return
        self._drop_attachment_number(number)

    def _visible_attachment_parts(self, text):
        """Return ``(visible, chips, block)`` after the environment notice is stripped."""
        from hotfix_coder.environment_notice import strip_environment_notice
        from hotfix_coder.neo_v7.attachments import split_attachment_block

        stripped = strip_environment_notice(str(text or ""))
        return split_attachment_block(stripped)

    def _cannot_send(self, text):
        """Return True, and say why, when ``text`` cannot be sent right now.

        ``/harness`` always goes through: it is the way out of a harness that stopped.
        """
        if text.lower().startswith("/harness"):
            return False
        if self._switching_harness:
            self.notify(t("Switching harness. Send again in a moment."))
            return True
        if self._resending:
            self.notify(t("Waiting for the stopped turn to finish..."))
            return True
        stopped = getattr(self._engine, "stopped", "")
        if isinstance(stopped, str) and stopped:
            self.notify(t("This harness stopped. Pick another one from the top bar."), severity="error")
            return True
        return False

    def _send_from_composer(self, text):
        """Send the composer's ``text`` (Enter and the Send button both land here).

        An open edit is closed first, so a slash command typed while editing runs as
        usual and leaves the conversation alone.
        """
        from hotfix_coder.neo_v7.attachments import compose_message, parse_dropped_paths

        text = str(text or "").strip()
        dropped = parse_dropped_paths(text)
        if dropped:
            # Some terminals type a dropped path instead of pasting it. Treat a
            # composer that holds only those paths as a drop, and do not send.
            try:
                self.query_one("#neo-composer", NeoComposer).clear()
            except Exception:
                pass
            self._accept_dropped_paths(dropped)
            return
        attachments = list(getattr(self, "_attachments", None) or [])
        if not text and not attachments:
            return
        if text.startswith("/"):
            if self._cannot_send(text):
                return
            comp = self.query_one("#neo-composer", NeoComposer)
            comp.record_sent(text)
            comp.clear()
            edit_tid = self._end_edit()
            self._submit_prompt(text, edit_tid=edit_tid)
            return
        for item in attachments:
            if item.get("status") == "failed":
                self.notify(t("Remove the attachment that could not be read, then send."), severity="warning")
                return
        for item in attachments:
            if item.get("status") == "reading" or not item.get("path"):
                self._send_after_reading = True
                self.notify(t("Reading the image, then sending..."))
                return
        if text and self._cannot_send(text):
            return
        if not text and self._cannot_send(""):
            return
        payload = compose_message(text, attachments)
        edit_tid = self._editing_tid
        if edit_tid and not attachments:
            block = (getattr(self, "_turn_blocks", None) or {}).get(edit_tid) or ""
            if block:
                payload = text + "\n\n" + block
        comp = self.query_one("#neo-composer", NeoComposer)
        comp.record_sent(text or payload)
        comp.clear()
        self._attachments = []
        self._send_after_reading = False
        sync = getattr(self, "_sync_attach_tray", None)
        if callable(sync):
            sync()
        edit_tid = self._end_edit()
        self._submit_prompt(payload, edit_tid=edit_tid)

    def _submit_prompt(self, prompt, edit_tid=0):
        """Handle slash commands or submit a real prompt to ``SessionEngine``.

        ``edit_tid`` names the message this prompt replaces, or 0 for a new message.
        """
        text = str(prompt or "").strip()
        if not text or self._cannot_send(text):
            return
        from hotfix_coder.neo_v7.attachments import split_attachment_block

        visible, _chips, _block = split_attachment_block(text)
        self._last_prompt = visible or text
        self._resume_follow()

        if self._handle_local_slash(text):
            return
        # ``/engine`` is the same command as ``/harness``. Rewrite it before the
        # switch path and before the engine sees an unknown spelling.
        if text.lower() == "/engine" or text.lower().startswith("/engine "):
            text = "/harness" + text[7:]
        # Bare ``/harness`` opens the picker. ``/harness <id>`` is switched here when
        # this window can host harnesses; otherwise it goes on to the engine, which
        # pins and execs the other build.
        words = text.split()
        if words[0].lower() == "/harness" and self._engine is not None:
            can_switch = self._open_engine is not None or hasattr(self._engine, "switch_harness")
            if len(words) == 1 and can_switch:
                self.open_harness_modal()
                return
            if len(words) == 2 and self._open_engine is not None:
                self._pick_harness(words[1])
                return
        if text.lower() == "/self":
            from hotfix_coder.neo_v7.kit import format_self_report

            self._mount_to_stage(NoticeLine(format_self_report(self._engine)))
            return
        if self._routines_slash(text):
            return
        if text.lower() == "/customize":
            self.open_settings_modal(initial_tab="tab-customize")
            return

        if text.startswith("/") and self._engine is not None and hasattr(self._engine, "handle_slash"):
            try:
                res = self._engine.handle_slash(text)
                # ``None`` means this is not a built-in: skill commands such as
                # ``/review`` must fall through to the Strategist, as classic does.
                if res is not None:
                    msg = res.get("output") if isinstance(res, dict) else str(res or "")
                    if str(msg).startswith("Unknown command"):
                        from hotfix_coder.neo_v7.tokens import slash_commands

                        msg = unknown_command_text(text, slash_commands())
                    if msg:
                        self._mount_to_stage(NoticeLine(msg))
                    if isinstance(res, dict) and res.get("quit"):
                        self.exit()
                        return
                    self._refresh_from_engine()
                    self._sync_chips()
                    self._sync_rail()
                    return
            except Exception as exc:
                self._mount_to_stage(NoticeLine(t("Slash error: %(detail)s", detail=exc)))
                return

        if self._engine is None:
            if edit_tid:
                self._resend_edited(edit_tid, text)
            else:
                self._begin_fixture_turn(text)
            return

        # A real message while a reply is running stops that reply at once.
        # An open question or key card still takes the typed answer as today.
        running = self._engine.is_running()
        answering = self._open_question_card is not None
        if running and not answering and not edit_tid:
            self._interrupt_and_send(text)
            return

        try:
            from hotfix_harness.onboarding import check_model_readiness, uses_runtime_llm_builder

            if uses_runtime_llm_builder(self._engine):
                readiness = check_model_readiness(self._engine, probe_local=False)
                if not readiness.get("ready", True):
                    from hotfix_coder.neo_v7.transcript import recovery_can_retry

                    self._state["model_ready"] = False
                    self._sync_chips()
                    for card in self.query(RecoveryCard):
                        card.remove()
                    self._mount_to_stage(
                        RecoveryCard(
                            readiness,
                            can_retry=recovery_can_retry(readiness.get("reason")),
                        )
                    )
                    self._hold_unready_prompt(text, edit_tid=edit_tid)
                    return
        except Exception:
            pass

        if edit_tid:
            self._resend_edited(edit_tid, text)
            return

        unwinding = self._engine.is_running() and (
            self._stopping_tid is not None or self._abandoned_tid is not None or not self._state.get("running")
        )
        if unwinding:
            # Steering would hand this message to the aborting turn, which drops it.
            self.notify(t("Waiting for the stopped turn to finish..."))
            self._when_engine_idle(
                lambda: self._send_to_engine(text),
                attempts=100,
                on_timeout=lambda: self.notify(t("The engine is still busy; send again in a moment."), severity="error"),
            )
            return
        self._send_to_engine(text)

    def _send_to_engine(self, text):
        """Submit ``text`` to the engine and render queue acknowledgements.

        A steer needs nothing here: the engine's ``steering_queued`` event becomes a
        ``SteerCard`` in the running turn (via the bridge), which then tracks delivery
        and the strategist's side reply.
        """
        # A new message while a mode offer is open counts as staying, and it replaces
        # an open question (the harness reads it as the answer or as a new request).
        self._stay_on_mode_switch()
        self._close_question_card()
        result = self._engine.submit(text)
        if isinstance(result, dict):
            if result.get("queued"):
                from hotfix_coder.neo_v7.attachments import split_attachment_block

                shown, _chips, _block = split_attachment_block(text)
                self._mount_to_stage(NoticeLine(t("Queued: %(text)s", text=(shown or text)[:80])))
                self.notify(t("Queued behind active run"))

    def retry_last_prompt(self):
        """Retry the most recent user prompt after connecting a model."""
        if self._last_prompt:
            self._submit_prompt(self._last_prompt)

    def begin_edit(self, turn_id, text=None):
        """Put sent message ``turn_id`` back in the composer so it can be changed and resent.

        Nothing in the conversation changes yet. Send replaces the message and
        everything after it (``_resend_edited``); Cancel or Esc closes the edit
        (``cancel_edit``). An unsent draft is set aside and comes back either way.
        ``text`` reopens an edit whose send did not go through.
        """
        tid = int(turn_id or 0)
        if self._resending or tid < 1 or tid > self._turn_counter:
            return
        comp = self.query_one("#neo-composer", NeoComposer)
        if not self._editing_tid:
            self._edit_draft = comp.text
        self._editing_tid = tid
        comp.load_text(self._turn_prompts.get(tid, "") if text is None else text)
        comp.move_cursor(comp.document.end)
        self.query_one("#neo-composer-box").add_class("editing")
        comp.focus()

    def _end_edit(self):
        """Close an open edit, bring back the draft, and return the edited turn (0 for none)."""
        tid = self._editing_tid
        if not tid:
            return 0
        self._editing_tid = 0
        self.query_one("#neo-composer-box").remove_class("editing")
        comp = self.query_one("#neo-composer", NeoComposer)
        comp.load_text(self._edit_draft)
        comp.move_cursor(comp.document.end)
        self._edit_draft = ""
        return tid

    def cancel_edit(self):
        """Drop the open edit. The conversation was never touched, so there is nothing to restore."""
        self._end_edit()
        self._focus_composer()

    def _resend_edited(self, tid, text):
        """Replace message ``tid`` and everything after it with ``text``.

        This is Undo followed by a send. A running turn is stopped first, and new sends
        wait until it has (``_resending``). If the rewind cannot happen, the conversation
        is unchanged and the edit reopens with the person's text.
        """
        def _rewind_and_send():
            self._resending = False
            if not self._apply_undo(tid, resend=True):
                self.begin_edit(tid, text=text)
            elif self._engine is None:
                self._begin_fixture_turn(text)
            else:
                self._send_to_engine(text)

        def _still_busy():
            self._resending = False
            self.begin_edit(tid, text=text)
            self.notify(t("The engine is still busy; send again in a moment."), severity="error")

        self._resending = True
        running = self._engine is not None and self._engine.is_running()
        if running or self._replayer.running:
            self.stop_run()
        self._when_engine_idle(_rewind_and_send, attempts=100, on_timeout=_still_busy)

    def undo_from(self, turn_id):
        """Undo person message ``turn_id`` and everything after it, then continue from the prior reply.

        The engine forgets the removed exchanges (``SessionEngine.rewind``), the view drops
        every widget from that message onward, and the composer is left empty and focused,
        so the next message continues from the previous agent reply. A running turn is
        stopped first; the rewind waits (without blocking the UI thread, which the engine
        worker needs for its last events) until the engine is idle.
        """
        tid = int(turn_id or 0)
        if self._resending or tid < 1 or tid > self._turn_counter:
            return
        running = self._engine is not None and self._engine.is_running()
        if running or self._replayer.running:
            self.stop_run()
        self._when_engine_idle(
            lambda: self._apply_undo(tid),
            on_timeout=lambda: self.notify("The turn is still stopping; press Undo again in a moment.", severity="warning"),
        )

    def _report_chips_shown(self, chips, steps):
        """Tell the engine the chips reached the screen (its ``hotfix_next_steps_shown`` log).

        Runs after the refresh that drew them and only reports chips that are still
        mounted with at least one chip button, so the receipt means "on screen", not
        "handed to Textual". Clients without that engine method simply skip it.
        """
        if self._engine is None or not chips.is_attached:
            return
        if not list(chips.query(".neo-next-step")):
            return
        note = getattr(self._engine, "note_next_steps_shown", None)
        if callable(note):
            note(steps)

    def _clear_next_steps(self):
        """Remove the visible next-step chips and forget any steps not yet shown."""
        self._pending_next_steps = []
        chips = self._next_step_chips
        self._next_step_chips = None
        if chips is not None and chips.is_attached:
            chips.remove()

    def _apply_undo(self, tid, resend=False):
        """Rewind the engine to before message ``tid`` and remove that turn and all later ones.

        ``resend`` means an edited message follows at once: the draft in the composer, the
        condensed welcome card, and the notice are left alone. Returns False, with
        nothing changed, when the engine refuses.
        """
        if self._engine is not None and hasattr(self._engine, "rewind"):
            try:
                messages = []
                if hasattr(self._engine, "visible_messages"):
                    messages = self._engine.visible_messages()
                self._engine.rewind(engine_turn_index(messages, self._turn_prompts, tid))
            except Exception as exc:
                # The view never drops turns the engine still remembers.
                self.notify(t("Undo failed: %(detail)s", detail=exc), severity="error")
                return False
        self._end_edit()
        if self._stopping_tid is not None:
            # A hosted harness can be idle before its last events are drawn. Drop them
            # with the turn they belong to, so they cannot land in the next one.
            ended = any(ev["type"] == "turn_end" for ev in self._ui_backlog)
            self._abandoned_tid = None if ended else self._stopping_tid
            self._clear_stop_watch()
        self._discard_backlog()
        self._flush_stream_queues()
        self._prose_queue = None
        self._thought_queues = {}
        self._clear_live_row()
        self._set_running(False)
        self._clear_next_steps()
        # Which turns disappear is decided by the model, not by walking widgets.
        gone_turns = turns_at_or_after(self._segments, tid)
        self._segments = drop_turns_from(self._segments, tid)
        for gone in gone_turns:
            for widget in self._turn_widgets.pop(gone, []):
                widget.remove()
            self._turn_prompts.pop(gone, None)
            self._turn_replies.pop(gone, None)
        self._clear_live_segment_maps()
        self._turn_counter = tid - 1
        # Undo removes turns outright, so the band starts whole again over what is left.
        self._reset_window_state()
        self._state["turns"] = self._turn_counter
        del self._state["cost_history"][self._turn_counter:]
        self._state["cost_total"] = sum(self._state["cost_history"])
        self._active_turn_id = None
        self._active_turn_pipe = None
        self._active_prose = None
        self._active_thought = None
        self._close_work_group()
        self._active_lanes = {}
        self._active_groups = {}
        self._open_group_id = None
        comp = self.query_one("#neo-composer", NeoComposer)
        if not resend:
            if self._turn_counter == 0:
                self._mount_welcome()
            comp.load_text("")
        comp.focus()
        self._sync_chips()
        self._sync_rail()
        self._resume_follow()
        if not resend:
            self.notify(t("Undid message %(number)d and everything after it", number=tid))
        return True

    def _begin_fixture_turn(self, prompt, scenario_key=None):
        """Replay a deterministic fixture turn when running without a live engine."""
        text = str(prompt or "").strip()
        if not text:
            return
        if self._replayer.running:
            # Fixture turns cannot answer, but the steer still lands in the running turn.
            self._on_ui_event({"type": "steer_open", "text": text})
            self._on_ui_event({"type": "steer_received", "text": text})
            return
        self._on_ui_event({"type": "user_message", "text": text, "stamp": local_hhmmss_cc()})
        if scenario_key is None:
            lower = text.lower()
            scenario_key = "question" if ("auth" in lower or "question" in lower or "config" in lower) else "retry"
        events = SCENARIOS.get(scenario_key, SCENARIOS["retry"])
        self._replayer.start(events, self._on_ui_event, self._on_script_finish)

    def _on_script_finish(self, cancelled):
        """Clear running state if fixture replay finishes or is cancelled."""
        if cancelled:
            self._set_running(False)

    def _on_ui_event(self, ev):
        """Accept one normalized UI event from ``EngineBridge`` or a fixture, in order.

        The screen must show events in engine order, but agent text has a speed limit.
        A new person message fast-forwards everything (they have moved on). Otherwise a
        transcript event waits in the backlog while prose ahead of it is still being
        revealed, or while earlier events are already waiting; ``_on_prose_drained``
        releases it. Everything else renders at once.
        """
        kind = ev["type"]
        if kind == "user_message":
            self._flush_stream_queues()
        elif kind in self.ORDERED_EVENT_KINDS:
            waiting = bool(self._ui_backlog)
            structural = kind not in self.STREAM_DELTA_KINDS
            if waiting or (structural and self._prose_pending()):
                self._ui_backlog.append(ev)
                return
        self._render_ui_event(ev)

    def _render_ui_event(self, ev):
        """Render one normalized UI event dict (called in timeline order)."""
        kind = ev["type"]
        if self._abandoned_tid is not None and (kind in self.LATE_EVENT_KINDS or kind == "turn_end"):
            # The watchdog already closed this turn locally; its real end is a duplicate.
            if kind == "turn_end":
                self._abandoned_tid = None
            return
        if self._stopping_tid is not None and kind in self.LATE_EVENT_KINDS:
            return
        if kind == "turn_end" and self._stopping_tid is not None:
            self._clear_stop_watch()
        pal = self._settings["palette"]
        den = self._settings["density"]
        mot = self._settings["motion"]

        if kind == "user_message":
            echoed = str(ev.get("text") or "")
            if self._pending_echo_text and echoed == self._pending_echo_text:
                # The card is already on screen from the interrupt path.
                self._pending_echo_text = ""
                return
            self._flush_stream_queues()
            self._clear_next_steps()
            self._turn_counter += 1
            tid = self._turn_counter
            self._state["turns"] = tid
            self._active_turn_id = tid
            self._active_turn_pipe = None
            self._active_prose = None
            self._prose_queue = None
            self._active_thought = None
            self._close_work_group()
            self._lane_thoughts = {}
            self._thought_queues = {}
            self._clear_live_row()
            self._last_stream_ts = time.monotonic()
            # Background clones can still be running after the previous reply.
            # Keep those lanes so a later lane_close can find them.
            self._active_lanes = {
                lid: lane for lid, lane in self._active_lanes.items() if not lane.closed
            }
            self._active_groups = {
                gid: group for gid, group in self._active_groups.items() if not group._pipe_closed
            }
            self._open_group_id = None
            self._active_codes = {}
            self._active_diffs = {}
            self._active_tools = {}
            self._turn_diffs = []
            self._turn_file_paths = []
            self._steer_cards = []
            self._turn_replies[tid] = ""
            visible, chips, block = self._visible_attachment_parts(ev.get("text") or "")
            self._turn_prompts[tid] = visible
            self._turn_blocks[tid] = block
            self._state["team"] = []
            self._clear_live_segment_maps()
            user = UserMessage(visible, turn_id=tid, stamp=ev.get("stamp") or "", allow_undo=True, attachments=chips)
            self._bind_segment(
                user,
                self._record_segment(
                    "user",
                    {"text": visible, "stamp": user._stamp, "attachments": chips},
                    turn=tid,
                ),
            )
            self._mount_to_stage(user, turn_id=tid)
            self._set_running(True)
            self._ensure_live_row()
            self._show_thinking_pulse()
            # Sending a message always brings the view back to the live end.
            self._resume_follow()
            self._log("turn", "Turn %d started" % tid)
            return

        tid = self._active_turn_id

        if kind == "thinking_delta":
            self._last_stream_ts = time.monotonic()
            self._set_activity(t("Thinking"))
            hop = int(ev.get("hop") or 0)
            aid = str(ev.get("agent_id") or "")
            role = str(ev.get("role") or ("strategist" if hop == 0 else "specialist"))
            chunk = str(ev.get("delta") or ev.get("text") or "")
            if chunk:
                if hop == 0:
                    if self._active_thought is None:
                        self._active_thought = ThoughtBlock(role="strategist", hop=0, palette_name=pal, turn_id=tid)
                        thought = self._record_segment(
                            "thought",
                            {"text": "", "role": "strategist", "hop": 0, "agent_id": aid},
                            turn=tid,
                            expanded=False,
                        )
                        self._active_thought_id = thought["id"]
                        self._bind_segment(self._active_thought, thought)
                        self._mount_work_row(
                            self._active_thought,
                            work_row_from_segment(thought),
                            tid,
                        )
                        self._thought_queues[("hop0", 0)] = RevealQueue(self._active_thought.append_delta, app=self)
                    q = self._thought_queues.get(("hop0", 0))
                    if q is not None:
                        q.feed(chunk)
                    extend_segment_text(self._segments, self._active_thought_id, chunk)
                else:
                    tb = self._lane_thoughts.get(aid)
                    if tb is None:
                        tb = ThoughtBlock(role=role, hop=hop, palette_name=pal, turn_id=tid)
                        thought = self._record_segment(
                            "thought",
                            {"text": "", "role": role, "hop": hop, "agent_id": aid},
                            turn=tid,
                            expanded=False,
                        )
                        self._lane_thought_ids[aid] = thought["id"]
                        self._bind_segment(tb, thought)
                        self._lane_thoughts[aid] = tb
                        self._thought_queues[("lane", aid)] = RevealQueue(tb.append_delta, app=self)
                        lane = self._active_lanes.get(aid)
                        if lane is not None:
                            lane.mount_child(tb)
                        else:
                            self._mount_to_turn(tb, turn_id=tid)
                    q = self._thought_queues.get(("lane", aid))
                    if q is not None:
                        q.feed(chunk)
                    extend_segment_text(self._segments, self._lane_thought_ids.get(aid), chunk)
                self._scroll_bottom()
            return

        if kind == "lane_text":
            # Specialist words stream into one dim block per lane (paced like prose),
            # instead of one row per token batch.
            self._last_stream_ts = time.monotonic()
            aid = str(ev.get("agent_id") or "")
            chunk = str(ev.get("delta") or "")
            lane = self._active_lanes.get(aid)
            if lane is not None and chunk:
                q = self._thought_queues.get(("lane_text", aid))
                if q is None:
                    q = RevealQueue(lane.append_text, app=self)
                    self._thought_queues[("lane_text", aid)] = q
                    text_seg = self._record_segment("lane_text", {"text": "", "agent_id": aid}, turn=tid)
                    self._lane_text_ids[aid] = text_seg["id"]
                q.feed(chunk)
                extend_segment_text(self._segments, self._lane_text_ids.get(aid), chunk)
                self._scroll_bottom()
            return

        if kind == "delegation_open":
            # Parallel batches get one muted group pipe; sequential lanes mount directly.
            self._active_thought = None
            parallel = str(ev.get("concurrency") or "") in ("parallel", "worktree_parallel")
            if parallel and int(ev.get("count") or 0) > 1:
                group = DelegationGroup(ev["id"], palette_name=pal, turn_id=tid)
                recorded = self._record_segment("group", {"id": ev["id"], "count": ev.get("count")}, turn=tid)
                self._group_segment_ids[ev["id"]] = recorded["id"]
                self._bind_segment(group, recorded)
                self._active_groups[ev["id"]] = group
                self._open_group_id = ev["id"]
                self._mount_to_turn(group, turn_id=tid)
            return

        if kind == "delegation_close":
            group = self._active_groups.get(ev.get("id"))
            if group is not None:
                group.finish_group()
            if self._open_group_id == ev.get("id"):
                self._open_group_id = None
            return

        if kind == "tool_start":
            self._active_thought = None
            self._set_activity(activity_label(ev.get("name"), ev.get("detail") or ""))
            row = ToolRow(ev["id"], ev["name"], ev.get("detail") or "", palette_name=pal, motion=self._settings["motion"])
            recorded = self._record_segment(
                "tool",
                {"id": ev["id"], "name": ev["name"], "detail": ev.get("detail") or "", "summary": "", "ok": True},
                turn=tid,
            )
            self._tool_segment_ids[ev["id"]] = recorded["id"]
            self._bind_segment(row, recorded)
            self._active_tools[ev["id"]] = row
            self._mount_work_row(row, work_row_from_segment(recorded), tid)
        elif kind == "tool_end":
            row = self._active_tools.pop(ev.get("id"), None)
            if row is not None:
                row.finish(ev.get("summary") or "", ok=True)
            self._set_activity(t("Thinking"))
            recorded = segment_by_id(self._segments, self._tool_segment_ids.get(ev.get("id")))
            if recorded is not None:
                recorded["data"]["summary"] = str(ev.get("summary") or "")
                recorded["data"]["ok"] = True
            if self._active_work is not None:
                self._active_work.update_last_tool(ev.get("summary") or "", ok=True)
        elif kind == "tool_error":
            row = ToolRow(
                ev.get("name") or "tool",
                ev.get("name") or "tool",
                ev.get("error") or "failed",
                palette_name=pal,
                motion=self._settings["motion"],
            )
            recorded = self._record_segment(
                "tool",
                {
                    "id": ev.get("name") or "tool",
                    "name": ev.get("name") or "tool",
                    "detail": ev.get("error") or "failed",
                    "summary": ev.get("error") or "failed",
                    "ok": False,
                },
                turn=tid,
            )
            self._bind_segment(row, recorded)
            self._mount_work_row(row, work_row_from_segment(recorded), tid)
            for open_row in list(self._active_tools.values())[-1:]:
                open_row.finish(ev.get("error") or "failed", ok=False)
            if self._active_work is not None:
                self._active_work.update_last_tool(ev.get("error") or "failed", ok=False)
        elif kind == "parallel_open":
            group = DelegationGroup(ev["group"], label=ev.get("label") or "", palette_name=pal, turn_id=tid)
            recorded = self._record_segment("group", {"id": ev["group"], "label": ev.get("label") or ""}, turn=tid)
            self._group_segment_ids[ev["group"]] = recorded["id"]
            self._bind_segment(group, recorded)
            self._active_groups[ev["group"]] = group
            self._open_group_id = ev["group"]
            self._mount_to_turn(group, turn_id=tid)
        elif kind == "lane_open":
            self._active_thought = None
            existing = self._active_lanes.get(ev["id"])
            if existing is not None:
                # A queued lane already opened; started only clears pending.
                existing.mark_started()
                recorded = segment_by_id(self._segments, self._lane_segment_ids.get(ev["id"]))
                if recorded is not None:
                    recorded["data"]["pending"] = False
                return
            parent_id = ev.get("parent")
            parent_lane = self._active_lanes.get(parent_id) if parent_id else None
            depth = (parent_lane.depth + 1) if parent_lane is not None else 0
            pending = str(ev.get("status") or "") == "pending"
            lane = LaneCard(
                ev["id"],
                ev["role"],
                ev["label"],
                depth=depth,
                palette_name=pal,
                density=den,
                motion=mot,
                turn_id=tid,
                pending=pending,
            )
            self._active_lanes[ev["id"]] = lane
            recorded = self._record_segment(
                "lane",
                {
                    "id": ev["id"],
                    "role": ev["role"],
                    "label": ev["label"],
                    "steps": [],
                    "summary": "",
                    "parent": parent_id or "",
                    "group": "",
                    "pending": pending,
                },
                turn=tid,
                expanded=den == "expanded",
            )
            self._lane_segment_ids[ev["id"]] = recorded["id"]
            self._bind_segment(lane, recorded)
            # A lane nests inside its parent lane, else inside its (or the open) group,
            # else directly in the strategist pipe. Each container is a PipeFrame, so
            # the gutter columns line up by construction at every depth.
            role = str(ev.get("role") or "").lower()
            group = self._active_groups.get(ev.get("group") or "")
            if group is None and parent_lane is None and self._open_group_id:
                open_group = self._active_groups.get(self._open_group_id)
                clone_group = str(self._open_group_id).startswith("clone-turn-")
                if open_group is not None and (not clone_group or role == "clone"):
                    group = open_group
            if parent_lane is not None:
                parent_lane.mount_child(lane)
            elif group is not None:
                group.add_lane(lane)
                recorded["data"]["group"] = group.group_id
                if len(group.lanes) > 1:
                    group.remove_class("-solo")
                    group.refresh()
            else:
                # First top-level clone of a turn opens a solo group. A second
                # clone joins it and the Parallel head appears.
                if role == "clone" and parent_lane is None:
                    group_id = "clone-turn-%s" % tid
                    group = self._active_groups.get(group_id)
                    if group is None:
                        group = DelegationGroup(group_id, palette_name=pal, turn_id=tid)
                        group.add_class("-solo")
                        recorded_group = self._record_segment("group", {"id": group_id, "count": 1}, turn=tid)
                        self._group_segment_ids[group_id] = recorded_group["id"]
                        self._bind_segment(group, recorded_group)
                        self._active_groups[group_id] = group
                        self._open_group_id = group_id
                        self._mount_to_turn(group, turn_id=tid)
                    group.add_lane(lane)
                    recorded["data"]["group"] = group_id
                    if len(group.lanes) > 1:
                        group.remove_class("-solo")
                        group.refresh()
                else:
                    self._mount_to_turn(lane, turn_id=tid)
            self._state["team"].append(
                {"id": ev["id"], "role": ev["role"], "status": ev["label"], "done": False, "depth": depth}
            )
            self._sync_rail()
        elif kind == "lane_step":
            step_text = str(ev.get("text") or "")
            words = step_text.split(None, 1)
            self._set_activity(activity_label(ev.get("toolName") or (words[0] if words else ""), ev.get("detail") or (words[1] if len(words) > 1 else step_text)))
            lane = self._active_lanes.get(ev["id"])
            if lane is not None:
                step = {
                    "text": str(ev.get("text") or ""),
                    "toolCallId": str(ev.get("toolCallId") or ""),
                    "toolName": str(ev.get("toolName") or ""),
                }
                lane.add_step(step)
                recorded = segment_by_id(self._segments, self._lane_segment_ids.get(ev["id"]))
                if recorded is not None:
                    recorded["data"].setdefault("steps", []).append(step)
                self._scroll_bottom()
        elif kind == "lane_close":
            lane = self._active_lanes.get(ev["id"])
            recorded = segment_by_id(self._segments, self._lane_segment_ids.get(ev["id"]))
            if recorded is not None:
                recorded["data"]["summary"] = str(ev.get("summary") or "")
                recorded["data"]["ok"] = bool(ev.get("ok", True))
            if lane is not None:
                q = self._thought_queues.pop(("lane_text", ev["id"]), None)
                if q is not None:
                    q.flush()
                lane.finish_lane(
                    summary=ev["summary"],
                    duration=ev["duration"],
                    actions=ev["actions"],
                    ok=ev.get("ok", True),
                )
                group = lane.parent
                while group is not None and not isinstance(group, DelegationGroup):
                    group = group.parent
                if group is not None and group.lanes and all(item.closed for item in group.lanes):
                    if not group._pipe_closed:
                        group.finish_group()
            for member in self._state["team"]:
                if member["id"] == ev["id"]:
                    member["status"] = ev["summary"]
                    member["done"] = True
                    member["ok"] = bool(ev.get("ok", True))
            self._sync_rail()
        elif kind == "parallel_fold":
            group = self._active_groups.get(ev.get("group"))
            if den != "expanded":
                for lid in ev.get("ids") or []:
                    lane = self._active_lanes.get(lid)
                    if lane is not None:
                        lane.set_folded(True)
            if group is not None:
                group.finish_group()
            if self._open_group_id == ev.get("group"):
                self._open_group_id = None
        elif kind == "prose_delta":
            self._last_stream_ts = time.monotonic()
            self._hide_thinking_pulse()
            self._active_thought = None
            if self._active_work is not None:
                self._collapse_turn_work(tid)
            chunk = ev.get("delta") or ev.get("text") or ""
            if self._active_prose is None:
                self._active_prose = ProseBlock(turn_id=tid)
                recorded = self._record_segment("prose", {"text": ""}, turn=tid)
                self._active_prose_id = recorded["id"]
                self._bind_segment(self._active_prose, recorded)
                self._mount_to_turn(self._active_prose, turn_id=tid)
                self._prose_queue = self._new_prose_queue(self._active_prose)
            if self._prose_queue is not None:
                self._prose_queue.feed(chunk)
            extend_segment_text(self._segments, self._active_prose_id, chunk)
            self._turn_replies[tid] = self._turn_replies.get(tid, "") + chunk
            self._scroll_bottom()
        elif kind == "prose_end":
            if self._prose_queue is not None:
                self._prose_queue.flush()
                self._prose_queue = None
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            self._active_prose_id = None
        elif kind == "code_open":
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            self._active_prose_id = None
            card = CodeBlockCard(ev["lang"], "", turn_id=tid)
            recorded = self._record_segment(
                "code",
                {"id": ev["id"], "lang": ev["lang"], "text": "", "path": ev.get("title") or ev.get("path") or ""},
                turn=tid,
            )
            self._code_segment_ids[ev["id"]] = recorded["id"]
            self._bind_segment(card, recorded)
            self._active_codes[ev["id"]] = card
            self._mount_to_turn(card, turn_id=tid)
        elif kind == "code_delta":
            card = self._active_codes.get(ev["id"])
            if card is not None:
                card.append_delta(ev["delta"])
                extend_segment_text(self._segments, self._code_segment_ids.get(ev["id"]), ev.get("delta"))
                self._scroll_bottom()
        elif kind == "code_end":
            card = self._active_codes.get(ev["id"])
            if card is not None:
                card.finish()
        elif kind == "diff_open":
            diff_item = {"path": ev["path"], "added": ev["added"], "removed": ev["removed"], "hunks": []}
            self._turn_diffs.append(diff_item)
            card = DiffCard(ev["path"], ev["added"], ev["removed"], [], palette_name=pal, turn_id=tid)
            recorded = self._record_segment(
                "diff",
                {"id": ev["id"], "path": ev["path"], "added": ev["added"], "removed": ev["removed"], "lines": []},
                turn=tid,
                expanded=False,
            )
            self._diff_segment_ids[ev["id"]] = recorded["id"]
            self._bind_segment(card, recorded)
            self._active_diffs[ev["id"]] = (card, diff_item)
            self._mount_to_turn(card, turn_id=tid)
        elif kind == "diff_line":
            pair = self._active_diffs.get(ev["id"])
            if pair is not None:
                card, diff_item = pair
                card.append_line(ev["line"])
                diff_item["hunks"].append(ev["line"])
                recorded = segment_by_id(self._segments, self._diff_segment_ids.get(ev["id"]))
                if recorded is not None:
                    recorded["data"].setdefault("lines", []).append(ev["line"])
                self._scroll_bottom()
        elif kind == "diff_end":
            pair = self._active_diffs.get(ev["id"])
            if pair is not None:
                pair[0].finish()
        elif kind == "file_changed":
            lines = list(ev.get("lines") or [])
            if not lines:
                lines = next((d["hunks"] for d in self._turn_diffs if d["path"] == ev["path"]), [])
            self._note_file_change(
                ev["path"],
                ev["added"],
                ev["removed"],
                lines,
                replaced=bool(ev.get("replaced")),
            )
        elif kind == "usage":
            self._state["tokens_used"] = int(ev.get("context_used", self._state["tokens_used"]))
            if ev.get("context_limit"):
                self._state["tokens_limit"] = int(ev["context_limit"])
            turn_cost = float(ev.get("turn_cost", 0.0))
            if "session_cost" in ev:
                self._state["cost_total"] = float(ev["session_cost"])
            else:
                base = sum(self._state["cost_history"][:-1]) if self._state["cost_history"] else 0.0
                if len(self._state["cost_history"]) < tid:
                    self._state["cost_history"].append(turn_cost)
                elif self._state["cost_history"]:
                    self._state["cost_history"][-1] = turn_cost
                self._state["cost_total"] = base + turn_cost
            self._sync_chips()
            self._sync_rail()
        elif kind == "question":
            self._hide_thinking_pulse()
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            req_id = ev.get("request_id")
            qkind = str(ev.get("kind") or "question")
            choices = list(ev.get("choices") or [])
            if qkind == "mode_switch":
                switch_label = t("Switch")
                stay_label = t("Stay")
                if len(choices) >= 2:
                    switch_label = str(choices[0].get("label") or switch_label)
                    stay_label = str(choices[1].get("label") or stay_label)
                elif len(ev.get("options") or []) >= 2:
                    switch_label = str(ev["options"][0])
                    stay_label = str(ev["options"][1])
                card = ModeSwitchCard(
                    ev["prompt"],
                    switch_label,
                    stay_label,
                    lambda ans, rid=req_id: self._on_question_answered(ans, rid),
                    turn_id=tid,
                )
                recorded = self._record_segment(
                    "mode_switch",
                    {"prompt": ev["prompt"], "kind": qkind, "choices": choices, "request_id": req_id},
                    turn=tid,
                )
                self._bind_segment(card, recorded)
                self._mode_switch_card = card
                self._mount_to_turn(card, turn_id=tid)
            else:
                options = choices or ev["options"]
                secret = qkind == "secret_input"
                prompt = ev["prompt"]
                if secret:
                    prompt = secret_card_prompt(ev.get("secret_name"), prompt)
                card = QuestionCard(
                    prompt,
                    options,
                    lambda ans, rid=req_id, hidden=secret: self._on_question_answered(ans, rid, secret=hidden),
                    turn_id=tid,
                    answer_with_id=(qkind == "plan_approval"),
                    secret=secret,
                    secret_name=ev.get("secret_name") or "",
                )
                self._open_question_card = card
                recorded = self._record_segment(
                    "question",
                    {
                        "prompt": ev["prompt"],
                        "kind": qkind,
                        "choices": choices,
                        "options": ev.get("options"),
                        "request_id": req_id,
                        "secret_name": ev.get("secret_name") or "",
                    },
                    turn=tid,
                )
                self._bind_segment(card, recorded)
                self._mount_to_turn(card, turn_id=tid)
        elif kind == "hotfix_wake":
            # Clones finished after the reply: a new turn starts that nobody typed.
            self._active_turn_pipe = None
            self._active_prose = None
            self._set_running(True)
            text = t("Background work finished")
            line = NoticeLine(text)
            self._bind_segment(line, self._record_segment("notice", {"text": text}, turn=tid))
            self._mount_to_turn(line, turn_id=tid)
        elif kind == "hotfix_launch_offer":
            card = LaunchOfferCard(ev.get("command"), turn_id=tid)
            self._mount_to_turn(card, turn_id=tid)
        elif kind == "hotfix_plan":
            card = PlanCard(ev.get("path"), ev.get("markdown"), palette_name=pal, turn_id=tid)
            recorded = self._record_segment(
                "plan",
                {"path": ev.get("path"), "markdown": ev.get("markdown")},
                turn=tid,
            )
            self._bind_segment(card, recorded)
            self._mount_to_turn(card, turn_id=tid)
        elif kind == "hotfix_decision":
            choice = str(ev.get("choice") or "decision")
            reason = str(ev.get("reason") or "")
            body = choice if not reason else "%s: %s" % (choice, reason)
            body = " ".join(body.split())[:200]
            notice = NoticeLine(t("Decision: %(body)s", body=body))
            self._bind_segment(notice, self._record_segment("notice", {"text": t("Decision: %(body)s", body=body)}, turn=tid))
            self._mount_to_turn(notice, turn_id=tid)
        elif kind == "hotfix_verifier_gate":
            status = str(ev.get("status") or ("passed" if ev.get("passed") else "failed"))
            defects = int(ev.get("defect_count") or len(ev.get("defects") or []))
            text = t("Verifier %(status)s (%(count)d defects)", status=status, count=defects)
            notice = NoticeLine(text)
            self._bind_segment(notice, self._record_segment("notice", {"text": text}, turn=tid))
            self._mount_to_turn(notice, turn_id=tid)
        elif kind == "hotfix_notice":
            notice = str(ev.get("text") or "")
            if notice == "Plan finished. Switched to Coder.":
                notice = t("Plan finished. Switched to Coder.")
            elif notice:
                notice = t(notice)
            line = NoticeLine(notice)
            self._bind_segment(line, self._record_segment("notice", {"text": notice}, turn=tid or 0))
            self._mount_to_stage(line)
        elif kind == "observation_spill":
            self._attach_observation_spill(ev)
        elif kind == "hotfix_artifact":
            artifact_kind = str(ev.get("kind") or "")
            artifact_id = str(ev.get("artifact_id") or "")
            if artifact_kind == "observation" or artifact_id.startswith("obs_"):
                # Direct UI feeds (smoke, older bridges) still send the raw event.
                self._attach_observation_spill(ev)
                return
            title = str(ev.get("title") or ev.get("path") or t("Artifact"))
            content = str(ev.get("content") or ev.get("summary") or "")
            card = ArtifactCard(title, content, turn_id=tid)
            self._bind_segment(card, self._record_segment("artifact", {"title": title, "content": content}, turn=tid))
            self._mount_to_turn(card, turn_id=tid)
        elif kind == "hotfix_next_steps":
            kept = []
            for step in ev.get("steps") or []:
                if isinstance(step, dict):
                    if str(step.get("label") or "").strip():
                        kept.append(step)
                elif str(step).strip():
                    kept.append(str(step))
            self._pending_next_steps = kept
        elif kind == "steer_open":
            running = [lane.role for lane in self._active_lanes.values() if not lane.closed]
            card = SteerCard(ev.get("text") or "", running_roles=running, turn_id=tid)
            recorded = self._record_segment("steer", {"text": ev.get("text") or "", "reply": ""}, turn=tid)
            self._steer_segment_id = recorded["id"]
            self._bind_segment(card, recorded)
            self._steer_cards.append(card)
            self._mount_to_turn(card, turn_id=tid)
        elif kind == "steer_received":
            card = self._steer_card_for(str(ev.get("text") or ""))
            if card is not None:
                card.mark_received()
        elif kind == "steer_delta":
            self._last_stream_ts = time.monotonic()
            if self._active_work is not None:
                self._collapse_turn_work(tid)
            card = self._steer_reply_card()
            chunk = str(ev.get("delta") or "")
            if card is not None and chunk:
                key = ("steer", id(card))
                q = self._thought_queues.get(key)
                if q is None:
                    q = RevealQueue(card.reply_block().append_delta, app=self)
                    self._thought_queues[key] = q
                q.feed(chunk)
                card = self._steer_reply_card()
                steer_id = getattr(card, "segment_id", None) if card is not None else self._steer_segment_id
                extend_segment_text(self._segments, steer_id, chunk, key="reply")
                self._scroll_bottom()
        elif kind == "steer_reply_end":
            card = self._steer_reply_card()
            if card is not None:
                q = self._thought_queues.pop(("steer", id(card)), None)
                if q is not None:
                    q.flush()
                card.finish_reply(decision=str(ev.get("decision") or "continue"), text=str(ev.get("text") or ""))
        elif kind == "turn_end":
            # Reply text the stream never delivered (a non-streamed final call) is
            # revealed at the normal pace first; this same event then waits at the head
            # of the backlog and closes the turn once that text is written.
            missing = ""
            if not ev.get("_reply_fed") and ev.get("status") != "Stopped":
                missing = self._unrevealed_reply(tid, ev.get("reply"))
            if missing:
                if self._active_prose is None:
                    self._active_prose = ProseBlock(turn_id=tid)
                    recorded = self._record_segment("prose", {"text": ""}, turn=tid)
                    self._active_prose_id = recorded["id"]
                    self._bind_segment(self._active_prose, recorded)
                    self._mount_to_turn(self._active_prose, turn_id=tid)
                    self._prose_queue = self._new_prose_queue(self._active_prose)
                self._hide_thinking_pulse()
                self._prose_queue.feed(missing)
                extend_segment_text(self._segments, self._active_prose_id, missing)
                self._turn_replies[tid] = self._turn_replies.get(tid, "") + missing
                self._ui_backlog.insert(0, dict(ev, _reply_fed=True))
                return
            self._flush_stream_queues()
            self._prose_queue = None
            self._thought_queues = {}
            self._clear_live_row()
            self._active_thought = None
            self._collapse_turn_work(tid)
            self._split_open_thoughts()
            self._lift_written_next_steps(ev, tid)
            if self._active_prose is not None:
                self._active_prose.finish()
                self._active_prose = None
            self._active_prose_id = None
            reply = getattr(self, "server_reply_if_attached", None)
            if callable(reply):
                reply(self._turn_replies.get(tid) or ev.get("reply") or "")
            # Older long replies collapse once this turn leaves the recent window.
            for block in self.query(ProseBlock):
                block.apply_collapse()
            if ev.get("error"):
                text = t("Error: %(detail)s", detail=str(ev["error"]))
                notice = NoticeLine(text)
                self._bind_segment(notice, self._record_segment("notice", {"text": text}, turn=tid))
                self._mount_to_turn(notice, turn_id=tid)
            turn_cost = float(ev.get("turn_cost", 0.0))
            if "session_cost_known" in ev:
                self._state["session_cost_known"] = bool(ev.get("session_cost_known"))
            if turn_cost and (len(self._state["cost_history"]) < tid):
                self._state["cost_history"].append(turn_cost)
                self._state["cost_total"] = sum(self._state["cost_history"])
            self._set_running(False)
            for heat in self.query("#neo-heatline"):
                heat.finish_run(ok=bool(ev.get("ok", True)))
            # Any lane or group still open (abort, error) is closed so every curve ends.
            stopped = str(ev.get("status") or "") == "Stopped" or not bool(ev.get("ok", True))
            for lane in self._active_lanes.values():
                if lane.closed:
                    continue
                # A clone can keep working after the Strategist replies. Leave it
                # open unless the person stopped the turn.
                if str(lane.role or "").lower() == "clone" and not stopped:
                    continue
                lane.finish_lane(summary=str(ev.get("status") or "stopped").lower(), ok=False)
            for member in self._state["team"]:
                if not member["done"]:
                    member["done"] = True
                    member["ok"] = False
            for group in self._active_groups.values():
                if group._pipe_closed:
                    continue
                still_running = any(not item.closed for item in group.lanes)
                if still_running and not stopped:
                    continue
                group.finish_group()
            self._open_group_id = None
            checkpoint_id = self._turn_checkpoint()
            footer = TurnFooter(
                checkpoint_id=checkpoint_id,
                files=list(getattr(self, "_turn_file_paths", []) or []),
                status=ev["status"],
                duration=ev["duration"],
                turn_cost=turn_cost or (self._state["cost_history"][-1] if self._state["cost_history"] else 0.0),
                session_cost=self._state["cost_total"],
                trace_id=ev.get("trace_id") or "",
                ok=bool(ev.get("ok", True)),
                palette_name=pal,
                turn_id=tid,
                allow_fork=self._engine is not None and hasattr(self._engine, "fork"),
                turn_cost_known=bool(ev.get("turn_cost_known", True)),
                session_cost_known=bool(ev.get("session_cost_known", self._state.get("session_cost_known", True))),
            )
            # The footer is the strategist pipe's tail row, so the curve closes on it.
            pipe = self._ensure_turn_pipe(turn_id=tid)
            self._bind_segment(
                footer,
                self._record_segment(
                    "footer",
                    {
                        "status": ev.get("status") or "Done",
                        "duration": ev.get("duration"),
                        "turn_cost": turn_cost,
                        "session_cost": self._state["cost_total"],
                        "trace_id": ev.get("trace_id") or "",
                        "ok": bool(ev.get("ok", True)),
                        "turn_cost_known": bool(ev.get("turn_cost_known", True)),
                        "session_cost_known": bool(ev.get("session_cost_known", self._state.get("session_cost_known", True))),
                        "checkpoint_id": checkpoint_id,
                        "files": list(getattr(self, "_turn_file_paths", []) or []),
                    },
                    turn=tid,
                ),
            )
            self._close_turn_pipe(
                pipe,
                footer,
                list(getattr(self, "_turn_file_paths", []) or []),
                ev.get("status") or "Done",
                bool(ev.get("ok", True)),
            )
            self._active_turn_pipe = None
            steps = self._pending_next_steps
            self._pending_next_steps = []
            # A turn still waiting on a question card is not finished, so it gets no chips.
            if steps and ev.get("ok", True) and not ev.get("suspended"):
                chips = NextStepChips(steps, self._pick_next_step, turn_id=tid)
                self._bind_segment(chips, self._record_segment("next_steps", {"steps": list(steps)}, turn=tid))
                chips = self._mount_to_stage(chips, turn_id=tid)
                self._next_step_chips = chips
                self.call_after_refresh(lambda: self._report_chips_shown(chips, steps))
            self._sync_chips()
            self._sync_rail()
            self._log("turn", "Turn %d finished (%s)" % (tid, ev["status"]))
            # The finished turn may have grown past a buffer, so hand the band one
            # slice after this event is fully handled.
            self.schedule_transcript_window()
        elif kind == "mode_changed":
            self._refresh_from_engine()
            self._sync_chips()
            self._sync_rail()
            spec = get_mode_spec(ev.get("mode") or self._state["mode"])
            text = t("Mode: %(label)s - %(summary)s", label=spec["label"], summary=t(spec["summary"]))
            line = NoticeLine(text)
            self._bind_segment(line, self._record_segment("notice", {"text": text}, turn=0))
            self._mount_to_stage(line)
        elif kind in ("model_changed", "thinking_level_changed", "workspace_changed"):
            previous_thinking = str(self._state.get("thinking") or "")
            self._refresh_from_engine()
            if kind == "model_changed" and isinstance(ev.get("current"), dict):
                self._apply_current_model(ev["current"])
            self._sync_chips()
            self._sync_rail()
            if kind == "model_changed":
                moved = str(self._state.get("thinking") or "")
                if previous_thinking and moved and moved != previous_thinking:
                    text = t("Thinking is now %(level)s on this model.", level=moved)
                    line = NoticeLine(text)
                    self._bind_segment(line, self._record_segment("notice", {"text": text}, turn=0))
                    self._mount_to_stage(line)
                self._vision_refused = set()
                self._certify_active_model_if_needed()
        elif kind == "theme_changed":
            # The sender already saved its choice; only follow it here.
            self._set_palette(ev.get("theme"), persist=False)
        elif kind == "session_changed":
            before = self._state.get("session_id")
            self._refresh_from_engine()
            # A rename sends this event too, and must not close an open edit.
            if self._state.get("session_id") != before:
                self._end_edit()
            self._rebuild_history()
            self._sync_chips()
            self._sync_rail()
        elif kind == "harness_switch":
            self._on_harness_switch(ev)

    def _steer_card_for(self, text):
        """Return the oldest not-yet-received steer card (preferring one whose text matches)."""
        waiting = [card for card in self._steer_cards if not card.received]
        for card in waiting:
            if card.text.strip() == text.strip():
                return card
        return waiting[0] if waiting else None

    def _steer_reply_card(self):
        """Return the steer card a side reply belongs to: the newest received one still open.

        One side reply answers every steer drained together, so it attaches to the last
        of them. Falls back to the newest open card when ``steering_applied`` never came.
        """
        open_cards = [card for card in self._steer_cards if not card.reply_done]
        received = [card for card in open_cards if card.received]
        if received:
            return received[-1]
        return open_cards[-1] if open_cards else None

    def _unrevealed_reply(self, tid, reply):
        """Return the part of turn ``tid``'s final ``reply`` that never reached the screen.

        - Nothing was streamed: the whole reply.
        - The open prose block holds an exact prefix of the reply: the missing suffix.
        - Earlier hops streamed prose, but the final reply is not among it (its last
          call was not streamed): the whole reply, as a new block.
        - Otherwise the reply is already on screen: nothing. Comparison ignores
          whitespace and checks the reply's opening, so a reformatted copy of text
          that did stream is never shown twice.
        """
        text = str(reply or "")
        if not text.strip():
            return ""
        streamed = self._turn_replies.get(tid, "")
        if not streamed.strip():
            return text
        if self._active_prose is not None:
            shown = self._active_prose.plain_text()
            if shown and text.startswith(shown):
                return text[len(shown):]
        flat_streamed = " ".join(streamed.split())
        flat_reply = " ".join(text.split())
        if flat_reply in flat_streamed or flat_reply[:80] in flat_streamed:
            return ""
        if self._active_prose is not None:
            return ""
        return text

    def _lift_written_next_steps(self, ev, tid):
        """Turn a next-steps list at the end of the reply into the clickable rows.

        Runs at ``turn_end`` before the prose settles, and only when the turn finished
        cleanly and the agent did not already offer steps through the tool.
        """
        if self._active_prose is None or self._pending_next_steps:
            return
        if not ev.get("ok", True) or ev.get("suspended"):
            return
        body, steps = split_trailing_next_steps(self._active_prose.plain_text())
        if not steps:
            return
        self._active_prose.set_text(body)
        self._turn_replies[tid] = split_trailing_next_steps(self._turn_replies.get(tid, ""))[0]
        self._pending_next_steps = steps

    def _pick_next_step(self, step):
        """Run a direct app action at once, or switch mode and send the chip label."""
        from hotfix_coder.neo_v7.model import next_step_action

        action, arg = next_step_action(step)
        if action:
            self.run_app_action(action, arg)
            return
        label = step
        mode = ""
        if isinstance(step, dict):
            label = str(step.get("label") or "")
            mode = str(step.get("mode") or "")
        if mode and self._engine is not None and hasattr(self._engine, "set_mode"):
            self._engine.set_mode(mode)
        self._submit_prompt(label)

    def _stay_on_mode_switch(self):
        """Close an open mode offer because the person typed a new message.

        The typed message itself is the stay: the engine treats any answer other
        than the switch id as declining, and that message is what the agent reads.
        """
        card = self._mode_switch_card
        self._mode_switch_card = None
        if card is None or not card.is_attached or card._answered:
            return
        card._answered = True
        for button in card.query(Button):
            button.disabled = True

    def _close_question_card(self):
        """Disable the open question card, if one is still on screen."""
        card = self._open_question_card
        self._open_question_card = None
        if card is not None and card.is_attached:
            card.close()

    def _on_question_answered(self, answer, request_id=None, secret=False):
        """Forward question/approval answer to ``SessionEngine`` or fixture.

        A ``secret`` answer is a key: the transcript and the log record only that
        one was entered, and the value goes to the engine alone.
        """
        self._mode_switch_card = None
        self._open_question_card = None
        shown = t("Key entered") if secret else answer
        text = "Selected: " + shown
        user = UserMessage(text, turn_id=self._active_turn_id)
        self._bind_segment(
            user,
            self._record_segment("user", {"text": text, "stamp": user._stamp}, turn=self._active_turn_id),
        )
        self._mount_to_stage(user, turn_id=self._active_turn_id)
        self._log("question", "Answered: " + shown)
        if self._engine is not None and hasattr(self._engine, "answer"):
            self._engine.answer(answer, request_id=request_id)
        else:
            self._replayer.resume()

    def copy_to_clipboard(self, text):
        """Copy ``text`` via OSC 52 (remote-friendly) and the OS clipboard tool (local-reliable).

        Every copy path funnels through here: Copy buttons, Copy Chat, and the composer's
        Cut/Copy keys (``TextArea`` calls ``app.copy_to_clipboard``). Headless runs (tests,
        screenshot capture) skip the native tool so they never overwrite the real clipboard.
        """
        super().copy_to_clipboard(text)
        if not self.is_headless:
            copy_native_clipboard(text)

    def copy_text_with_toast(self, text, toast_msg):
        """Copy ``text`` to clipboard and show a short confirmation toast."""
        self.copy_to_clipboard(str(text))
        self.notify(toast_msg)

    def fork_from(self, turn_id):
        """Copy the chat through exchange ``turn_id`` into a new session and open it in a new window.

        The engine saves the copy (``SessionEngine.fork``); a new terminal window then
        runs ``python -m hotfix_coder neo-v7 --resume <id>`` in the session's folder. When
        no terminal can be opened, the command is copied to the clipboard instead so the
        person can paste it into any terminal. This session is never changed.
        """
        if self._engine is None or not hasattr(self._engine, "fork"):
            self.notify(t("Forking needs a live session."), severity="warning")
            return
        if not has_turn(self._segments, turn_id):
            self.notify(t("Fork failed: %(detail)s", detail="turn is not in this chat"), severity="error")
            return
        try:
            result = self._engine.fork(int(turn_id))
        except Exception as exc:
            self.notify(t("Fork failed: %(detail)s", detail=exc), severity="error")
            return
        cwd = self._session_cwd()
        argv = neo_argv("--resume", result["session_id"])
        ok, detail = self._open_terminal(argv, cwd)
        self._log("fork", "Turn %s -> %s (%s)" % (turn_id, result["session_id"], detail))
        if ok:
            self.notify(t("Forked into a new %(app)s window.", app=detail))
            return
        self._copy_window_command(argv, cwd, t("Fork saved. No terminal opened; its command is copied."))

    def confirm_new_chat(self):
        """Ask before starting a new chat, unless this chat is still empty."""
        if not self._chat_has_messages():
            self.new_chat_here()
            return
        self.push_screen(NewChatConfirmModal(motion=self._settings["motion"]), self._on_new_chat_choice)

    def open_new_chat_menu(self):
        """Open the same New Chat dialog as the plus icon."""
        self.confirm_new_chat()

    def _chat_has_messages(self):
        """Return True when this chat already has a person message."""
        return bool(self._turn_prompts)

    def _on_new_chat_choice(self, choice):
        """Start here, open a new window, or leave the chat alone."""
        if choice == "here":
            self.new_chat_here()
        elif choice == "window":
            self.new_chat_in_window()

    def open_menu_modal(self):
        """Open the Menu of every action, with Logs last."""
        items = []
        from hotfix_coder.neo_v7.tokens import actions_with_live_keys

        for row in actions_with_live_keys(self._keymap):
            if row["id"] == "info":
                continue
            hint = t(row["hint"])
            if row.get("keys"):
                hint = hint + "  " + row["keys"]
            items.append(
                {
                    "id": row["id"],
                    "label": t(row["label"]),
                    "hint": hint,
                    "on_select": lambda item, action_id=row["id"]: self.run_app_action(action_id),
                }
            )
        self.push_screen(OptionPickerModal(t("Menu"), items, motion=self._settings["motion"]))

    def run_app_action(self, action_id, arg=""):
        """Run one registry action. The menu, slash commands, and later the agent all land here."""
        action_id = str(action_id or "")
        arg = str(arg or "").strip()
        if action_id == "new-chat":
            self.confirm_new_chat()
        elif action_id == "history":
            self.open_resume_modal()
        elif action_id == "rename":
            if arg:
                self._commit_header_rename(arg)
            else:
                self._begin_header_rename()
        elif action_id == "save-chat":
            if arg == "copy":
                self.copy_full_chat()
            else:
                self.open_save_chat_menu()
        elif action_id == "review":
            self.open_review_modal()
        elif action_id == "workspace":
            command = "/cd %s" % arg if arg else "/cd"
            if self._engine is not None and hasattr(self._engine, "handle_slash"):
                res = self._engine.handle_slash(command)
                msg = res.get("output") if isinstance(res, dict) else str(res or "")
                if msg:
                    self._mount_to_stage(NoticeLine(msg))
                self._refresh_from_engine()
        elif action_id == "routines":
            self.open_routines()
        elif action_id == "server":
            self.open_server()
        elif action_id == "model":
            self.open_model_modal()
        elif action_id == "mode":
            self.open_mode_modal()
        elif action_id == "thinking":
            self.open_think_modal()
        elif action_id == "harness":
            self.open_harness_modal()
        elif action_id == "settings":
            tab = "tab-keys" if arg == "keys" else "tab-model"
            self.open_settings_modal(initial_tab=tab)
        elif action_id == "shortcuts":
            self.open_shortcuts_modal()
        elif action_id == "help":
            from hotfix_coder.neo_v7.tokens import actions_with_live_keys

            self._mount_to_stage(NoticeLine(format_help_text(actions_with_live_keys(self._keymap))))
        elif action_id == "info":
            self._mount_to_stage(NoticeLine(format_info_report(self._info_facts())))
        elif action_id == "hyperlog":
            self._show_hyperlog(arg)
        elif action_id == "logs":
            self.open_logs_modal()
        elif action_id == "dictation":
            self.open_dictation_setup()
        elif action_id == "theme":
            self._run_theme_command(arg)

    def _handle_local_slash(self, text):
        """Handle interface slash commands. Return True when the harness should not see them."""
        raw = str(text or "").strip()
        if not raw.startswith("/"):
            return False
        words = raw.split()
        command = words[0].lower()
        arg = " ".join(words[1:]).strip()
        if command in ("/sessions", "/resume", "/history"):
            self.run_app_action("history")
            return True
        if command == "/new":
            self.run_app_action("new-chat")
            return True
        if command in ("/name", "/rename"):
            self.run_app_action("rename", arg)
            return True
        if command in ("/save", "/export"):
            self.run_app_action("save-chat")
            return True
        if command == "/copy":
            self.run_app_action("save-chat", "copy")
            return True
        if command == "/theme":
            self.run_app_action("theme", arg)
            return True
        if command == "/keys":
            self.run_app_action("settings", "keys")
            return True
        if command == "/settings":
            self.run_app_action("settings")
            return True
        if command == "/model" and not arg:
            self.run_app_action("model")
            return True
        if command == "/mode" and not arg:
            self.run_app_action("mode")
            return True
        if command == "/thinking" and not arg:
            self.run_app_action("thinking")
            return True
        if command in ("/harness", "/engine") and not arg:
            self.run_app_action("harness")
            return True
        if command == "/help":
            self.run_app_action("help")
            return True
        if command == "/hyperlog":
            self.run_app_action("hyperlog", arg)
            return True
        if command == "/info":
            self.run_app_action("info")
            return True
        if command in ("/voice", "/dictation"):
            self.run_app_action("dictation")
            return True
        return False

    def _run_theme_command(self, arg):
        """Open Appearance, cycle themes, or set a Neo palette by name."""
        name = str(arg or "").strip().lower()
        if not name:
            self.open_settings_modal(initial_tab="tab-appearance")
            return
        if name == "next":
            self.action_cycle_theme()
            return
        if name in PALETTES:
            self._set_palette(name)
            return
        names = ", ".join(PALETTES)
        self._mount_to_stage(NoticeLine(t("Unknown theme. Use one of: %(names)s", names=names)))

    def _info_facts(self):
        """Gather the short ``/info`` facts from the live engine and settings."""
        from hotfix_coder.environment_notice import environment_facts
        from hotfix_harness.config import hotfix_home
        import sys
        import textual

        facts = {}
        try:
            facts.update(environment_facts(self._engine) if self._engine is not None else {})
        except Exception:
            facts = {}
        home = ""
        try:
            home = hotfix_home()
        except Exception:
            home = ""
        search = t("not saved")
        try:
            from hotfix_harness.sovereignty.secrets import get_secret

            if get_secret("BRAVE_API_KEY"):
                search = t("saved")
        except Exception:
            pass
        mcp = "0"
        skills = "0"
        try:
            lister = getattr(self._engine, "list_capabilities", None)
            listed = lister() if callable(lister) else {}
            listed = listed or {}
            mcp = str(len(listed.get("mcp_servers") or []))
            skills = str(len(listed.get("skills") or []))
        except Exception:
            pass
        return {
            "coder_version": facts.get("coder_version") or "",
            "harness_label": facts.get("harness_label") or "",
            "harness_id": facts.get("harness_id") or "",
            "provider": facts.get("provider") or self._state.get("provider") or "",
            "model": facts.get("model") or self._state.get("model") or "",
            "thinking": facts.get("thinking") or self._state.get("thinking") or "",
            "mode": self._state.get("mode") or "",
            "workspace": self._state.get("cwd") or "",
            "home": home,
            "settings": (home.rstrip("/") + "/settings.json") if home else "",
            "chats": self._export_folder(),
            "language": self._settings.get("language") or "",
            "theme": self._settings.get("palette") or "",
            "python": sys.version.split()[0],
            "textual": getattr(textual, "__version__", ""),
            "search_key": search,
            "mcp": mcp,
            "skills": skills,
        }

    def command_list_open(self):
        """Return True when the slash command list is visible."""
        for widget in self.query("#neo-command-list"):
            return bool(widget.display and widget.current())
        return False

    def handle_command_list_key(self, key):
        """Move, complete, run, or close the slash command list. Return True when handled."""
        lists = list(self.query("#neo-command-list"))
        if not lists or not lists[0].display:
            return False
        widget = lists[0]
        if key == "up":
            widget.move(-1)
            return True
        if key == "down":
            widget.move(1)
            return True
        if key == "escape":
            widget.set_rows([])
            return True
        row = widget.current()
        if row is None:
            return False
        comp = self.query_one("#neo-composer", NeoComposer)
        if key == "tab":
            comp.load_text(row["command"] + " ")
            widget.set_rows([])
            return True
        if key == "enter":
            widget.set_rows([])
            self._send_from_composer(row["command"])
            return True
        return False

    def _sync_command_list(self):
        """Show matching slash commands while the composer starts with ``/``."""
        lists = list(self.query("#neo-command-list"))
        if not lists:
            return
        try:
            text = self.query_one("#neo-composer", NeoComposer).text
        except Exception:
            return
        rows = filter_app_commands(text, APP_ACTIONS, MODES)
        lists[0].set_rows(rows)

    def on_text_area_changed(self, event):
        """Refresh the slash list as the composer text changes."""
        if getattr(event.text_area, "id", "") == "neo-composer":
            self._sync_command_list()

    def _sync_header_icons(self):
        """Hide every right-hand icon except Settings when the window is too narrow."""
        width = int(self.size.width or 80)
        stack = getattr(self, "_screen_stack", None)
        if not stack:
            return
        chat_icons = list(stack[0].query(".neo-hdr-btn"))
        labels = [str(icon.label) for icon in chat_icons]
        collapsed = header_icons_collapsed(width, header_badge_label(running_harness(self._engine)["label"]), labels)
        for header in self._each_header():
            for icon in header.query(".neo-hdr-btn"):
                icon.display = (not collapsed) or icon.id == "neo-settings-btn"

    def new_chat_here(self):
        """Start a fresh chat in this window, unless a turn is still running.

        A running turn belongs to this chat, so it is left alone and the person is
        told to stop it first.
        """
        if self._state.get("running"):
            self.notify(t("Stop the current turn first, then start a new chat."), severity="warning")
            return
        self._new_session()

    def new_chat_in_window(self):
        """Open a fresh chat with the running harness in a new terminal window.

        The new window gets its own session id. Without one the command line uses the
        session named ``default``, and two windows would save over each other.
        """
        cwd = self._session_cwd()
        harness_id = running_harness(self._engine)["id"]
        argv = neo_argv("--harness", harness_id, "--session", new_session_id())
        ok, detail = self._open_terminal(argv, cwd)
        self._log("new-chat", "New window (%s)" % detail)
        if ok:
            self.notify(t("Opened a new chat in a %(app)s window.", app=detail))
            return
        self._copy_window_command(argv, cwd, t("No terminal opened; the command for a new chat is copied."))

    def _session_cwd(self):
        """Return the folder this chat works in, which a new window should start in."""
        session = getattr(self._engine, "session", None)
        return str(getattr(session, "cwd", "") or self._state.get("cwd") or os.getcwd())

    def _copy_window_command(self, argv, cwd, message):
        """Copy the shell command for a window that could not be opened, and say so."""
        command = "cd %s && %s" % (shlex.quote(cwd), shlex.join(argv))
        self.copy_text_with_toast(command, message)

    def _open_terminal(self, argv, cwd):
        """Open ``argv`` in a new terminal window the size of this one (tests override this)."""
        size = (self.size.width, self.size.height)
        return open_terminal_window(argv, cwd, size=size)

    def _ensure_scratch_folder(self):
        """Create ``<HOTFIX_HOME>/scratch/`` so the agent has a place for temporary files."""
        from hotfix_harness.config import hotfix_home

        try:
            os.makedirs(os.path.join(hotfix_home(), "scratch"), exist_ok=True)
        except OSError:
            # A read-only home still lets the chat run. Scratch writes fail later.
            return

    def reveal_file(self, path):
        """Show ``path`` in the system file manager (playtests override this)."""
        from hotfix_coder.neo_v7.kit import full_file_path, reveal_in_file_manager

        return reveal_in_file_manager(full_file_path(path, self._state.get("cwd")))

    def _close_turn_pipe(self, pipe, footer, files, status, ok):
        """Close ``pipe`` with ``footer``, and a Files line above it when the turn changed files."""
        paths = [str(path) for path in (files or []) if str(path or "").strip()]
        if paths:
            pipe.mount_block(FileLinksLine(paths, cwd=self._state.get("cwd") or "."))
        pipe.close_turn(status, ok=ok, footer=footer)

    def copy_turn_reply(self, turn_id):
        """Copy the agent prose for ``turn_id`` from the transcript model."""
        reply = reply_text_for_turn(self._segments, turn_id).strip()
        if reply:
            self.copy_text_with_toast(reply, t("Reply copied"))
        else:
            self.notify(t("Nothing to copy for this turn"))

    def copy_user_message(self, segment_id):
        """Copy one user segment from the transcript model.

        ``segment_id`` names the card that was clicked. A turn can hold the opening
        message and a later ``Selected:`` answer, so the turn number is not enough.
        """
        text = user_text_for_segment(self._segments, segment_id)
        if text:
            self.copy_text_with_toast(text, t("Message copied"))
        else:
            self.notify(t("Nothing to copy for this turn"))

    def copy_prose_segment(self, segment_id):
        """Copy one prose segment from the transcript model."""
        text = prose_text_for_segment(self._segments, segment_id)
        if text:
            self.copy_text_with_toast(text, t("Reply copied"))
        else:
            self.notify(t("Nothing to copy for this turn"))

    def chat_markdown(self):
        """Return the whole conversation as Markdown, or ``""`` when it is empty.

        A live engine supplies ``transcript_markdown()``. Without that transcript,
        the text is built from the transcript model, never from widgets. Copy and
        Save as Markdown share this so both give the same text.
        """
        if self._engine is not None and hasattr(self._engine, "transcript_markdown"):
            try:
                text = str(self._engine.transcript_markdown() or "").strip()
                if text:
                    from hotfix_coder.environment_notice import strip_environment_notices_from_transcript
                    from hotfix_coder.neo_v7.attachments import strip_attachment_blocks_from_transcript

                    text = strip_environment_notices_from_transcript(text)
                    return strip_attachment_blocks_from_transcript(text)
            except Exception:
                pass
        return copy_chat_from_model(self._segments)

    def copy_full_chat(self):
        """Copy the full conversation (``chat_markdown``)."""
        text = self.chat_markdown()
        if not text:
            self.notify(t("Chat is empty"))
            return
        self.copy_text_with_toast(text, t("Full chat copied"))

    def open_save_chat_menu(self):
        """Offer to copy this chat or to save it as a file.

        The full record is offered only when the running harness can export it.
        """
        folder = _shorten_home(self._export_folder())
        items = [
            {
                "id": "copy",
                "label": t("Copy to clipboard"),
                "hint": t("The whole chat, as Markdown."),
                "on_select": lambda item: self.copy_full_chat(),
            },
            {
                "id": "markdown",
                "label": t("Save as Markdown"),
                "hint": t("A readable file in %(folder)s.", folder=folder),
                "on_select": lambda item: self.save_chat_markdown(),
            },
        ]
        if hasattr(self._engine, "export_metadata_json"):
            items.append(
                {
                    "id": "json",
                    "label": t("Save full record (JSON)"),
                    "hint": t("Everything, including tool output, in %(folder)s. Check it before sharing.", folder=folder),
                    "on_select": lambda item: self.save_chat_record(),
                }
            )
        self.push_screen(OptionPickerModal(t("Save Chat"), items, motion=self._settings["motion"]))

    def save_chat_markdown(self):
        """Save the conversation as a Markdown file and show its full path."""
        text = self.chat_markdown()
        if not text:
            self.notify(t("Chat is empty"))
            return
        try:
            path = write_export(self._export_folder(), self._state.get("session_name"), "md", text + "\n")
        except OSError as exc:
            self.notify(t("Could not save the chat: %(detail)s", detail=exc), severity="error")
            return
        self.notify(t("Saved to %(path)s", path=path), timeout=10)

    def save_chat_record(self):
        """Save everything the engine knows about this chat as JSON, off the UI thread.

        The record can be large, so building and writing it must not freeze typing.
        """
        if not self.chat_markdown():
            self.notify(t("Chat is empty"))
            return
        engine = self._engine
        folder = self._export_folder()
        name = self._state.get("session_name")

        def _save():
            try:
                text = engine.export_metadata_json(client_versions=client_versions())
                path = write_export(folder, name, "json", text + "\n")
            except Exception as exc:
                message = t("Could not save the chat: %(detail)s", detail=exc)
                self.call_from_thread(self.notify, message, severity="error")
                return
            self.call_from_thread(self.notify, t("Saved to %(path)s", path=path), timeout=10)

        self.run_worker(_save, thread=True, group="save-chat")

    def _export_folder(self):
        """Return the folder saved chats go to (tests and playtests override this)."""
        return export_folder()

    def quote_into_composer(self, text):
        """Insert a markdown blockquote of ``text`` into the composer."""
        lines = ["> " + line for line in str(text).splitlines()[:4]]
        comp = self.query_one("#neo-composer", NeoComposer)
        comp.insert("\n".join(lines) + "\n\n")
        comp.focus()

    def undo_last_turn(self):
        """Rail Undo: undo the most recent person message (same path as a message's Undo)."""
        if self._turn_counter:
            self.undo_from(self._turn_counter)
        else:
            self.notify(t("Nothing to undo"))

    def open_review_modal(self, initial_path=None):
        """Open the centered Review Changes modal."""
        self.push_screen(
            ReviewModal(
                self._state["files"],
                initial_path=initial_path,
                palette_name=self._settings["palette"],
                motion=self._settings["motion"],
            )
        )

    def open_mode_modal(self):
        """Open the Mode picker as a navigable table: Mode, Promise, and Current columns.

        Up/Down moves the row cursor, Enter (or a click) switches mode, and typing filters.
        ``TablePickerModal`` stays the mode, session, and harness picker. The model picker is ``ModelPickerModal``.
        """
        active = canonical_mode(self._state["mode"])
        rows = []
        for m in MODES:
            label = m["label"]
            promise = t(m.get("promise") or m.get("hint") or "")
            current = t("Current").lower() if m["id"] == active else ""
            rows.append({"id": m["id"], "cells": [label, promise, current]})
        self.push_screen(
            TablePickerModal(
                t("Select Mode"),
                [t("Mode"), t("Promise"), t("Current")],
                rows,
                active_id=active,
                on_select=lambda row: self._set_mode(row["id"]),
                motion=self._settings["motion"],
            )
        )

    def action_cycle_mode(self):
        """Shift+Tab shortcut to cycle to the next interaction mode."""
        ids = [m["id"] for m in MODES]
        cur = canonical_mode(self._state["mode"])
        idx = ids.index(cur) if cur in ids else 0
        nxt = ids[(idx + 1) % len(ids)]
        self._set_mode(nxt)

    def _model_picker_maps(self, catalog):
        """Build the provider list and per-provider model rows for ``ModelPickerModal``.

        Named cloud providers keep the setup order. Local servers and custom
        providers follow, each by short name. The current route is always present.
        """
        short_names = {}
        try:
            from hotfix_harness.llm_factory import load_models_catalog

            cwd = None
            home_dir = None
            if self._engine is not None and getattr(self._engine, "session", None) is not None:
                cwd = getattr(self._engine.session, "cwd", None)
                home_dir = getattr(self._engine.session, "home_dir", None)
            packed = load_models_catalog(home_dir=home_dir, cwd=cwd)
            for provider_id, entry in packed.items():
                short_names[str(provider_id)] = str(entry.get("shortName") or entry.get("name") or provider_id)
        except Exception:
            short_names = {}

        models = {}
        meta = {}
        for item in catalog or []:
            try:
                from hotfix_harness.onboarding import filter_chat_models, model_outputs_images
            except Exception:
                filter_chat_models = None
                model_outputs_images = None
            model_id = str(item.get("id") or item.get("model") or "")
            if callable(model_outputs_images) and model_outputs_images(model_id, [item]):
                continue
            if callable(filter_chat_models) and model_id and not filter_chat_models([item]):
                continue
            row = _model_picker_row(item)
            if row is None:
                continue
            provider_id = row["provider"]
            models.setdefault(provider_id, []).append(row)
            if provider_id not in meta:
                meta[provider_id] = {
                    "id": provider_id,
                    "shortName": short_names.get(provider_id) or row.get("shortName") or provider_id,
                    "is_local": bool(item.get("is_local")),
                    "certified": False,
                }
            if item.get("certified"):
                meta[provider_id]["certified"] = True
        current = (str(self._state.get("provider") or "openrouter"), str(self._state.get("model") or ""))
        if current[1] and current[0] not in models:
            models[current[0]] = []
            meta[current[0]] = {
                "id": current[0],
                "shortName": short_names.get(current[0]) or current[0],
                "is_local": bool(self._state.get("is_local")),
            }
        current_id = _model_row_id(current[0], current[1])
        if current[1] and current_id not in set(row["id"] for row in models.get(current[0]) or []):
            extra = _model_picker_row({
                "provider": current[0],
                "id": current[1],
                "name": self._state.get("model_name") or current[1],
                "is_local": self._state.get("is_local"),
            })
            models.setdefault(current[0], []).insert(0, extra)

        providers = []
        seen = set()
        for provider_id in MODEL_PICKER_CLOUD_ORDER:
            if provider_id in meta:
                providers.append(meta[provider_id])
                seen.add(provider_id)
        rest = [meta[pid] for pid in meta if pid not in seen]
        rest.sort(key=lambda item: (0 if item.get("is_local") else 1, str(item.get("shortName") or "")))
        providers.extend(rest)
        return providers, models

    def open_model_modal(self, cursor_route=None):
        """Open the two-pane Model picker on the provider and model in use.

        Left: connected providers by short name, then local servers and custom
        providers, then Refresh and Add provider. Right: that provider's models
        with Model, ID, price in and out, Context, and Thinking. The filter is
        focused on open. A typed id that matches nothing offers
        ``Use: <provider>, <id>`` and certifies that model before switching.
        An uncertified row is certified first and switches only on success.
        Local servers are probed on a worker thread so opening never waits
        on the network.

        ``cursor_route`` (``(provider, model)``) starts on that row instead; the
        add flow uses it so the picker reopens on the model that was just added.
        When no model is ready, this opens the add-connection flow instead.
        """
        self._sync_model_ready()
        if self._state.get("model_ready") is False and not cursor_route:
            self.open_add_connection()
            return
        catalog = []
        if self._engine is not None and hasattr(self._engine, "list_models"):
            try:
                catalog = list(self._engine.list_models() or [])
            except Exception:
                catalog = []
        current = (str(self._state.get("provider") or "openrouter"), str(self._state.get("model") or ""))
        providers, models = self._model_picker_maps(catalog)

        def _on_pick(row):
            route = (row["provider"], row["model"])
            if not row.get("certified"):
                self._probe_picker_model(row["provider"], row["model"], picker)
                return
            if route == current:
                return
            self._set_model(row["provider"], row["model"])

        picker = ModelPickerModal(
            providers,
            models,
            current,
            on_select=_on_pick,
            on_add=self.open_add_connection,
            on_refresh=self._refresh_picker_provider,
            on_probe=self._probe_picker_model,
            on_certify=self._certify_picker_target,
            on_remove=self._remove_picker_target,
            motion=self._settings["motion"],
            cursor_route=cursor_route,
        )
        self.push_screen(picker)
        self._probe_local_rows(picker)
        self._refresh_detected_on_open()

    def _refresh_picker_provider(self, provider_id, picker):
        """Refresh row: re-detect ``provider_id`` on a worker and reload the picker."""
        engine = self._engine

        def _run():
            try:
                from hotfix_harness.onboarding import refresh_detected_models

                home_dir = None
                config = None
                if engine is not None and getattr(engine, "session", None) is not None:
                    home_dir = getattr(engine.session, "home_dir", None)
                    config = getattr(engine.session, "config", None)
                refresh_detected_models(provider_id, home_dir=home_dir, config=config)
            except Exception as exc:
                try:
                    self.call_from_thread(picker.set_status, str(exc))
                except Exception:
                    return
                return
            try:
                catalog = list(engine.list_models() or []) if engine is not None and hasattr(engine, "list_models") else []
                providers, models = self._model_picker_maps(catalog)
                self.call_from_thread(picker.reload, providers, models)
            except Exception:
                return

        self.run_worker(_run, thread=True, exclusive=True, group="model-picker-refresh")

    def _certify_active_model_if_needed(self, force=False):
        """Certify the active model in the background when it has no record yet.

        Runs once per route in this session unless ``force`` is true. Successful
        connection-check lines are recorded and logged, and stay out of the chat
        view. A failure stays visible. Fixture sessions and eval builders skip this.
        """
        if self._engine is None:
            if force:
                self.notify(t("Certify again cannot run: no model is connected."))
            return
        try:
            from hotfix_harness.onboarding import check_model_readiness, uses_runtime_llm_builder

            if not uses_runtime_llm_builder(self._engine):
                if force:
                    self.notify(t("Certify again cannot run on this session."))
                return
            readiness = check_model_readiness(self._engine, probe_local=False)
            if not readiness.get("ready", True):
                if force:
                    self.notify(t("Certify again cannot run until a model is connected."))
                return
        except Exception as exc:
            if force:
                self.notify(t("Certify again cannot run: %(reason)s", reason=str(exc)))
            return
        current = self._engine_current_model() or {}
        if current.get("certified") and not force:
            return
        provider_id = str(current.get("provider") or "")
        model_id = str(current.get("model") or "")
        if not provider_id or not model_id:
            if force:
                self.notify(t("Certify again cannot run: no model is connected."))
            return
        route = (provider_id, model_id)
        if route in self._certify_attempted and not force:
            return
        self._certify_attempted.add(route)
        start = t("Checking %(model)s...", model=model_id)
        self._record_segment("notice", {"text": start, "hidden": True}, turn=0)
        self._log("model", start)

        def _run():
            try:
                from hotfix_harness.certification import certify_saved_model

                home_dir = None
                config = None
                if getattr(self._engine, "session", None) is not None:
                    home_dir = getattr(self._engine.session, "home_dir", None)
                    config = getattr(self._engine.session, "config", None)
                result = certify_saved_model(provider_id, model_id, home_dir=home_dir, config=config)
            except Exception as exc:
                result = {"ok": False, "message": str(exc)}
            try:
                self.call_from_thread(self._after_active_certify, model_id, result)
            except Exception:
                return

        self.run_worker(_run, thread=True, exclusive=True, group="certify-active")

    def _after_active_certify(self, model_id, result):
        """Refresh chips after a background certification and post the result line."""
        levels = list(result.get("levels") or [])
        level_text = ", ".join(levels) if levels else "NA"
        if result.get("ok"):
            text = t("%(model)s is ready. Thinking levels: %(levels)s.", model=model_id, levels=level_text)
            self._record_segment("notice", {"text": text, "hidden": True}, turn=0)
            self._log("model", text)
            self.notify(text)
        else:
            text = t(
                "%(model)s could not be certified: %(reason)s",
                model=model_id,
                reason=str(result.get("message") or "certification failed"),
            )
            line = NoticeLine(text)
            self._bind_segment(line, self._record_segment("notice", {"text": text}, turn=0))
            self._mount_to_stage(line)
        self._refresh_from_engine()
        self._sync_chips()
        self._sync_rail()

    def _probe_picker_model(self, provider_id, model_id, picker):
        """Certify a typed id or an uncertified row; switch only when it answers."""
        engine = self._engine

        def _run():
            try:
                from hotfix_harness.certification import certify_saved_model

                home_dir = None
                config = None
                if engine is not None and getattr(engine, "session", None) is not None:
                    home_dir = getattr(engine.session, "home_dir", None)
                    config = getattr(engine.session, "config", None)
                result = certify_saved_model(provider_id, model_id, home_dir=home_dir, config=config)
            except Exception as exc:
                result = {"ok": False, "message": str(exc)}
            if not result.get("ok"):
                try:
                    self.call_from_thread(picker.set_status, str(result.get("message") or "The provider refused that id."))
                except Exception:
                    return
                return
            try:
                self.call_from_thread(self._accept_probed_model, picker, provider_id, model_id)
            except Exception:
                return

        self.run_worker(_run, thread=True, exclusive=True, group="model-picker-probe-id")

    def _accept_probed_model(self, picker, provider_id, model_id):
        """Flip the row to a green check, then close the picker and switch."""
        name = str(model_id or "")
        try:
            for row in picker._models.get(provider_id) or []:
                if str(row.get("model") or "") == str(model_id):
                    name = str(row.get("name") or model_id)
                    break
            picker.mark_certified(provider_id, model_id)
        except Exception:
            pass
        self.notify(t("Now using %(name)s for your next message.", name=name))
        try:
            picker.dismiss(provider_id + "::" + model_id)
        except Exception:
            pass
        self._set_model(provider_id, model_id)
        self._send_pending_prompt_if_ready()

    def _certify_picker_target(self, provider_id, model_id, picker):
        """Rerun certification for the highlighted model, or for every saved model of a provider."""
        engine = self._engine

        def _run():
            try:
                from hotfix_harness.certification import certify_provider, certify_saved_model

                home_dir = None
                config = None
                if engine is not None and getattr(engine, "session", None) is not None:
                    home_dir = getattr(engine.session, "home_dir", None)
                    config = getattr(engine.session, "config", None)
                if model_id:
                    result = certify_saved_model(provider_id, model_id, home_dir=home_dir, config=config)
                    message = result.get("message") or ""
                else:
                    results = certify_provider(provider_id, home_dir=home_dir, config=config)
                    message = "\n".join(item.get("message") or "" for item in results) or ("No saved models for %s." % provider_id)
            except Exception as exc:
                message = str(exc)
            try:
                catalog = list(engine.list_models() or []) if engine is not None and hasattr(engine, "list_models") else []
                providers, models = self._model_picker_maps(catalog)
                self.call_from_thread(picker.reload, providers, models)
                self.call_from_thread(picker.set_status, message)
            except Exception:
                return

        self.run_worker(_run, thread=True, exclusive=True, group="model-picker-certify")

    def _remove_picker_target(self, provider_id, model_id, picker):
        """Delete the highlighted model or provider, then switch away if it was active."""
        engine = self._engine
        try:
            from hotfix_harness.certification import remove_model, remove_provider

            home_dir = None
            config = None
            if engine is not None and getattr(engine, "session", None) is not None:
                home_dir = getattr(engine.session, "home_dir", None)
                config = getattr(engine.session, "config", None)
            if model_id:
                remove_model(provider_id, model_id, home_dir=home_dir, config=config)
            else:
                remove_provider(provider_id, home_dir=home_dir, config=config)
        except Exception as exc:
            picker.set_status(str(exc))
            return
        current = (str(self._state.get("provider") or ""), str(self._state.get("model") or ""))
        removed_active = current[0] == provider_id and (not model_id or current[1] == model_id)
        catalog = []
        if engine is not None and hasattr(engine, "list_models"):
            try:
                catalog = list(engine.list_models() or [])
            except Exception:
                catalog = []
        providers, models = self._model_picker_maps(catalog)
        picker.reload(providers, models)
        if not removed_active:
            return
        certified = None
        for row in catalog:
            if row.get("certified"):
                certified = row
                break
        if certified is None:
            try:
                picker.dismiss(None)
            except Exception:
                pass
            self.open_add_connection()
            return
        self._set_model(certified.get("provider"), certified.get("id"))

    def _typed_model_row(self, text, provider_names=None):
        """Build the ``Use: <route> - <id>`` commit row for typed ``text``, or ``None``.

        The route comes from ``engine.parse_model_target`` (the same rules ``/model`` uses),
        so what the row says is what Enter does. ``None`` when the engine refuses the id.
        ``provider_names`` maps provider ids to display names (``openrouter`` is ``OpenRouter``).
        """
        if self._engine is None or not hasattr(self._engine, "parse_model_target"):
            return None
        try:
            provider, model = self._engine.parse_model_target(text)
        except ValueError:
            return None
        route = _picker_route_label({"provider": provider, "provider_name": (provider_names or {}).get(provider)})
        return {
            "id": "typed::" + _model_row_id(provider, model),
            "provider": provider,
            "model": model,
            "custom": True,
            "cells": [t("Use: %(route)s - %(model)s", route=route, model=model), route, model, "-", "-"],
        }

    def _refresh_detected_on_open(self):
        """Quietly re-detect cloud models at most once a day when the picker opens.

        Each connected cloud provider is refreshed on a worker thread so opening
        the picker never waits on the network. Local servers are left to the
        live probe. Failures are ignored: the picker already has the saved list.
        """
        engine = self._engine
        if engine is None or getattr(engine, "session", None) is None:
            return

        import threading

        def _refresh():
            try:
                from hotfix_harness.config import is_local_provider
                from hotfix_harness.llm_factory import (
                    cloud_provider_has_key,
                    load_models_catalog,
                    provider_base_url,
                    providers_available_to_session,
                )
                from hotfix_harness.onboarding import maybe_refresh_detected_models

                # Imported here so a missing engine never pulls detection into startup.

                config = getattr(engine.session, "config", None)
                cwd = getattr(engine.session, "cwd", None)
                home_dir = getattr(engine.session, "home_dir", None)
                catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
                allowed = providers_available_to_session(config, home_dir=home_dir, cwd=cwd)
                for provider_id in sorted(allowed):
                    entry = catalog.get(provider_id) or {}
                    base_url = provider_base_url(provider_id, entry)
                    if is_local_provider(provider_id, base_url):
                        continue
                    if not cloud_provider_has_key(provider_id, entry, home_dir=home_dir):
                        continue
                    maybe_refresh_detected_models(
                        provider_id,
                        home_dir=home_dir,
                        config=config,
                    )
            except Exception:
                return

        worker = threading.Thread(target=_refresh, daemon=True)
        worker.start()

    def _probe_local_rows(self, picker):
        """Probe policy-allowed local servers on a worker thread and add their models to ``picker``."""
        engine = self._engine
        if engine is None or getattr(engine, "session", None) is None or not hasattr(engine, "current_model"):
            return

        def _probe():
            try:
                from hotfix_harness.llm_factory import providers_available_to_session
                from hotfix_harness.onboarding import list_local_provider_options

                config = getattr(engine.session, "config", None)
                cwd = getattr(engine.session, "cwd", None)
                home_dir = getattr(engine.session, "home_dir", None)
                # A running server the person never connected is not a picker row.
                # The current route and servers saved during setup still appear.
                allowed = providers_available_to_session(config, home_dir=home_dir, cwd=cwd)
                options = list_local_provider_options(
                    config=config,
                    probe=True,
                    timeout=0.35,
                    cwd=cwd,
                )
            except Exception:
                return
            live_rows = []
            for opt in options or []:
                if not opt.get("ready"):
                    continue
                if str(opt.get("provider") or "") not in allowed:
                    continue
                for model_id in opt.get("detected_models") or []:
                    row = _model_picker_row(
                        {
                            "provider": opt["provider"],
                            "id": model_id,
                            "name": model_id,
                            "base_url": opt.get("base_url"),
                            "is_local": True,
                            "provider_name": opt.get("name"),
                        },
                        live=True,
                    )
                    live_rows.append(row)
            if not live_rows:
                return
            try:
                self.call_from_thread(picker.add_rows, live_rows)
            except Exception:
                # The app closed while the probe ran.
                pass

        self.run_worker(_probe, thread=True, exclusive=True, group="model-picker-probe")

    def open_add_connection(self):
        """Open the standard add-model flow at the Cloud API / Local server choice.

        Every add entry (picker ``+ Add Model``, the welcome screen, the recovery card,
        and Settings) lands here, so none of them assumes a route or a provider.
        """
        self.push_screen(
            OnboardingScreen(
                self._settings,
                self._preview_palette,
                engine=self._engine,
                start_step="route",
                single_purpose=True,
                save_settings=self._save_settings,
            ),
            self._on_onboarding_done,
        )

    def open_harness_modal(self):
        """Open the Harness picker: every generation and local build, pinned and running marked.

        Rows come from ``list_tfc_harnesses`` (the registry's generations, default
        first, then locally forged builds), the same list ``/harness`` prints and the
        classic picker shows. Enter switches through ``_pick_harness``, which also
        pins the choice for the next plain ``hotfix`` launch.
        """
        from hotfix_harness.config import list_tfc_harnesses
        from hotfix_harness.generations import effective_pin

        home_dir = getattr(getattr(self._engine, "session", None), "home_dir", None)
        try:
            builds = list_tfc_harnesses(home_dir=home_dir)
            pinned = effective_pin(home_dir=home_dir)
        except Exception as exc:
            self.notify(str(exc), severity="error")
            return
        # A hosted harness is not the installed one, so the list's own ``active``
        # flag (which describes the installed tree) would mark the wrong row.
        hosted_id = running_harness(self._engine)["id"] if isinstance(
            getattr(self._engine, "harness", None), dict
        ) else ""
        rows = []
        running_id = None
        for build in builds:
            is_running = build["id"] == hosted_id if hosted_id else bool(build.get("active"))
            if is_running:
                running_id = build["id"]
            marks = []
            if is_running:
                marks.append(t("running"))
            if build["id"] == pinned:
                marks.append(t("pinned"))
            if build.get("status"):
                status = build["status"]
            else:
                status = "verified" if build.get("verified") else "untested"
            rows.append({
                "id": build["id"],
                "cells": [
                    build.get("generation") or build["id"],
                    status,
                    build.get("version") or "-",
                    ", ".join(marks),
                ],
            })

        def _on_pick(row):
            self._pick_harness(row["id"])

        def _on_close(_result):
            # The picker was opened from the badge, which would otherwise keep
            # focus: typing would go nowhere and Enter would reopen the picker.
            self._focus_composer()

        self.push_screen(
            TablePickerModal(
                t("Select Harness"),
                [t("Harness"), t("Status"), t("Version"), t("Current")],
                rows,
                active_id=running_id,
                on_select=_on_pick,
                motion=self._settings["motion"],
                cursor_id=pinned if pinned in set(row["id"] for row in rows) else None,
            ),
            _on_close,
        )

    def _pick_harness(self, name):
        """Run the harness a person picked or typed.

        With an opener, any generation or forged build is switched to in this
        window. Everything else (legacy builds, or no opener) goes through
        ``engine.switch_harness``, which pins the choice and, for a different
        build, emits ``harness_switch`` so the app exits and execs it.
        """
        from hotfix_harness.config import normalize_harness_id
        from hotfix_harness.generations import is_generation_id

        wanted = normalize_harness_id(name)
        hostable = is_generation_id(wanted) or wanted.startswith("hotfix-")
        if self._open_engine is not None and hostable:
            self._switch_harness(wanted)
            return
        switcher = getattr(self._engine, "switch_harness", None)
        if switcher is None:
            self.notify(t("%(id)s cannot run inside this window.", id=wanted), severity="error")
            return
        try:
            result = switcher(wanted)
        except (ValueError, RuntimeError) as exc:
            self.notify(str(exc), severity="error")
            return
        if not result.get("switched"):
            self.notify(t("Next launch: %(id)s", id=result["id"]))

    def _on_harness_switch(self, event):
        """Act on an engine that asked to change harness (its own command or a tool)."""
        from hotfix_harness.generations import is_generation_id

        target = str(event.get("target") or "")
        hostable = is_generation_id(target) or target.startswith("hotfix-")
        if self._open_engine is not None and hostable:
            # Switched here instead, so nothing is left to exec after the app closes.
            self._engine.pending_switch = None
            self._switch_harness(target)
            return
        self.exit()

    def _pin_harness(self, generation_id):
        """Save ``generation_id`` as what the next plain ``hotfix`` launch runs."""
        from hotfix_harness.generations import save_harness_pin

        home_dir = getattr(getattr(self._engine, "session", None), "home_dir", None)
        try:
            save_harness_pin(generation_id, home_dir=home_dir)
        except Exception as exc:
            self.notify(str(exc), severity="error")

    def _switch_harness(self, generation_id):
        """Continue this conversation in ``generation_id`` without closing the window.

        The current engine stays in use until the new one has started, so a
        failure costs nothing. The new engine starts on a worker (the first use of
        a generation unpacks it and starts Python); ``_adopt_harness`` or
        ``_harness_switch_failed`` finishes on the interface thread.
        """
        engine = self._engine
        stopped = getattr(engine, "stopped", "")
        stopped = stopped if isinstance(stopped, str) else ""
        busy = self._switching_harness or (
            not stopped and (self._state.get("running") or engine.is_running())
        )
        if busy:
            self.notify(t("Finish or stop the turn before switching harness."), severity="warning")
            return
        if generation_id == running_harness(engine)["id"] and not stopped:
            self._pin_harness(generation_id)
            self.notify(t("Next launch: %(id)s", id=generation_id))
            return

        session_id = str(getattr(engine.session, "session_id", "") or "")
        resume = ""
        if stopped:
            # Resume only what that harness is known to have saved. A first turn
            # that never finished left nothing, and an older conversation may sit
            # under the same id.
            if getattr(engine, "saved_session_id", "") == session_id:
                resume = session_id
        else:
            try:
                saved = engine.save()
            except Exception as exc:
                self.notify(str(exc), severity="error")
                return
            resume = session_id if saved else ""

        # The model in use may be newer than any launch flag. Carry the raw
        # config ids, not the adopted names ``current_model()`` may report.
        carry = carried_model(engine)

        request = {
            "generation_id": generation_id,
            "resume": resume,
            "workspace": str(getattr(engine.session, "cwd", "") or ""),
            "carry": carry,
            "session_id": session_id,
            # A harness that stopped may never have saved; do not strand the person there.
            "may_start_fresh": bool(stopped),
        }
        self._switching_harness = generation_id
        self.notify(t("Switching to %(harness)s...", harness=generation_id.upper()))
        self.run_worker(
            lambda: self._open_harness(request),
            thread=True,
            exclusive=True,
            group="harness-switch",
        )

    def _open_harness(self, request):
        """Worker: start the requested engine, then hand it to the interface thread."""
        def start(resume):
            return self._open_engine(
                request["generation_id"],
                resume=resume,
                workspace=request["workspace"],
                carry=request["carry"],
                # A harness that opens with nothing to resume keeps this id, so it
                # cannot save over another conversation.
                session_id=request["session_id"],
            )

        try:
            try:
                engine = start(request["resume"])
            except (OSError, ValueError):
                if not (request["may_start_fresh"] and request["resume"]):
                    raise
                engine = start("")
        except Exception as exc:
            self.call_from_thread(self._harness_switch_failed, request["generation_id"], str(exc))
            return
        try:
            self.call_from_thread(self._adopt_harness, request, engine)
        except RuntimeError:
            # The app closed while the harness was starting.
            self._close_engine(engine)

    def _harness_switch_failed(self, generation_id, reason):
        """Say why a switch did not happen; the current engine is untouched."""
        self._switching_harness = ""
        self.notify(
            t("Could not start %(harness)s: %(detail)s", harness=generation_id.upper(), detail=reason),
            severity="error",
        )

    def _close_engine(self, engine):
        """Close an engine that is no longer used, if it can be closed."""
        closer = getattr(engine, "close", None)
        if callable(closer):
            closer()

    def _adopt_harness(self, request, engine):
        """Move the interface from the current engine to ``engine``."""
        old_engine = self._engine
        stopped = getattr(old_engine, "stopped", "")
        if not (isinstance(stopped, str) and stopped):
            # A turn or a session change slipped in while the new harness started.
            session_id = str(getattr(old_engine.session, "session_id", "") or "")
            if old_engine.is_running() or session_id != request["session_id"]:
                self._switching_harness = ""
                self._close_engine(engine)
                self.notify(t("The conversation changed while switching. Try again."), severity="warning")
                return

        self._pin_harness(request["generation_id"])
        self._flush_stream_queues()
        self._clear_live_row()
        if self._bridge is not None:
            self._bridge.detach()

        # The mode is restored from the saved record; a mode picked before anything
        # was saved has to be set again.
        mode = self._state.get("mode")
        if mode and canonical_mode(getattr(engine.session, "mode", None) or mode) != mode:
            try:
                engine.set_mode(mode)
            except Exception as exc:
                self._log("harness", "Could not keep %s mode: %s" % (mode, exc))

        self._engine = engine
        self._bridge = EngineBridge(engine, self)
        self._bridge.attach()
        setter = getattr(engine, "set_language", None)
        if callable(setter):
            setter(self._settings["language"])
        for composer in self.query("#neo-composer"):
            composer.mask_fn = getattr(engine, "mask_secrets", None)
        self._vision_refused = set()

        self._set_running(False)
        self._refresh_from_engine()
        if list(engine.visible_messages() or []):
            self._rebuild_history()
        elif self._turn_prompts:
            self._clear_conversation_view()
        self._sync_chips()
        self._sync_rail()
        self._paint_harness_badge()

        self._close_engine(old_engine)
        self._switching_harness = ""
        self.notify(t("Now running %(harness)s.", harness=running_harness(engine)["label"]))

    def _show_hyperlog(self, arg):
        """Show Hyperlog status, or drop a user mark into the record."""
        record = os.environ.get("HOTFIX_HYPERLOG_DIR") or ""
        words = str(arg or "").split(None, 1)
        if words and words[0].lower() == "mark":
            note = words[1] if len(words) > 1 else ""
            if not record:
                self.notify(t("Hyperlog is off for this launch."))
                return
            try:
                from hotfix_coder.hyperlog import probe

                getattr(probe, "mark")("user_mark", note=note)
                with open(os.path.join(record, "user.mark"), "w", encoding="utf-8") as handle:
                    handle.write(note + "\n")
            except OSError:
                self.notify(t("Hyperlog could not write the mark."), severity="error")
                return
            self.notify(t("Hyperlog mark recorded."))
            return
        if not record:
            self.notify(t("Hyperlog is off. Start Hotfix with hotfix hyperlog on, or hotfix --hyperlog."))
            return
        self.notify(t("Hyperlog is recording. The record is %(path)s.", path=record))

    def _paint_harness_badge(self):
        """Put the running harness on the top-bar badge."""
        label = header_badge_label(running_harness(self._engine)["label"])
        for header in self._each_header():
            for button in header.query("#neo-harness-btn"):
                button.label = label
        self._paint_header_identity()

    def open_think_modal(self):
        """Open the keyboard-navigable Thinking depth picker.

        Only the active model's levels are listed. A model with no certified
        level shows a single ``NA`` row and does not offer the seven levels.
        """
        levels = list(self._state.get("thinking_levels") or [])
        if not levels:
            items = [
                {
                    "id": "NA",
                    "label": t("NA"),
                    "hint": t("No thinking level is ready for this model."),
                    "on_select": lambda picked: None,
                },
                {
                    "id": "certify",
                    "label": t("Certify again"),
                    "hint": t("Checking %(model)s...", model=self._state.get("model") or ""),
                    "on_select": lambda picked: self._certify_active_from_picker(),
                },
            ]
            self.push_screen(OptionPickerModal(t("Thinking Depth"), items, active_id="NA", motion=self._settings["motion"]))
            return
        catalog = {item["id"]: item for item in THINK_LEVELS}
        source = []
        for level_id in levels:
            if level_id in catalog:
                source.append(catalog[level_id])
            else:
                source.append({"id": level_id, "label": level_id, "hint": ""})
        items = [
            {
                "id": item["id"],
                "label": t(item["label"]) if item["label"] != item["id"] else item["label"],
                "hint": t(item["hint"]) if item.get("hint") else "",
                "on_select": lambda picked: self._set_thinking(picked["id"]),
            }
            for item in source
        ]
        items.append({
            "id": "certify",
            "label": t("Certify again"),
            "hint": t("Checking %(model)s...", model=self._state.get("model") or ""),
            "on_select": lambda picked: self._certify_active_from_picker(),
        })
        self.push_screen(OptionPickerModal(t("Thinking Depth"), items, active_id=self._state["thinking"], motion=self._settings["motion"]))

    def _certify_active_from_picker(self):
        """Certify again from the thinking picker, even if this session already tried."""
        current = self._engine_current_model() or {}
        model_id = str(current.get("model") or self._state.get("model") or "")
        self.notify(t("Checking %(model)s...", model=model_id))
        route = (str(current.get("provider") or ""), model_id)
        self._certify_attempted.discard(route)
        self._state["certified"] = False
        self._certify_active_model_if_needed(force=True)

    def apply_keymap(self):
        """Install the live keymap on the Textual bindings."""
        live = {}
        for action_id, key in (self._keymap or {}).items():
            live[action_id] = key
        self.set_keymap(live)
        self._sync_tooltips()

    def save_keymap(self, saved):
        """Persist ``saved`` under ``keymap`` and apply it."""
        from hotfix_coder.neo_v7.tokens import current_keymap

        payload = dict(saved or {})
        self._settings["keymap"] = payload
        self._keymap = current_keymap(payload)
        if callable(self._save_settings):
            self._save_settings({"keymap": payload})
        self.apply_keymap()

    def run_shortcut_row(self, action_id):
        """Run one Shortcuts guide row after the guide closes."""
        action_id = str(action_id or "")
        if action_id == "rail":
            self.action_toggle_rail()
            return
        if action_id == "theme":
            self.action_cycle_theme()
            return
        if action_id == "language":
            self.action_cycle_language()
            return
        if action_id == "quote":
            self.action_quote_selection()
            return
        if action_id == "quit":
            self.action_quit_app()
            return
        if action_id == "mode-picker":
            self.open_mode_modal()
            return
        if action_id:
            self.run_app_action(action_id)

    def open_shortcuts_modal(self):
        """Open the Shortcuts command browser."""
        def _done(result):
            if not isinstance(result, dict):
                return
            kind = result.get("kind")
            if kind == "run":
                self.run_shortcut_row(result.get("id"))
            elif kind == "save":
                self.save_keymap(result.get("keymap") or {})
            elif kind == "reset":
                self.save_keymap({})

        self.push_screen(
            ShortcutsModal(motion=self._settings["motion"], keymap=self._keymap),
            _done,
        )

    def open_settings_modal(self, initial_tab="tab-model"):
        """Open the unified tabbed Settings modal.

        ``initial_tab`` is a ``TabPane`` id. Settings opens on Model. ``/theme``
        opens Appearance, ``/keys`` opens Keys, and ``/customize`` opens Customize.
        """
        def _on_update(key, value):
            if key == "palette":
                self._set_palette(value)
            elif key == "palette_preview":
                self._preview_palette(value)
                return
            elif key == "language":
                self._set_language(value)
            else:
                self._settings[key] = value
                if key == "rail":
                    self._persist_rail()
                if key == "dictation_enabled" and callable(self._save_settings):
                    self._save_settings({"dictation_enabled": bool(value)})
                    self._sync_mic_chip()
                    if value:
                        self._dictation_warm()
                self._apply_settings()
            self._log("settings", "Updated %s -> %s" % (key, value))

        def _after_settings(action):
            if isinstance(action, dict):
                kind = str(action.get("action") or "")
                name = str(action.get("name") or "")
                if kind in ("edit_credential", "test_credential") and name:
                    def _on_cred_done(res):
                        if isinstance(res, dict) and res.get("action"):
                            self.notify("%s %s" % (res["name"], res["action"]))

                    self.push_screen(
                        CredentialEditModal(
                            cwd=self._state.get("cwd"),
                            motion=self._settings["motion"],
                            name=name,
                        ),
                        _on_cred_done,
                    )
                    return
            if action == "open_model":
                self.open_model_modal()
            elif action == "open_mode":
                self.open_mode_modal()
            elif action == "open_think":
                self.open_think_modal()
            elif action == "open_harness":
                self.open_harness_modal()
            elif action in ("replay_onboarding", "add_model"):
                self.open_add_connection()
            elif action == "add_key":
                self.open_add_key()
            elif action == "edit_credential":
                def _on_cred_done(res):
                    if isinstance(res, dict) and res.get("action"):
                        self.notify("%s %s" % (res["name"], res["action"]))

                self.push_screen(
                    CredentialEditModal(cwd=self._state.get("cwd"), motion=self._settings["motion"]),
                    _on_cred_done,
                )
            elif action in ("help", "info", "logs", "shortcuts", "rename"):
                self.run_app_action(action)
            elif action in ("dictation_setup", "dictation_try"):
                self.open_dictation_setup()
            else:
                self._focus_composer()

        self.push_screen(
            SettingsModal(
                self._state,
                self._settings,
                _on_update,
                engine=self._engine,
                initial_tab=initial_tab,
            ),
            _after_settings,
        )

    def open_add_key(self):
        """Offer registry services (name pre-filled, key page, Test) or a custom name."""
        from hotfix_coder.skills.capabilities import load_services

        def _on_pick(choice):
            if not choice:
                return
            entry = next((e for e in load_services() if e["id"] == choice), None)
            self.push_screen(
                CredentialEditModal(cwd=self._state.get("cwd"), motion=self._settings["motion"], service=entry),
                lambda res: isinstance(res, dict) and res.get("action") and self.notify("%s %s" % (res["name"], res["action"])),
            )

        self.push_screen(
            OptionPickerModal(t("Add key"), service_picker_items(), motion=self._settings["motion"]),
            _on_pick,
        )

    def open_logs_modal(self):
        """Open the View Logs modal backed by ``engine.log_events()`` when live."""
        entries = list(self._logs)
        if self._engine is not None and hasattr(self._engine, "log_events"):
            try:
                for ev in self._engine.log_events(limit=150) or []:
                    entries.append(
                        {
                            "time": str(ev.get("local_time") or ev.get("timestamp") or ""),
                            "kind": str(ev.get("type") or "event"),
                            "message": str(ev.get("text") or ev.get("toolName") or ev.get("status") or "")[:140],
                        }
                    )
            except Exception:
                pass
        self.push_screen(LogsModal(entries, motion=self._settings["motion"]))

    def _set_mode(self, mode_id):
        """Persist mode change through ``self._engine`` when live."""
        if self._engine is not None and hasattr(self._engine, "set_mode"):
            self._state["mode"] = self._engine.set_mode(mode_id)
        else:
            self._state["mode"] = mode_id
        self._sync_chips()
        self._sync_rail()

    def _set_model(self, provider, model_id):
        """Persist model change through ``self._engine`` when live."""
        if self._engine is not None and hasattr(self._engine, "set_model"):
            try:
                self._engine.set_model(provider, model_id)
                self._refresh_from_engine()
            except Exception as exc:
                self.notify(str(exc), severity="error")
                return
        else:
            self._state["provider"] = provider
            self._state["model"] = model_id
            self._state["model_name"] = model_id
        self._sync_chips()
        self._sync_rail()

    def _set_thinking(self, level):
        """Persist thinking level through ``self._engine`` when live."""
        if self._engine is not None and hasattr(self._engine, "set_thinking_level"):
            try:
                self._engine.set_thinking_level(level)
            except Exception as exc:
                self.notify(str(exc), severity="error")
                return
            self._refresh_from_engine()
        else:
            self._state["thinking"] = level
        self._sync_chips()
        self._sync_rail()

    def action_open_model_modal(self):
        """Ctrl+P shortcut to open the model picker."""
        self.open_model_modal()

    def action_open_mode_modal(self):
        """Ctrl+M shortcut to open the mode picker."""
        self.open_mode_modal()

    def action_open_think_modal(self):
        """Ctrl+R shortcut to open the thinking picker (the Think chip opens it too)."""
        self.open_think_modal()

    def action_open_shortcuts_modal(self):
        """Ctrl+K shortcut to open the shortcuts guide."""
        self.open_shortcuts_modal()

    def action_open_logs_modal(self):
        """Ctrl+L shortcut to open logs."""
        self.open_logs_modal()

    def action_open_settings_modal(self):
        """Ctrl+S shortcut to open settings."""
        self.open_settings_modal()

    def action_copy_full_chat(self):
        """Ctrl+Y shortcut to copy full chat."""
        self.copy_full_chat()

    def on_mouse_up(self, _event):
        """Check for highlighted text after mouse release and show the floating selection bar."""
        self.call_after_refresh(self._refresh_selection_bar)

    def _refresh_selection_bar(self):
        """Inspect Textual screen/composer selection and toggle ``#neo-selection-wrap``."""
        if not self.is_running or not getattr(self, "_screen_stack", None):
            return
        if isinstance(self.screen, ModalScreen):
            return
        selected = ""
        getter = getattr(self.screen, "get_selected_text", None)
        if callable(getter):
            selected = str(getter() or "")
        if not selected:
            for comp in self.query("#neo-composer"):
                selected = str(getattr(comp, "selected_text", "") or "")
                break
        if selected.strip():
            self.show_selection_bar(selected)

    def show_selection_bar(self, text):
        """Display the elevated selection action bar for ``text``."""
        clean = str(text or "")
        if not clean.strip():
            self.clear_selection()
            return
        self._selected_text = clean
        for lbl in self.query("#neo-selection-text"):
            lbl.update(t("Selected %(count)d chars  %(dot)s  Ctrl+G quote", count=len(clean), dot=GLYPHS["dot"]))
        for wrap in self.query("#neo-selection-wrap"):
            wrap.add_class("shown")

    def clear_selection(self):
        """Hide the selection bar and clear any active screen selection."""
        self._selected_text = ""
        for wrap in self.query("#neo-selection-wrap"):
            wrap.remove_class("shown")
        clearer = getattr(self.screen, "clear_selection", None)
        if callable(clearer):
            clearer()

    def action_quote_selection(self):
        """Ctrl+G shortcut to quote highlighted text into the composer.

        The highlight chooses the range. The characters are taken only when that
        string is present in the transcript model.
        """
        quoted = quote_from_model(self._segments, self._selected_text)
        if quoted:
            self.quote_into_composer(quoted)
            self.clear_selection()

    def action_jump_latest(self):
        """End shortcut to jump to the bottom of the transcript and resume following."""
        self._resume_follow()

    def _persist_rail(self):
        """Save the sidebar's open or closed state as ``neo_rail`` when a writer exists.

        Tests and fixture runs pass no writer, so they never touch the real settings file.
        """
        if not callable(self._save_settings):
            return
        try:
            self._save_settings({"neo_rail": self._settings["rail"]})
        except Exception as exc:
            self._log("settings", "Could not save sidebar: %s" % exc)

    def action_toggle_rail(self):
        """Show or hide the left control rail and remember the choice."""
        self._settings["rail"] = "hidden" if self._settings["rail"] == "left" else "left"
        self._persist_rail()
        self._apply_settings()

    def action_quit_app(self):
        """Abort any active run and exit."""
        if self._engine is not None and self._engine.is_running():
            self._engine.abort()
        self.exit()

    def action_handle_escape(self):
        """Dismiss an open modal, stop an active run, or cancel an open edit."""
        if getattr(self, "_dict_state", "idle") != "idle":
            self._dictation_cancel()
            return
        if self._routines_escape():
            return
        if isinstance(self.screen, ModalScreen):
            self.screen.dismiss(None)
            return
        if self._header_renaming():
            self._cancel_header_rename()
            return
        card = self._mode_switch_card
        if card is not None and card.is_attached and not card._answered:
            card.answer("stay")
            return
        # Esc keeps meaning Stop while a turn runs, as the live row says.
        busy = self._replayer.running or (self._engine is not None and self._engine.is_running())
        if self._editing_tid and not busy:
            self.cancel_edit()
            return
        self.stop_run()

    def stop_run(self):
        """Stop the active engine turn or fixture replay (Escape, the live row's Stop link, Undo).

        Stop is immediate in the interface even when the engine needs time to unwind:
        the live row's Stop link reads "Stopping..." at once, late turn content is dropped
        (``LATE_EVENT_KINDS``), and if the engine's own turn end has not arrived after
        ``STOP_WATCHDOG_S`` seconds the turn is closed locally as Stopped and the
        composer is cleared. The engine's late turn end is then ignored.
        """
        if self._engine is not None and self._engine.is_running():
            if self._stopping_tid is not None:
                return
            tid = self._active_turn_id
            self._stopping_tid = tid
            self._flush_stream_queues()
            shown = reply_text_for_turn(self._segments, tid)
            try:
                self._engine.abort(shown_text=shown)
            except Exception:
                # Older harness folders still abort with no shown text.
                self._engine.abort()
            self._prose_queue = None
            self._thought_queues = {}
            self._hide_thinking_pulse()
            if self._live_row is not None:
                self._live_row.mark_stopping()
            self._stop_timer = self.set_timer(self.STOP_WATCHDOG_S, lambda: self._stop_watchdog(tid))
            return
        if self._replayer.running:
            self._replayer.stop()
            self._flush_stream_queues()
            self._hide_thinking_pulse()
            self._on_ui_event(
                {"type": "turn_end", "status": "Stopped", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": False}
            )

    def _interrupt_and_send(self, text):
        """Stop the running reply, mark it Interrupted, and send ``text`` when idle."""
        self.stop_run()
        tid = self._stopping_tid or self._active_turn_id
        self._on_ui_event(
            {
                "type": "turn_end",
                "status": "Interrupted",
                "duration": 0,
                "turn_cost": 0.0,
                "trace_id": "",
                "ok": False,
            }
        )
        self._abandoned_tid = tid
        self._pending_echo_text = str(text or "")
        self._on_ui_event({"type": "user_message", "text": text, "stamp": ""})
        self._when_engine_idle(
            lambda: self._send_to_engine(text),
            attempts=100,
            on_timeout=lambda: self.notify(t("The engine is still busy; send again in a moment."), severity="error"),
        )

    def _clear_stop_watch(self):
        """Forget the pending stop: the engine's turn end arrived in time."""
        self._stopping_tid = None
        if self._stop_timer is not None:
            self._stop_timer.stop()
            self._stop_timer = None

    def _stop_watchdog(self, tid):
        """Close turn ``tid`` locally when the engine has not ended it since Stop."""
        if self._stopping_tid != tid:
            return
        self._stopping_tid = None
        self._stop_timer = None
        self._on_ui_event(
            {"type": "turn_end", "status": "Stopped", "duration": 0, "turn_cost": 0.0, "trace_id": "", "ok": False}
        )
        self._abandoned_tid = tid
        self.notify(t("Stopped. The engine is still unwinding; your next message waits for it."), severity="warning")

    def _when_engine_idle(self, callback, attempts=50, on_timeout=None):
        """Run ``callback`` once the engine is idle, polling every 0.1 s without blocking.

        The UI thread must never wait on the engine: its worker delivers final events
        through ``call_from_thread``, which needs this thread free. After ``attempts``
        polls ``on_timeout`` runs instead (when given).
        """
        busy = self._engine is not None and self._engine.is_running()
        if not busy:
            callback()
            return
        if attempts <= 0:
            if callable(on_timeout):
                on_timeout()
            return
        self.set_timer(0.1, lambda: self._when_engine_idle(callback, attempts - 1, on_timeout))

    def on_click(self, event):
        """Focus the composer when clicking empty space inside ``#neo-composer-box``."""
        widget = getattr(event, "widget", None)
        if widget is None or isinstance(widget, Button):
            return
        if widget.id == "neo-composer":
            return
        box = None
        for b in self.query("#neo-composer-box"):
            box = b
            break
        if box is None:
            return
        in_box = widget is box or box in widget.ancestors
        if not in_box:
            return
        for comp in self.query("#neo-composer"):
            comp.focus()
            if not comp.text:
                comp.cursor_location = (0, 0)
            else:
                lines = comp.text.split("\n")
                comp.cursor_location = (len(lines) - 1, len(lines[-1]))
            break

    def on_neo_composer_submitted(self, event):
        """Send prompt when Enter is pressed in the composer."""
        self._send_from_composer(event.text)

    def on_button_pressed(self, event):
        """Route header, selection bar, composer, and jump-to-latest clicks."""
        bid = event.button.id or ""
        mot = self._settings["motion"]
        if event.button.has_class("neo-hdr-btn") or bid == "neo-primary-btn":
            flash_press(event.button, mot)

        from hotfix_coder.neo_v7.routines_screen import RoutinesScreen

        header_ids = {
            "neo-rail-btn", "neo-harness-btn", "neo-header-name", "neo-history-btn",
            "neo-review-btn", "neo-routines-btn", "neo-server-btn", "neo-save-btn", "neo-keys-btn",
            "neo-shortcuts-btn", "neo-settings-btn",
        }
        from hotfix_coder.neo_v7.server_screen import ServerScreen

        if isinstance(self.screen, ServerScreen) and bid in header_ids:
            event.stop()
            if bid in ("neo-server-btn", "neo-header-name"):
                return
            self.screen.dismiss(None)
            self.call_after_refresh(lambda chosen=bid: self._run_header_button(chosen))
            return
        if isinstance(self.screen, RoutinesScreen) and bid in header_ids:
            event.stop()
            if bid in ("neo-routines-btn", "neo-header-name"):
                return
            self.screen.dismiss(None)
            self.call_after_refresh(lambda chosen=bid: self._run_header_button(chosen))
            return

        self._run_header_button(bid, event)

    def _run_header_button(self, bid, event=None):
        """Run one header or chrome button. ``event`` is present on a live click."""
        if bid == "neo-rail-btn":
            self.action_toggle_rail()
        elif bid == "neo-history-btn":
            self.open_resume_modal()
        elif bid == "neo-review-btn":
            self.open_review_modal()
        elif bid == "neo-routines-btn":
            self.open_routines()
        elif bid == "neo-server-btn":
            self.open_server()
        elif bid == "neo-save-btn":
            self.open_save_chat_menu()
        elif bid == "neo-keys-btn":
            self.open_settings_modal(initial_tab="tab-keys")
        elif bid == "neo-shortcuts-btn":
            self.open_shortcuts_modal()
        elif bid == "neo-settings-btn":
            self.open_settings_modal()
        elif bid == "neo-header-name":
            self._begin_header_rename()
        elif bid == "neo-harness-btn":
            self.open_harness_modal()
        elif bid == "neo-sel-copy":
            if self._selected_text:
                self.copy_text_with_toast(self._selected_text, t("Selection copied"))
                self.clear_selection()
        elif bid == "neo-sel-quote":
            self.action_quote_selection()
        elif bid == "neo-sel-clear":
            self.clear_selection()
        elif bid == "neo-mode-btn":
            self.open_mode_modal()
        elif bid == "neo-model-btn":
            if self._state.get("model_ready") is False:
                self.open_add_connection()
            else:
                self.open_model_modal()
        elif bid == "neo-think-btn":
            self.open_think_modal()
        elif event.button.has_class("neo-attach-chip"):
            self._remove_attachment_button(bid)
        elif bid == "neo-primary-btn":
            # Send always sends; during a run ``_submit_prompt`` turns it into a steer.
            self._send_from_composer(self.query_one("#neo-composer", NeoComposer).text)
        elif bid == "neo-cancel-edit":
            self.cancel_edit()
        elif bid == "neo-jump-latest":
            self.action_jump_latest()


def launch_neo_v7(engine, open_engine=None):
    """Run the live Neo V7 interface bound to ``engine`` with ``TerminalInputGuard``.

    ``open_engine(generation_id, resume="", workspace="", carry=None)`` lets the
    interface switch harness while it stays open; without it a switch exits and
    execs the other build. Returns the engine that was current at exit.
    """
    with TerminalInputGuard():
        from hotfix_harness.config import save_user_settings

        app = NeoV7App(engine=engine, save_settings=save_user_settings, open_engine=open_engine)
        app.run()
    return app.engine


def _parse_args(argv):
    """Parse CLI flags for ``hotfix neo-v7 --shots``."""
    parser = argparse.ArgumentParser(prog="hotfix neo-v7", description="Live Neo V7 interface")
    parser.add_argument("--skip-onboarding", action="store_true")
    parser.add_argument("--palette", choices=list(PALETTES.keys()), default="flame")
    parser.add_argument("--rail", choices=["left", "hidden"], default="hidden")
    parser.add_argument("--density", choices=["live", "folded", "expanded"], default="live")
    parser.add_argument("--motion", choices=["full", "subtle", "off"], default="full")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), default=None)
    parser.add_argument("--language", choices=language_ids(), default=None, help="Override interface language")
    parser.add_argument("--shots", default=None, help="Render verification SVGs into directory and exit")
    return parser.parse_args(argv)


def _capture_shots(out_dir, settings):
    """Run headless SVG captures of key Neo V7 states into ``out_dir``."""
    import asyncio

    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)

    async def _run():
        app_welcome = NeoV7App(settings=settings, skip_onboarding=True)
        async with app_welcome.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.2)
            app_welcome.save_screenshot(str(target / "01_welcome_forge.svg"))

        app_narrow = NeoV7App(settings=settings, skip_onboarding=True)
        async with app_narrow.run_test(size=(80, 28)) as pilot:
            await pilot.pause(0.2)
            app_narrow.save_screenshot(str(target / "05_narrow_80.svg"))

        app = NeoV7App(settings=settings, skip_onboarding=True, speed=8.0)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            app._on_ui_event({"type": "user_message", "text": "Inspect auth and runner pipes.", "stamp": "12:00:00.00"})
            app._on_ui_event({"type": "thinking_delta", "hop": 0, "role": "strategist", "delta": "Comparing auth flow and runner gates."})
            app._on_ui_event({"type": "parallel_open", "group": "g1", "label": "2 specialists", "roles": ["scout", "researcher"]})
            app._on_ui_event({"type": "lane_open", "id": "l1", "role": "scout", "label": "Scan auth.py", "parent": None})
            app._on_ui_event({"type": "lane_open", "id": "l2", "role": "researcher", "label": "Check runner.py", "parent": None})
            app._on_ui_event({"type": "lane_step", "id": "l1", "text": "read_file auth.py"})
            app._on_ui_event({"type": "lane_step", "id": "l2", "text": "grep retry runner.py"})
            app._flush_stream_queues()
            await pilot.pause(0.15)
            app.save_screenshot(str(target / "02_running_two_lanes.svg"))

            for tb in app.query(ThoughtBlock):
                tb.toggle()
            # Long enough for the stream-idle check to show the thinking pulse and for
            # its cells to finish easing in.
            await pilot.pause(1.8)
            app.save_screenshot(str(target / "03_thinking_expanded.svg"))

            app._on_ui_event({"type": "lane_close", "id": "l1", "summary": "scanned", "duration": 2, "actions": 1})
            app._on_ui_event({"type": "lane_close", "id": "l2", "summary": "checked", "duration": 2, "actions": 1})
            app._on_ui_event(
                {
                    "type": "prose_delta",
                    "delta": "| File | Status |\n| --- | --- |\n| `auth.py` | Clean |\n| `runner.py` | Ready |\n",
                }
            )
            # Shot 04 also shows the next-step chips mounted under the finished turn.
            app._on_ui_event(
                {"type": "hotfix_next_steps", "steps": ["Run the full test suite", "Tighten the retry backoff"]}
            )
            app._on_ui_event({"type": "turn_end", "status": "Done", "duration": 3, "turn_cost": 0.0012, "trace_id": "abcd1234ef567890", "ok": True})
            # The footer waits behind the paced table text; fast-forward for a stable shot.
            app._flush_stream_queues()
            await pilot.pause(0.2)
            app.save_screenshot(str(target / "04_table.svg"))

        # Pipe-geometry stress shot: three parallel lanes (one with a nested
        # verifier) and a sequential builder, so every gutter and elbow is visible.
        # Expanded density keeps closed lanes unfolded for the same reason.
        six_settings = dict(settings, density="expanded")
        app_six = NeoV7App(settings=six_settings, skip_onboarding=True, speed=8.0)
        async with app_six.run_test(size=(144, 48)) as pilot:
            await pilot.pause(0.1)
            ev = app_six._on_ui_event
            ev({"type": "user_message", "text": "Run six specialists end to end.", "stamp": "12:00:00.00"})
            ev({"type": "thinking_delta", "hop": 0, "role": "strategist", "delta": "Plan one bounded task per specialist."})
            ev({"type": "delegation_open", "id": "d1", "concurrency": "parallel", "count": 3})
            ev({"type": "lane_open", "id": "l1", "role": "scout", "label": "Read exactly one file", "parent": None})
            ev({"type": "lane_open", "id": "l2", "role": "researcher", "label": "Perform exactly one web search", "parent": None})
            ev({"type": "lane_open", "id": "l3", "role": "architect", "label": "Produce a design sketch only", "parent": None})
            ev({"type": "lane_open", "id": "n1", "role": "verifier", "label": "Check the scout's line count", "parent": "l1"})
            ev({"type": "lane_step", "id": "l1", "text": "read_file auth.py"})
            ev({"type": "lane_text", "agent_id": "l2", "delta": "I'll run the single required search."})
            ev({"type": "lane_close", "id": "n1", "summary": "line count confirmed", "duration": 1, "actions": 1})
            for lane_id in ("l1", "l2", "l3"):
                ev({"type": "lane_close", "id": lane_id, "summary": "done", "duration": 2, "actions": 1})
            ev({"type": "delegation_close", "id": "d1"})
            ev({"type": "delegation_open", "id": "d2", "concurrency": "sequential", "count": 1})
            ev({"type": "lane_open", "id": "l4", "role": "builder", "label": "Write greet.py", "parent": None})
            ev({"type": "lane_step", "id": "l4", "text": "write_file greet.py"})
            ev({"type": "lane_close", "id": "l4", "summary": "wrote greet.py", "duration": 1, "actions": 1})
            ev({"type": "delegation_close", "id": "d2"})
            ev({"type": "prose_delta", "delta": "All six specialists finished."})
            ev({"type": "turn_end", "status": "Done", "duration": 6, "turn_cost": 0.0031, "trace_id": "feed1234beef5678", "ok": True})
            app_six._flush_stream_queues()
            await pilot.pause(0.3)
            app_six.save_screenshot(str(target / "06_six_specialists.svg"))

        # Laser-etch edge mid-reveal (needs motion on; with --motion off it is plain text).
        app_etch = NeoV7App(settings=settings, skip_onboarding=True)
        async with app_etch.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            app_etch._on_ui_event({"type": "user_message", "text": "Explain the retry policy.", "stamp": "12:00:00.00"})
            reply = (
                "The runner retries a failed step up to three times with exponential backoff, "
                "starting at half a second and doubling each attempt, so a flaky network call "
                "gets a fair second chance without hammering the service. "
            ) * 3
            app_etch._on_ui_event({"type": "prose_delta", "delta": reply})
            await pilot.pause(0.9)
            app_etch.save_screenshot(str(target / "07_etch_midstream.svg"))

        # History read from above: the tail rows scroll away with the content.
        app_hist = NeoV7App(settings=settings, skip_onboarding=True)
        async with app_hist.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            for turn in range(1, 5):
                app_hist._on_ui_event({"type": "user_message", "text": "Question %d about the runner." % turn, "stamp": "12:0%d:00.00" % turn})
                body = "\n\n".join("Point %d.%d: the runner keeps its state in one place." % (turn, n) for n in range(1, 7))
                app_hist._on_ui_event({"type": "prose_delta", "delta": body})
                app_hist._on_ui_event({"type": "turn_end", "status": "Done", "duration": 2, "turn_cost": 0.001, "trace_id": "", "ok": True})
                app_hist._flush_stream_queues()
            await pilot.pause(0.3)
            app_hist.query_one("#neo-stage", TranscriptScroll).scroll_to(y=12, animate=False)
            await pilot.pause(0.2)
            app_hist.save_screenshot(str(target / "08_scrolled_up.svg"))

        # A long essay reply: soft heading tints, tinted bullets and quote bar, a link,
        # and body text staying paper.
        app_essay = NeoV7App(settings=settings, skip_onboarding=True)
        async with app_essay.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            app_essay._on_ui_event({"type": "user_message", "text": "Write a short essay on retries.", "stamp": "12:00:00.00"})
            essay = (
                "# Why Retries Need Backoff\n\n"
                "A retry is a bet that the failure was temporary. Placed carelessly, it turns "
                "a brief outage into a stampede.\n\n"
                "## The cost of retrying at once\n\n"
                "Every client that fails at the same moment retries at the same moment:\n\n"
                "- the service sees a second wave right when it is weakest\n"
                "- queues fill faster than they drain\n"
                "- timeouts cascade into more retries\n\n"
                "### Exponential backoff with jitter\n\n"
                "> Wait a little, then longer, and never in lockstep.\n\n"
                "Doubling the delay spreads load over time, and random jitter keeps clients "
                "from synchronizing. See the [AWS architecture note](https://aws.amazon.com/builders-library/) "
                "for the long version.\n"
            )
            app_essay._on_ui_event({"type": "prose_delta", "delta": essay})
            app_essay._on_ui_event({"type": "turn_end", "status": "Done", "duration": 4, "turn_cost": 0.0011, "trace_id": "", "ok": True})
            app_essay._flush_stream_queues()
            await pilot.pause(0.6)
            app_essay.save_screenshot(str(target / "09_essay_headings.svg"))

        # Live steering mid-run: the steer card with the Strategist's side reply while both
        # specialists keep working, the quiet Stop in the live row, and Send left as Send.
        app_steer = NeoV7App(settings=settings, skip_onboarding=True)
        async with app_steer.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            app_steer._on_ui_event({"type": "user_message", "text": "Make session saves crash-safe.", "stamp": "12:00:00.00"})
            for ev in SCENARIOS["steer"]:
                if ev["type"] == "lane_close":
                    break
                app_steer._on_ui_event(dict(ev))
            app_steer._flush_stream_queues()
            await pilot.pause(0.4)
            app_steer.save_screenshot(str(target / "10_steer_during_lanes.svg"))

        # First-run greeting and language selection modal.
        app_lang = NeoV7App(settings=settings, skip_onboarding=True)
        async with app_lang.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            app_lang.push_screen(
                OnboardingScreen(
                    app_lang._settings,
                    app_lang._preview_palette,
                    engine=app_lang._engine,
                    start_step="language",
                    on_language_preview=app_lang._preview_language,
                )
            )
            await pilot.pause(0.25)
            app_lang.save_screenshot(str(target / "11_language_greeting.svg"))

    asyncio.run(_run())


def main(argv=None):
    """CLI entrypoint for ``hotfix neo-v7 --shots`` or fixture mode."""
    args = _parse_args(argv or [])
    settings = {
        "palette": args.palette,
        "rail": args.rail,
        "density": args.density,
        "motion": args.motion,
    }
    if args.language:
        settings["language"] = args.language
    if args.shots:
        _capture_shots(args.shots, settings)
        return 0
    with TerminalInputGuard():
        NeoV7App(
            settings=settings,
            skip_onboarding=args.skip_onboarding,
            speed=args.speed,
            start_scenario=args.scenario,
        ).run()
    return 0
