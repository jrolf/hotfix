"""Modal panels for the full-screen interface: Settings, Logs, and the mode picker.

These are the three surfaces a person reaches for when they want to see or change
something *about* the run rather than talk to it:

- ``SettingsModal`` (Ctrl+S, or the ``settings`` button) is the one place that answers
  "what am I running, on what model, with which keys, in which mode" and lets each of
  those be changed. It replaces nothing: the individual shortcuts still jump straight to
  the matching tab, so the fast path stayed fast.
- ``LogsModal`` (Ctrl+L, or the ``logs`` button) shows the session's stamped event log
  and hands out the two export formats: one event as JSON, or the whole run's metadata.
- ``ModePickerModal`` opens from the mode chip, so the active mode can be changed by
  clicking the thing that names it.

Design rules this module follows:

- It is a *view plus intent*. Everything that mutates the engine goes through
  ``app.settings_apply(action, value)``; everything that needs one of the app's richer
  flows (the searchable model picker, guided connection setup, the masked key editor)
  is expressed as a dismiss payload and performed by the app after this screen closes.
  That keeps one seam for tests and keeps the modal from knowing engine internals.
- Facts arrive as plain data in a dict built by the app (see
  ``InterfaceApp.settings_context``). No widget here reads a config file.
- Source stays ASCII: glyphs come from ``rich_terminal.GLYPHS``.
"""

import json

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.rich_repl import GLYPHS, PALETTE
from hotfix_harness.conversation.store import local_time

__all__ = [
    "DismissibleModal",
    "LogsModal",
    "ModePickerModal",
    "SettingsModal",
    "ShortcutsModal",
    "event_summary",
    "local_time",
]


class DismissibleModal(ModalScreen):
    """ModalScreen that dismisses when the user clicks on the dimmed backdrop outside the dialog."""

    def on_click(self, event):
        if event.widget is self:
            event.stop()
            cancel = getattr(self, "action_cancel", None)
            if callable(cancel):
                cancel()
            else:
                self.dismiss(None)


def _plain(text, style=None):
    """Return ``text`` as a ``rich.Text`` with ``style`` (a convenience for one-line rows)."""
    return Text(str(text or ""), style=style)


def _clip(value, limit=120):
    """Return ``value`` collapsed to one line and cut to ``limit`` characters."""
    line = " ".join(str(value or "").split())
    if len(line) <= limit:
        return line
    return line[: limit - 3].rstrip() + "..."


def event_summary(event):
    """Return the one-line gist of a logged event for the log list.

    Deliberately coarse: the list is a table of contents, and the full record is one
    Enter away. A streaming delta never reaches the log, so nothing here needs to cope
    with a one-token row.
    """
    etype = str(event.get("type") or "")
    if etype == "hotfix_user_message":
        return _clip(event.get("text"))
    if etype in ("tool_execution_start", "tool_execution_end"):
        name = str(event.get("toolName") or "tool")
        args = event.get("args")
        detail = ""
        if isinstance(args, dict):
            for key in ("path", "command", "query", "pattern"):
                if args.get(key):
                    detail = _clip(args[key], 60)
                    break
        return ("%s %s" % (name, detail)).strip()
    if etype == "hotfix_turn_result":
        return "%s chars%s" % (
            len(str(event.get("reply") or "")),
            ", error" if event.get("error") else "",
        )
    if etype == "hotfix_reasoning":
        return "thinking, %s chars" % int(event.get("chars") or 0)
    if etype.endswith("_telemetry"):
        return "%s $%.4f" % (event.get("agent_id") or "agent", float(event.get("cost_usd") or 0.0))
    if etype.endswith("_delegation_node"):
        return "%s %s" % (event.get("role") or "specialist", event.get("phase") or "")
    if etype == "mode_changed":
        return "mode %s" % (event.get("mode") or "")
    if etype == "model_changed":
        return "%s/%s" % (event.get("provider") or "", event.get("model") or "")
    if etype == "thinking_level_changed":
        return "thinking %s" % (event.get("level") or "")
    return ""


class ModePickerModal(DismissibleModal):
    """Pick the conversation mode from an aligned table with one-line descriptions.

    Opened by clicking the mode chip in the status strip (or ``Shift+Tab`` to cycle when
    the modal is not wanted). Dismisses with the chosen mode id, or ``None`` on cancel.
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", priority=True)]

    def __init__(self, modes, current, hints=None):
        super().__init__()
        self._modes = list(modes)
        self._current = str(current or "")
        self._hints = dict(hints or {})
        self._index = self._modes.index(self._current) if self._current in self._modes else 0

    def compose(self):
        with Vertical(id="mode-dialog"):
            yield Static(_plain(GLYPHS["brand"] + " Mode", style="bold " + PALETTE["heading"]), id="mode-title")
            yield OptionList(id="mode-list")
            with Horizontal(id="mode-buttons"):
                yield Button("Close", id="mode-close")
            yield Static(
                _plain("Enter choose \u00b7 Esc close \u00b7 Shift+Tab cycles", style=PALETTE["faint"]),
                id="mode-hint",
            )

    def on_mount(self):
        option_list = self.query_one("#mode-list", OptionList)
        col_width = max([len(str(m)) for m in self._modes] or [6]) + 2
        for mode in self._modes:
            row = Text(no_wrap=True, overflow="ellipsis")
            active = mode == self._current
            row.append("* " if active else "  ", style=PALETTE["ok"] if active else PALETTE["faint"])
            color = PALETTE.get("mode_" + mode, PALETTE["mode_auto"])
            row.append(str(mode).ljust(col_width), style="bold " + color)
            hint = _clip(self._hints.get(mode) or "", 64)
            if hint:
                row.append(" |  ", style=PALETTE["faint"])
                row.append(hint, style=PALETTE["muted"])
            option_list.add_option(Option(row))
        option_list.highlighted = self._index
        option_list.focus()

    def on_option_list_option_selected(self, event):
        self.dismiss(self._modes[event.option_index])

    def on_button_pressed(self, event):
        if event.button.id == "mode-close":
            event.stop()
            self.dismiss(None)

    def action_cancel(self):
        self.dismiss(None)


class SettingsModal(DismissibleModal):
    """One tabbed screen for environment facts, the model, credentials, and preferences.

    Tabs are switched by the buttons in ``#settings-tabs`` or by ``Ctrl+1`` through
    ``Ctrl+4``; ``Ctrl+P``, ``Ctrl+K``, ``Ctrl+Y``, and ``Ctrl+O`` still open their tab
    directly because the app passes ``initial_tab``.

    Dismiss payloads (all plain dicts, all optional):

    - ``{"action": "open", "target": "model" | "setup" | "harness"}`` asks the app to run
      one of its richer flows after this screen closes.
    - ``{"action": "edit_key", "name": "BRAVE_API_KEY"}`` asks the app to open the masked
      key editor for that credential (empty ``name`` means "add a custom key").
    - ``{"action": "logs"}`` asks the app to open the event log.
    - ``{"action": "export"}`` asks the app to copy the full metadata bundle.
    """

    BINDINGS = [
        Binding("escape", "cancel", "Close", priority=True),
        Binding("ctrl+1", "tab('environment')", "Environment", priority=True, show=False),
        Binding("ctrl+2", "tab('model')", "Model", priority=True, show=False),
        Binding("ctrl+3", "tab('keys')", "Keys", priority=True, show=False),
        Binding("ctrl+4", "tab('preferences')", "Preferences", priority=True, show=False),
    ]

    TABS = (
        ("environment", "1 Environment"),
        ("model", "2 Model"),
        ("keys", "3 API Keys"),
        ("preferences", "4 Preferences"),
    )

    def __init__(self, context, initial_tab="environment"):
        """Where ``context`` is the plain-data dict from ``InterfaceApp.settings_context``.

        Stored as ``_facts`` rather than ``_context``: ``_context`` is a live attribute on
        Textual's ``MessagePump`` (the no-active-app guard), so shadowing it with a dict
        broke screen teardown. Same data, a name the framework does not own.
        """
        super().__init__()
        self._facts = dict(context or {})
        known = [tab_id for tab_id, _ in self.TABS]
        self._active = initial_tab if initial_tab in known else "environment"

    # ---------------------------------------------------------------- layout

    def compose(self):
        with Vertical(id="settings-dialog"):
            header = Text(no_wrap=True, overflow="ellipsis")
            header.append(GLYPHS["brand"] + " Settings", style="bold " + PALETTE["heading"])
            header.append("   %s  %s" % (GLYPHS["dot"], self._facts.get("title") or ""),
                          style=PALETTE["muted"])
            yield Static(header, id="settings-title")
            with Horizontal(id="settings-tabs"):
                for tab_id, label in self.TABS:
                    yield Button(label, id="settings-tab-" + tab_id, classes="settings-tab")
            with Vertical(id="settings-environment", classes="settings-pane"):
                yield Static("", id="settings-env-body")
                with Horizontal(classes="settings-buttons"):
                    yield Button("Copy env summary", id="settings-copy-env")
                    yield Button("Open logs", id="settings-open-logs")
                    yield Button("Copy metadata", id="settings-export")
                    yield Button("Close", id="settings-close")
            with Vertical(id="settings-model", classes="settings-pane"):
                yield Static("", id="settings-model-body")
                with Horizontal(classes="settings-buttons"):
                    yield Button("Choose model", id="settings-choose-model", variant="primary")
                    yield Button("Connect or change source", id="settings-connect")
                    yield Button("Close", id="settings-close-model")
            with Vertical(id="settings-keys", classes="settings-pane"):
                yield OptionList(id="settings-keys-list")
                with Horizontal(classes="settings-buttons"):
                    yield Button("Add custom key", id="settings-key-add")
                    yield Button("Close", id="settings-close-keys")
            with Vertical(id="settings-preferences", classes="settings-pane"):
                yield OptionList(id="settings-prefs-list")
                with Horizontal(classes="settings-buttons"):
                    yield Button("Close", id="settings-close-prefs")
            yield Static("", id="settings-hint")

    def on_mount(self):
        self._fill_env()
        self._fill_model()
        self._fill_keys()
        self._fill_prefs()
        self._show_tab(self._active)

    def _tab_hint(self, tab_id):
        """Return the one-line hint for a tab, so the hint always describes the open pane."""
        if tab_id == "environment":
            return ("Ctrl+L opens the event log  %s  Copy metadata copies the whole run  %s  Esc closes"
                    % (GLYPHS["dot"], GLYPHS["dot"]))
        if tab_id == "model":
            return ("Choose model searches the catalog  %s  Connect verifies a source before saving  %s  Esc closes"
                    % (GLYPHS["dot"], GLYPHS["dot"]))
        if tab_id == "keys":
            return "Enter set or replace  %s  values save to the 0600 secret file  %s  Esc closes" % (
                GLYPHS["dot"], GLYPHS["dot"])
        return "Enter apply  %s  mode, thinking, theme, and version all persist  %s  Esc closes" % (
            GLYPHS["dot"], GLYPHS["dot"])

    def _show_tab(self, tab_id):
        """Show one pane, hide the rest, and focus that pane's first control."""
        self._active = tab_id
        for known, _ in self.TABS:
            pane = self.query_one("#settings-" + known)
            if known == tab_id:
                pane.remove_class("hidden")
            else:
                pane.add_class("hidden")
            button = self.query_one("#settings-tab-" + known, Button)
            button.variant = "primary" if known == tab_id else "default"
        if tab_id == "keys":
            self.query_one("#settings-keys-list", OptionList).focus()
        elif tab_id == "preferences":
            self.query_one("#settings-prefs-list", OptionList).focus()
        self._set_hint(self._tab_hint(tab_id))

    # ---------------------------------------------------------------- environment

    def _fill_env(self):
        """Render the read-only facts as one selectable block of plain text.

        Plain text rather than a styled row stack on purpose: a person can drag-select any
        line out of it (a session id, a path, the harness version), which is exactly what
        this pane is for. The alignment comes from ``environment_text`` so the on-screen
        block and the copyable summary are the same string.
        """
        self.query_one("#settings-env-body", Static).update(
            Text(self.environment_text(), style=PALETTE["agent_text"])
        )

    def _env_rows(self):
        """Return the Environment tab as ``[(label, value)]``, where ``None`` means a heading.

        One ordered list feeds both the styled pane and :meth:`environment_text`, so the
        screen and the copyable summary can never drift apart.
        """
        rows = []
        versions = self._facts.get("versions") or {}
        rows.append(("Versions", None))
        for label, value in versions.items():
            rows.append((label, str(value or "?")))

        session = self._facts.get("session") or {}
        rows.append(("", ""))
        rows.append(("Session", None))
        for label, key in (
            ("id", "session_id"),
            ("workspace", "cwd"),
            ("mode", "mode"),
            ("profile", "profile"),
            ("turns", "turns"),
            ("record", "record_path"),
            ("events", "events_path"),
        ):
            value = session.get(key)
            if value in (None, ""):
                continue
            rows.append((label, str(value)))

        model = self._facts.get("model") or {}
        rows.append(("", ""))
        rows.append(("Model", None))
        for label, key in (("provider", "provider"), ("model", "model_id"),
                           ("endpoint", "endpoint"), ("status", "status")):
            value = model.get(key)
            if value in (None, ""):
                continue
            rows.append((label, str(value)))

        rows.append(("", ""))
        rows.append(("Keys", None))
        for line_text in self._facts.get("shortcuts") or []:
            rows.append(("", str(line_text)))
        return rows

    def environment_text(self):
        """Return the Environment tab as plain text, ready for a clipboard or a bug report."""
        lines = []
        for label, value in self._env_rows():
            if value is None:
                lines.append(str(label))
            elif isinstance(value, str) and not value:
                lines.append("")
            elif not label:
                lines.append("  " + str(value))
            else:
                lines.append("  %-18s %s" % (label, value))
        return "\n".join(lines)

    # ---------------------------------------------------------------- model

    def _fill_model(self):
        """Render the model pane: what is active now, and the two ways to change it."""
        self.query_one("#settings-model-body", Static).update(
            Text(self.model_text(), style=PALETTE["agent_text"])
        )

    def model_text(self):
        """Return the Model tab as plain text (selectable, and the same text it draws)."""
        model = self._facts.get("model") or {}
        active = "%s/%s" % (model.get("provider") or "?", model.get("model_id") or "?")
        lines = ["Active model", "  " + active]
        status = str(model.get("status") or "").strip()
        if status:
            lines.append("  " + status)
        lines.extend([
            "",
            "Changing the model happens in the searchable picker, so the whole catalog stays",
            "one filter away. Changing the source (OpenRouter or a local server) happens in",
            "guided setup, which verifies the connection before saving anything.",
            "",
            "  Choose model       search the catalog or type provider/model-id",
            "  Connect or source  OpenRouter key, local server, or a custom URL",
        ])
        return "\n".join(lines)

    # ---------------------------------------------------------------- keys

    def _fill_keys(self):
        """List every credential slot with its status; choosing one opens the masked editor.

        ``self._key_targets`` runs parallel to the options, with ``None`` for the disabled
        category headers. That keeps option index and credential identity in one place
        instead of recomputing the offset from the header count on every selection.
        """
        option_list = self.query_one("#settings-keys-list", OptionList)
        option_list.clear_options()
        self._key_targets = []
        category = None
        for row in self._facts.get("credentials") or []:
            if row.get("category") != category:
                category = row.get("category")
                option_list.add_option(Option(_plain(str(category or ""), style="bold " + PALETTE["heading"]),
                                              disabled=True))
                self._key_targets.append(None)
            line = Text(no_wrap=True, overflow="ellipsis")
            line.append("  %-26s " % str(row.get("name") or ""))
            if row.get("configured"):
                line.append("set", style=PALETTE["ok"])
                line.append("  %s %s" % (row.get("source") or "", row.get("masked_hint") or ""),
                            style=PALETTE["muted"])
            else:
                line.append("not set", style=PALETTE["faint"])
            if row.get("purpose"):
                line.append("  %s %s" % (GLYPHS["dot"], row["purpose"]), style=PALETTE["faint"])
            option_list.add_option(Option(line))
            self._key_targets.append(str(row.get("name") or ""))
        if not self._key_targets:
            option_list.add_option(Option(_plain("  No credential slots discovered.", style=PALETTE["faint"]),
                                          disabled=True))
            self._key_targets.append(None)

    def on_option_list_option_selected(self, event):
        if event.option_list.id == "settings-keys-list":
            index = event.option_index
            targets = getattr(self, "_key_targets", [])
            if index is not None and 0 <= index < len(targets) and targets[index]:
                self.dismiss({"action": "edit_key", "name": targets[index]})
            return
        if event.option_list.id == "settings-prefs-list":
            self._apply_pref(event.option_index)

    # ---------------------------------------------------------------- preferences

    def _pref_rows(self):
        """Return ``[(group, action, value, label, active)]`` in the order they are drawn."""
        rows = []
        current_mode = str((self._facts.get("session") or {}).get("mode") or "")
        for mode in self._facts.get("modes") or []:
            rows.append(("Mode", "mode", mode, mode, mode == current_mode))
        current_think = str((self._facts.get("model") or {}).get("thinking") or "")
        for level in self._facts.get("thinking_levels") or []:
            rows.append(("Thinking", "thinking", level, level, level == current_think))
        current_theme = str((self._facts.get("theme") or {}).get("active") or "")
        for theme_id in self._facts.get("themes") or []:
            rows.append(("Theme", "theme", theme_id, theme_id, theme_id == current_theme))
        for harness in self._facts.get("harnesses") or []:
            label = str(harness.get("label") or harness.get("id") or "")
            rows.append(("Hotfix version", "harness", str(harness.get("id") or ""), label,
                         bool(harness.get("active"))))
        return rows

    def _pref_header_count(self):
        """Return how many group headers are drawn above the preference rows.

        One header per group, and every group is contiguous (``_pref_rows`` builds them
        in runs), so counting distinct groups in order is exact. The count is what turns
        an option-list index into an index into ``_pref_rows``.
        """
        seen = []
        for group, _action, _value, _label, _active in self._pref_rows():
            if group not in seen:
                seen.append(group)
        return len(seen)

    def _fill_prefs(self):
        """Draw the preference list with a header per group and a marker on the active row."""
        option_list = self.query_one("#settings-prefs-list", OptionList)
        option_list.clear_options()
        group = None
        for row_group, action, value, label, active in self._pref_rows():
            if row_group != group:
                group = row_group
                option_list.add_option(Option(_plain(str(group), style="bold " + PALETTE["heading"]), disabled=True))
            line = Text(no_wrap=True, overflow="ellipsis")
            line.append("  ")
            line.append("* " if active else "  ", style=PALETTE["ok"] if active else PALETTE["faint"])
            if action == "mode":
                line.append(label, style="bold " + PALETTE.get("mode_" + value, PALETTE["mode_auto"]))
            else:
                line.append(label, style=("bold " + PALETTE["agent_text"]) if active else PALETTE["agent_text"])
            option_list.add_option(Option(line))
        option_list.highlighted = 0

    def _apply_pref(self, option_index):
        """Turn the option the person pressed Enter on into an ``app.settings_apply`` call."""
        headers = self._pref_header_count()
        rows = self._pref_rows()
        pick = option_index - headers
        if not (0 <= pick < len(rows)):
            return
        _group, action, value, _label, _active = rows[pick]
        if action == "harness":
            # Switching builds restarts the process, so the app owns that conversation.
            self.dismiss({"action": "open", "target": "harness", "value": value})
            return
        self.app.settings_apply(action, value)
        # Re-render from fresh app facts so the marker moves to the row now in effect.
        self._facts = self.app.settings_context()
        self._fill_prefs()
        self._set_hint("%s set to %s" % (action.capitalize(), value), color="ok")

    # ---------------------------------------------------------------- shared

    def _set_hint(self, text, color="faint"):
        self.query_one("#settings-hint", Static).update(_plain(str(text), style=PALETTE.get(color, PALETTE["faint"])))

    def on_button_pressed(self, event):
        event.stop()
        bid = str(event.button.id or "")
        if bid.startswith("settings-tab-"):
            self._show_tab(bid[len("settings-tab-"):])
            return
        if bid == "settings-copy-env":
            # Copy in place rather than dismissing: the summary is a read-only fact dump, so
            # closing the screen to hand it over would be a regression in convenience.
            self.app.copy_text(self.environment_text(), "environment")
            self._set_hint("Copied the environment summary.", color="ok")
            return
        if bid == "settings-key-add":
            self.dismiss({"action": "edit_key", "name": ""})
            return
        if bid.startswith("settings-close"):
            self.dismiss(None)
            return
        if bid == "settings-choose-model":
            self.dismiss({"action": "open", "target": "model"})
            return
        if bid == "settings-connect":
            self.dismiss({"action": "open", "target": "setup"})
            return
        if bid == "settings-open-logs":
            self.dismiss({"action": "logs"})
            return
        if bid == "settings-export":
            self.dismiss({"action": "export"})
            return

    def action_tab(self, tab_id):
        self._show_tab(tab_id)

    def action_cancel(self):
        self.dismiss(None)


class LogsModal(DismissibleModal):
    """The session's stamped event log, with the two export formats one keystroke away.

    Rows are ``local time | event id | type | gist`` newest first, because the last thing
    that happened is what a person is usually chasing. The filter matches an event id, a
    type, a tool name, or any text in the record, so pasting a stamp from a message footer
    lands on that exact event. Enter shows the whole record as JSON.

    Dismiss payloads: ``{"action": "copy", "text": ...}``, ``{"action": "export"}`` (full
    metadata bundle), ``{"action": "save"}`` (write the bundle beside the session), or
    ``None``.
    """

    BINDINGS = [
        Binding("escape", "cancel", "Close", priority=True),
        Binding("ctrl+o", "toggle_order", "Newest first", priority=True, show=False),
    ]

    def __init__(self, events, log_path="", export_json="", title=""):
        """Where ``events`` is the stamped list from ``engine.log_events()``, oldest first."""
        super().__init__()
        self._events = list(events or [])
        self._log_path = str(log_path or "")
        self._export_json = str(export_json or "")
        self._title = str(title or "")
        self._newest_first = True
        self._shown = []

    def compose(self):
        with Vertical(id="logs-dialog"):
            header = Text(no_wrap=True, overflow="ellipsis")
            header.append(GLYPHS["brand"] + " Event log", style="bold " + PALETTE["heading"])
            if self._title:
                header.append("   %s  %s" % (GLYPHS["dot"], self._title), style=PALETTE["muted"])
            header.append("   %s  %d events" % (GLYPHS["dot"], len(self._events)), style=PALETTE["muted"])
            if self._log_path:
                header.append("   %s %s" % (GLYPHS["dot"], self._log_path), style=PALETTE["faint"])
            yield Static(header, id="logs-title")
            yield Input(placeholder="Filter by event id, type, tool, or text...", id="logs-filter")
            yield OptionList(id="logs-list")
            yield Static("", id="logs-detail")
            with Horizontal(id="logs-buttons"):
                yield Button("Export Logs", id="logs-save", variant="primary")
                yield Button("Copy event JSON", id="logs-copy-event")
                yield Button("Copy all metadata", id="logs-copy-all")
                yield Button("Close", id="logs-close")
            yield Static("", id="logs-hint")

    def on_mount(self):
        self._rebuild("")
        self.query_one("#logs-filter", Input).focus()
        self._set_hint(
            "type to filter  %s  Enter inspect  %s  Ctrl+O oldest first  %s  Esc close"
            % (GLYPHS["dot"], GLYPHS["dot"], GLYPHS["dot"])
        )

    def _ordered(self):
        """Return the events in display order (newest first by default)."""
        return list(reversed(self._events)) if self._newest_first else list(self._events)

    def _matches(self, event, needle):
        """Return True when ``event`` contains ``needle`` in any field that matters."""
        if not needle:
            return True
        haystack = " ".join((
            str(event.get("event_id") or ""),
            str(event.get("type") or ""),
            str(event.get("toolName") or ""),
            str(event.get("text") or ""),
            str(event.get("role") or ""),
            event_summary(event),
        )).lower()
        return needle in haystack

    def _rebuild(self, query):
        """Refill the list from the current filter."""
        needle = str(query or "").strip().lower()
        option_list = self.query_one("#logs-list", OptionList)
        option_list.clear_options()
        self._shown = [event for event in self._ordered() if self._matches(event, needle)]
        if not self._shown:
            option_list.add_option(Option(_plain("  No events match.", style=PALETTE["faint"]), disabled=True))
            self.query_one("#logs-detail", Static).update(Text(""))
            return
        for event in self._shown:
            line = Text(no_wrap=True, overflow="ellipsis")
            line.append("%s  " % str(event.get("local_time") or "?"), style=PALETTE["faint"])
            line.append("%s  " % str(event.get("event_id") or "?"), style=PALETTE["accent"])
            etype = str(event.get("type") or "")
            line.append("%-24s " % etype, style=PALETTE["heading"] if etype == "hotfix_turn_result" else PALETTE["muted"])
            line.append(event_summary(event), style=PALETTE["agent_text"])
            option_list.add_option(Option(line))
        option_list.highlighted = 0
        self._show_detail(0)

    def _show_detail(self, index):
        """Print the highlighted record as indented JSON under the list."""
        if not (0 <= index < len(self._shown)):
            return
        event = self._shown[index]
        body = json.dumps(event, indent=2, sort_keys=True, default=str)
        lines = body.splitlines()
        shown = lines[:22]
        if len(lines) > len(shown):
            shown.append("... %d more lines, Copy event JSON has all of it" % (len(lines) - len(shown)))
        self.query_one("#logs-detail", Static).update(_plain("\n".join(shown), style=PALETTE["faint"]))

    def on_input_changed(self, event):
        if event.input.id == "logs-filter":
            self._rebuild(event.value)

    def on_input_submitted(self, event):
        # Enter in the filter jumps to the list rather than dismissing, so filtering never
        # loses the person's place.
        if event.input.id == "logs-filter":
            self.query_one("#logs-list", OptionList).focus()

    def on_option_list_option_highlighted(self, event):
        if event.option_list.id == "logs-list" and event.option_index is not None:
            self._show_detail(event.option_index)

    def on_option_list_option_selected(self, event):
        if event.option_list.id == "logs-list":
            self._show_detail(event.option_index)

    def _set_hint(self, text, color="faint"):
        self.query_one("#logs-hint", Static).update(_plain(str(text), style=PALETTE.get(color, PALETTE["faint"])))

    def _selected_event(self):
        """Return the highlighted event dict, or ``None``."""
        option_list = self.query_one("#logs-list", OptionList)
        index = option_list.highlighted
        if index is None or not (0 <= index < len(self._shown)):
            return None
        return self._shown[index]

    def on_button_pressed(self, event):
        event.stop()
        bid = str(event.button.id or "")
        if bid == "logs-copy-event":
            event_record = self._selected_event()
            if event_record is None:
                self._set_hint("Highlight an event first.", color="warn")
                return
            self.dismiss({
                "action": "copy",
                "text": json.dumps(event_record, indent=2, sort_keys=True, default=str),
                "what": "event %s" % event_record.get("event_id"),
            })
            return
        if bid == "logs-copy-all":
            if not self._export_json:
                self._set_hint("Nothing to export yet.", color="warn")
                return
            self.dismiss({"action": "copy", "text": self._export_json, "what": "metadata"})
            return
        if bid == "logs-save":
            self.dismiss({"action": "save"})
            return
        if bid == "logs-close":
            self.dismiss(None)

    def action_toggle_order(self):
        self._newest_first = not self._newest_first
        self._rebuild(self.query_one("#logs-filter", Input).value)
        self._set_hint("Showing %s first" % ("newest" if self._newest_first else "oldest"))

    def action_cancel(self):
        self.dismiss(None)


SHORTCUT_ROWS = (
    ("Enter", "Send message"),
    ("Shift+Enter / Ctrl+J", "Insert newline"),
    ("Shift+Tab", "Cycle or pick mode"),
    ("Ctrl+S", "Open Settings"),
    ("Ctrl+L", "View Logs & export"),
    ("Ctrl+P", "Switch model"),
    ("Ctrl+T", "Color theme"),
    ("Ctrl+K", "API credentials"),
    ("Ctrl+Y", "Copy chat transcript"),
    ("Ctrl+O", "Switch Hotfix version"),
    ("Up / Down", "Walk message history"),
    ("Esc", "Stop running turn or close modal"),
)


class ShortcutsModal(DismissibleModal):
    """Square reference window listing keyboard shortcuts for the interface."""

    BINDINGS = [Binding("escape", "cancel", "Close", priority=True)]

    def compose(self):
        with Vertical(id="shortcuts-dialog"):
            yield Static(_plain(GLYPHS["brand"] + " Keyboard Shortcuts", style="bold " + PALETTE["heading"]), id="shortcuts-title")
            body = Text()
            for idx, (keys, desc) in enumerate(SHORTCUT_ROWS):
                if idx:
                    body.append("\n")
                body.append("  %-24s" % keys, style="bold " + PALETTE["accent"])
                body.append(desc, style=PALETTE["agent_text"])
            yield Static(body, id="shortcuts-body")
            with Horizontal(id="shortcuts-buttons"):
                yield Button("Close", id="shortcuts-close", variant="primary")

    def on_mount(self):
        self.query_one("#shortcuts-close", Button).focus()

    def on_button_pressed(self, event):
        if event.button.id == "shortcuts-close":
            event.stop()
            self.dismiss(None)

    def action_cancel(self):
        self.dismiss(None)
