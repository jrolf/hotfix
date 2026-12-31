"""The routines dashboard: four pages, one page per routine, and one per run.

It covers the chat like a second app and returns to it untouched. Nothing is read until
it opens. While open it reloads the store every few seconds in a worker thread and
redraws only what changed. All wording and ordering is in ``routines_view``.
"""

from datetime import datetime
import json
import os
import subprocess
import sys

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, OptionList, Static
from textual.widgets.option_list import Option

from hotfix_coder.neo_v7 import routines_view as view
from hotfix_coder.neo_v7.header import NeoHeader
from hotfix_coder.neo_v7.i18n import t
from hotfix_coder.neo_v7.kit import NeoInput
from hotfix_coder.neo_v7.markdown import NeoMarkdown
from hotfix_coder.neo_v7.routines_ui import RoutineEditor
from hotfix_coder.neo_v7.syntax import diff_content
from hotfix_coder.neo_v7.tokens import get_palette, status_glyph
from hotfix_harness.routines import invoke, store, waker


REFRESH_S = 3.0
LIVE_TAIL_LINES = 200


def read_data():
    """Read everything the dashboard shows and return it as one dict."""
    return {
        "routines": store.list_routines(),
        "runs": store.load_runs(limit=1000),
        "scheduler": store.load_scheduler(),
        "scheduler_on": waker.is_on(),
        "last_check": waker.last_check(),
        "now": datetime.now(),
    }


def read_run_text(run):
    """Return ``(kind, text)`` for a run: its transcript, or the live log while it is going."""
    folder = store.run_dir(run["routine_id"], run["run_id"])
    live = run.get("state") in store.LIVE_STATES
    path = os.path.join(folder, "live.log" if live else "transcript.md")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        text = ""
    if live:
        lines = text.splitlines()[-LIVE_TAIL_LINES:]
        return "log", "\n".join(lines) or t("Starting...")
    return "markdown", text or t("The full transcript is no longer kept.")


class _ActionButton(Button):
    """One Routines action. The label is the click target; the key is a dim suffix."""

    def __init__(self, key, label):
        text = Text(no_wrap=True)
        text.append(label)
        if key:
            text.append("  ")
            text.append(key, style="dim")
        super().__init__(text, classes="neo-pipe-btn routines-action")
        self._key = key

    def on_button_pressed(self, event):
        """Press this action's key."""
        event.stop()
        self.screen.press(self._key)


class _PageTab(Static):
    """One name in a tab strip."""

    def __init__(self, name, label, active):
        super().__init__(label, classes="routines-tab" + (" active" if active else ""), markup=False)
        self._tab_name = name

    def on_click(self, event):
        """Go to this tab."""
        event.stop()
        self.screen.go_to_tab(self._tab_name)


class RoutinesScreen(Screen):
    """The dashboard. ``page`` is one of ``routines_view.PAGES``, ``routine``, or ``run``."""

    BINDINGS = [
        # Priority, because a scrolling pane would otherwise keep Left and Right.
        Binding("left", "step_tab(-1)", "Previous", show=False, priority=True),
        Binding("right", "step_tab(1)", "Next", show=False, priority=True),
    ]

    def check_action(self, action, parameters):
        """Leave Left and Right to the edit field while it is open."""
        return not (action == "step_tab" and (self._editing or self._editing_routine))

    def __init__(self, page="overview", routine_id="", run_id=""):
        super().__init__()
        self._place = {"page": page, "routine": routine_id, "run": run_id, "tab": "prompt", "version": 0}
        self._trail = []
        self._data = None
        self._filter = "all"
        self._advanced = False
        self._confirm_delete = False
        self._editing = ""
        self._editing_routine = False
        self._message = ""
        self._drawn = {}
        # What each line of the list opens. One routine can have several lines.
        self._row_keys = []
        self._loading = False

    def compose(self):
        """Compose the standard top bar, the Routines toolbar, and the framed body."""
        yield NeoHeader(rename=False, routines_copy=True)
        with Horizontal(id="routines-toolbar"):
            yield Button(view.back_label(), id="routines-back", classes="routines-back")
            yield Horizontal(id="routines-tabs")
        yield Static("", id="routines-health", markup=False)
        yield Horizontal(id="routines-actions")
        yield Static("", id="routines-head", markup=False)
        yield Horizontal(id="routines-subtabs")
        with Vertical(id="routines-body"):
            yield Static(t("Loading routines..."), id="routines-loading")
            yield OptionList(id="routines-list")
            with VerticalScroll(id="routines-text"):
                yield Static("", id="routines-plain", markup=False)
                yield NeoMarkdown("", id="routines-markdown")
            yield RoutineEditor(id="routines-editor")
        yield NeoInput(id="routines-field")
        yield Static("", id="routines-message", markup=False)

    def on_mount(self):
        """Show the frame at once, then load."""
        if int(self.app.size.width or 120) < 120:
            self.add_class("narrow")
        for selector in ("#routines-list", "#routines-text", "#routines-field", "#routines-head",
                         "#routines-subtabs", "#routines-editor"):
            self.query_one(selector).display = False
        self.app._sync_header_icons()
        self.app._paint_header_identity()
        self.app._sync_tooltips()
        self.set_interval(REFRESH_S, self.reload)
        self.reload()

    # -------------------------------------------------------------- loading and drawing

    def reload(self):
        """Read the store in a worker thread and draw it."""
        if self._loading:
            return
        self._loading = True

        def _read():
            try:
                invoke.mark_interrupted()
                invoke.clear_attention() if store.load_scheduler().get("attention") else None
                data = read_data()
            except Exception as exc:
                self.app.call_from_thread(self._load_failed, str(exc))
                return
            self.app.call_from_thread(self._loaded, data)

        self.run_worker(_read, thread=True, group="routines-load")

    def _load_failed(self, reason):
        """Say why the store could not be read and try again on the next refresh."""
        self._loading = False
        self._say(t("Could not read routines: %(detail)s", detail=reason))

    def _loaded(self, data):
        """Keep the new data and draw it."""
        self._loading = False
        self._data = data
        if self.is_attached:
            self._draw()

    def on_resize(self, _event):
        """Lay the columns out again for the new width."""
        if self._data is not None:
            self._draw()

    def _once(self, name, value):
        """Return True when ``value`` differs from what ``name`` was last drawn with."""
        if self._drawn.get(name) == value:
            return False
        self._drawn[name] = value
        return True

    def _routine(self):
        """Return the routine on screen, or ``None``."""
        for routine in self._data["routines"]:
            if routine["id"] == self._place["routine"]:
                return routine
        return None

    def _run(self, run_id=""):
        """Return a run by id, by default the one on screen."""
        wanted = run_id or self._place["run"]
        for run in self._data["runs"]:
            if run["run_id"] == wanted:
                return run
        return None

    def _draw(self):
        """Draw the current page from the data in hand."""
        place = self._place
        page = place["page"]
        routine = self._routine() if page == "routine" else None
        run = self._run() if page == "run" else None
        if (page == "routine" and routine is None) or (page == "run" and run is None):
            # What was on screen was deleted. Fall back to its list.
            self._place = dict(place, page="routines" if page == "routine" else "runs")
            self._trail = []
            return self._draw()

        self.query_one("#routines-loading").display = False
        self.query_one("#routines-editor").display = False
        self.query_one("#routines-health", Static).update(view.scheduler_text(self._data))
        self._draw_tabs("#routines-tabs", [(name, t(view.PAGE_NAMES[name])) for name in view.PAGES],
                        page if page in view.PAGES else "")
        if self._editing_routine:
            self._draw_editor()
            return

        head = []
        rows = None
        body = None
        if page == "overview":
            rows = view.overview_rows(self._data)
        elif page == "routines":
            rows = view.routine_rows(self._data)
        elif page == "runs":
            head = [t("Showing: %(filter)s", filter=t(view.FILTER_WORDS[self._filter]))]
            rows = view.run_rows(self._data, chosen=self._filter)
        elif page == "schedule":
            rows = view.agenda_rows(self._data)
        elif page == "routine":
            head = view.routine_header(routine)
            rows, body = self._routine_tab(routine)
        else:
            head = view.run_header(run, self._data)
            body = read_run_text(run)

        subtabs = [(name, t(view.TAB_NAMES[name])) for name in view.TABS] if page == "routine" else []
        self._draw_tabs("#routines-subtabs", subtabs, "versions" if place["tab"] == "version" else place["tab"])
        self.query_one("#routines-subtabs").display = bool(subtabs)
        head_box = self.query_one("#routines-head", Static)
        head_box.display = bool(head)
        if self._once("head", head):
            words = Text("\n".join(head))
            words.stylize("bold", 0, len(head[0]) if head and page in ("routine", "run") else 0)
            head_box.update(words)
        self._draw_rows(rows)
        self._draw_body(body)
        self._draw_keys()

    def _routine_tab(self, routine):
        """Return ``(rows, body)`` for the routine tab on screen; one of them is ``None``."""
        tab = self._place["tab"]
        if tab == "triggers":
            return view.trigger_rows(routine, self._data), None
        if tab == "settings":
            return view.setting_rows(routine, self._advanced), None
        if tab == "history":
            return view.run_rows(self._data, routine["id"]), None
        if tab == "versions":
            return view.version_rows(store.list_versions(routine["id"]), self._data["now"]), None
        if tab == "version":
            older = self._version(self._place["version"])
            lines = view.version_diff(older, routine) if older else []
            title = t("Version %(number)d, compared with now", number=self._place["version"])
            return None, ("diff", [title, ""] + (lines or [t("No difference.")]))
        return None, ("plain", routine["prompt"])

    def _version(self, number):
        """Return one saved version of the routine on screen, or ``None``."""
        for version in store.list_versions(self._place["routine"]):
            if version["version"] == number:
                return store.normalize_routine(version)
        return None

    def _draw_tabs(self, selector, names, active):
        """Rebuild a tab strip when it changed."""
        if not self._once(selector, (names, active)):
            return
        strip = self.query_one(selector, Horizontal)
        strip.remove_children()
        strip.mount(*[_PageTab(name, label, name == active) for name, label in names])

    def _draw_rows(self, rows):
        """Fill the list, keeping the highlight on the same thing."""
        olist = self.query_one("#routines-list", OptionList)
        olist.display = rows is not None
        if rows is None:
            self._row_keys = []
            self._drawn.pop("rows", None)
            return
        width = max(40, self.size.width - 8)
        lines = view.layout(rows, width)
        if not self._once("rows", (lines, [row.get("state") for row in rows])):
            return
        place = (self._place["page"], self._place["tab"], self._place["routine"])
        same_page = self._drawn.get("rows_place") == place
        kept = self._selected_key() if same_page else ""
        self._drawn["rows_place"] = place
        palette = get_palette(self.app._settings["palette"])
        options = []
        keys = []
        for row, line in zip(rows, lines):
            if "heading" in row:
                if row["heading"] and options:
                    options.append(Option("", disabled=True))
                    keys.append("")
                options.append(Option(Text("  " + line, style="bold " + palette["muted"], no_wrap=True), disabled=True))
                keys.append("")
                continue
            text = Text(no_wrap=True, overflow="ellipsis")
            state = row.get("state") or ""
            glyph, color = self._mark(state, palette)
            text.append(glyph + " ", style=color)
            text.append(line)
            options.append(Option(text, disabled=not row["key"]))
            keys.append(row["key"])
        self._row_keys = keys
        olist.clear_options()
        olist.add_options(options)
        wanted = keys.index(kept) if kept and kept in keys else None
        if wanted is None:
            wanted = next((index for index, key in enumerate(keys) if key), None)
        olist.highlighted = wanted
        if not self._editing:
            olist.focus()

    def _mark(self, state, palette):
        """Return the one-cell status mark of a row and its color."""
        if state in store.LIVE_STATES:
            return status_glyph("running", motion=self.app._settings["motion"]), palette["heat"][2]
        if state == "succeeded":
            return status_glyph("ok"), palette["ok"]
        if state in store.PROBLEM_STATES:
            return status_glyph("failed"), palette["warn"]
        return " ", palette["muted"]

    def _draw_body(self, body):
        """Fill the text pane: a prompt, a diff, a live log, or a transcript."""
        pane = self.query_one("#routines-text", VerticalScroll)
        pane.display = body is not None
        if body is None or not self._once("body", body):
            return
        kind, text = body
        plain = self.query_one("#routines-plain", Static)
        rich = self.query_one("#routines-markdown", NeoMarkdown)
        plain.display = kind != "markdown"
        rich.display = kind == "markdown"
        if kind == "markdown":
            rich.update(text)
        elif kind == "diff":
            plain.update(diff_content(text))
        else:
            plain.update(text)
        if kind == "log":
            pane.scroll_end(animate=False)
        elif self._once("body_place", (self._place["page"], self._place["run"], self._place["tab"], self._place["version"])):
            pane.scroll_home(animate=False)
        pane.focus()

    def _keys(self):
        """Return the key line of the page on screen."""
        page = self._place["page"]
        if self._confirm_delete:
            return view.key_line("delete")
        if page == "schedule" and not self._data["scheduler_on"]:
            page = "schedule_off"
        run = self._run() if page == "run" else None
        routine = self._routine() if page == "routine" else None
        return view.key_line(
            page, self._place["tab"], live=bool(run and run.get("state") in store.LIVE_STATES),
            paused=bool(self._data["scheduler"].get("paused")), enabled=bool(routine is None or routine["enabled"]),
        )

    def _draw_keys(self):
        """Rebuild the action buttons when they changed."""
        keys = self._keys()
        if not self._once("keys", keys):
            return
        bar = self.query_one("#routines-actions", Horizontal)
        bar.remove_children()
        bar.mount(*[_ActionButton(key, label) for key, label in keys])

    def _draw_editor(self):
        """Show the in-place editor for the routine on screen."""
        routine = self._routine()
        self.query_one("#routines-list").display = False
        self.query_one("#routines-text").display = False
        editor = self.query_one("#routines-editor", RoutineEditor)
        editor.display = True
        # Reload would otherwise refill the fields every few seconds and wipe typing.
        if routine is not None and self._once("editor", routine.get("id") or ""):
            editor.load(routine)
        self._draw_keys()

    def _say(self, text):
        """Show one line above the keys."""
        self._message = text
        self.query_one("#routines-message", Static).update(text)

    # -------------------------------------------------------------- moving around

    def _selected_key(self):
        """Return the key of the highlighted row, or ``""``."""
        olist = self.query_one("#routines-list", OptionList)
        if olist.highlighted is None or olist.highlighted >= len(self._row_keys):
            return ""
        return self._row_keys[olist.highlighted]

    def _go(self, **changes):
        """Open another place and remember this one for Back."""
        self._trail.append(dict(self._place))
        self._place = dict(self._place, **changes)
        self._confirm_delete = False
        self._say("")
        self._draw()

    def go_to_tab(self, name):
        """Open a page or a routine tab. Tabs do not add a step to Back."""
        if self._data is None:
            return
        if name in view.PAGES:
            self._trail = []
            self._place = dict(self._place, page=name, tab="prompt")
        else:
            self._place = dict(self._place, tab=name)
        self._confirm_delete = False
        self._say("")
        self._draw()

    def action_step_tab(self, step):
        """Left and Right walk the tabs of this page."""
        page = self._place["page"]
        if page == "run" or self._editing:
            return
        names = view.TABS if page == "routine" else view.PAGES
        current = self._place["tab"] if page == "routine" else page
        current = "versions" if current == "version" else current
        self.go_to_tab(names[(names.index(current) + step) % len(names)])

    def action_back(self):
        """Close the field, take back a delete, go one step back, or return to the chat."""
        if self._editing_routine:
            self._close_editor()
        elif self._editing:
            self._close_field()
        elif self._confirm_delete:
            self._confirm_delete = False
            self._say("")
            self._draw()
        elif self._trail:
            self._place = self._trail.pop()
            self._say("")
            self._draw()
        else:
            self.dismiss(None)

    def on_option_list_option_selected(self, event):
        """Open the row, or change the setting on it."""
        event.stop()
        kind, _colon, name = self._row_keys[event.option_index].partition(":")
        if kind == "routine":
            self._go(page="routine", routine=name, tab="prompt")
        elif kind == "run":
            self._go(page="run", run=name)
        elif kind == "version":
            self._go(tab="version", version=int(name))
        elif kind == "advanced":
            self._advanced = not self._advanced
            self._draw()
        elif kind == "trigger":
            self._toggle_trigger(name)
        elif kind == "setting":
            self._change_setting(name)

    def on_option_list_option_highlighted(self, event):
        """Explain the setting under the highlight."""
        if event.option_index >= len(self._row_keys):
            # A highlight event from the list as it was before this redraw.
            return
        kind, _colon, name = self._row_keys[event.option_index].partition(":")
        if kind == "setting" and not self._editing:
            self._say(t(view.SETTING_HELP[name]))

    # -------------------------------------------------------------- actions

    def on_key(self, event):
        """Run the action a key names, when this page offers it."""
        if self._editing or self._editing_routine or self._data is None:
            return
        if event.key in [key for key, _label in self._keys()]:
            event.stop()
            self.press(event.key)

    def press(self, key):
        """Carry out one key of the key line."""
        if self._data is None:
            return
        actions = {
            "n": self._new, "r": self._run_now, "s": self._stop, "p": self._pause,
            "e": self._edit, "d": self._delete, "f": self._next_filter, "c": self._continue,
            "o": self._open_or_turn_on, "y": self._copy, "v": self._restore,
            "left/right": lambda: self.action_step_tab(1),
        }
        try:
            actions[key]()
        except (OSError, ValueError) as exc:
            self._say(str(exc))

    def _target_routine(self):
        """Return the id of the routine a key acts on."""
        if self._place["page"] == "routine":
            return self._place["routine"]
        kind, _colon, name = self._selected_key().partition(":")
        if kind == "routine":
            return name
        run = self._target_run()
        return run["routine_id"] if run else ""

    def _target_run(self):
        """Return the run a key acts on, or ``None``."""
        if self._place["page"] == "run":
            return self._run()
        kind, _colon, name = self._selected_key().partition(":")
        return self._run(name) if kind == "run" else None

    def _hand_to_agent(self, text):
        """Return to the chat and let the agent take it from there."""
        app = self.app
        self.dismiss(None)
        app.call_after_refresh(app.routines_ask_agent, text)

    def _new(self):
        self._hand_to_agent(t("Help me create a routine. Ask me what it should do and when."))

    def _edit(self):
        """Open the in-place editor for the routine on screen."""
        routine = self._routine()
        if routine is None:
            routine_id = self._target_routine()
            routine = store.load_routine(routine_id) if routine_id else None
        if routine is None:
            return
        if self._place["page"] != "routine":
            self._go(page="routine", routine=routine["id"], tab="prompt")
        self._editing_routine = True
        self._draw()

    def _run_now(self):
        routine_id = self._target_routine()
        if not routine_id:
            return
        run = self._target_run()
        result = invoke.invoke(routine_id, "person", input_text=(run or {}).get("input") or "")
        self._say(t("Started.") if result["ok"] else result["reason"])
        self.reload()

    def _stop(self):
        run = self._target_run()
        if run is None or not invoke.request_stop(run["run_id"]):
            self._say(t("Select a run that is going."))
            return
        self._say(t("Stopping..."))
        # A run that does not answer is ended by force after a few seconds.
        self.run_worker(lambda: invoke.stop_run(run["run_id"]), thread=True, group="routines-stop")

    def _pause(self):
        if self._place["page"] == "overview":
            if self._data["scheduler"].get("paused"):
                invoke.resume_all()
                self._say(t("Routines can run again."))
            else:
                self._say(t("Everything is paused. Runs asked to stop: %(count)d.", count=invoke.pause_all()))
        else:
            routine = store.load_routine(self._target_routine())
            if routine is None:
                return
            store.set_enabled(routine["id"], not routine["enabled"])
            words = t("%(name)s is paused.") if routine["enabled"] else t("%(name)s can run again.")
            self._say(words % {"name": routine["name"]})
        self.reload()

    def _delete(self):
        routine = self._routine()
        if not self._confirm_delete:
            self._confirm_delete = True
            self._say(t("Delete %(name)s? Its runs stay in the log.", name=routine["name"]))
            self._draw()
            return
        store.remove_routine(routine["id"])
        self._confirm_delete = False
        self._trail = []
        self._place = dict(self._place, page="routines", routine="")
        self._say(t("%(name)s is deleted.", name=routine["name"]))
        self.reload()

    def _next_filter(self):
        place = view.FILTERS.index(self._filter)
        self._filter = view.FILTERS[(place + 1) % len(view.FILTERS)]
        self._draw()

    def _toggle_trigger(self, trigger_id):
        routine = self._routine()
        triggers = [dict(trigger) for trigger in routine["triggers"]]
        for trigger in triggers:
            if trigger["id"] == trigger_id:
                trigger["enabled"] = not trigger["enabled"]
        store.save_routine(dict(routine, triggers=triggers))
        self.reload()

    def _restore(self):
        older = self._version(self._place["version"])
        if older is None:
            return
        saved = store.save_routine(older)
        self.action_back()
        self._say(t("Restored as version %(number)d.", number=saved["version"]))
        self.reload()

    def _copy(self):
        run = self._run()
        saved = store.read_json(os.path.join(store.run_dir(run["routine_id"], run["run_id"]), "run.json"), {}) or {}
        self.app.copy_text_with_toast(saved.get("reply") or run.get("summary") or "", t("Result copied"))

    def _open_or_turn_on(self):
        """``o`` opens the run's folder on a run, and turns the scheduler on from Schedule."""
        if self._place["page"] == "schedule":
            self._say(t("Turning on..."))

            def _told(words):
                if self.is_attached:
                    self._say(words)
                    self.reload()

            self.app.routines_turn_on(_told)
            return
        run = self._run()
        folder = store.run_dir(run["routine_id"], run["run_id"])
        if sys.platform.startswith("win"):
            os.startfile(folder)
            return
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _continue(self):
        """Copy the run into chat History and open it there."""
        run = self._run()
        session_id, cwd = copy_run_to_history(run)
        app = self.app
        here = os.path.realpath(app._session_cwd()) == os.path.realpath(cwd)
        if here and not app._state.get("running"):
            self.dismiss(None)
            app.call_after_refresh(app._load_session, session_id)
            return
        from hotfix_coder.neo_v7.app import neo_argv

        argv = neo_argv("--resume", session_id)
        ok, detail = app._open_terminal(argv, cwd)
        if ok:
            self._say(t("Opened in a new %(app)s window.", app=detail))
        else:
            app._copy_window_command(argv, cwd, t("No terminal opened. The command is copied."))

    # -------------------------------------------------------------- the edit field

    def _change_setting(self, key):
        """Step a choice, or open the field for text and numbers."""
        kind, _choices = view.setting_kind(key)
        routine = self._routine()
        if kind == "choice":
            store.save_routine(view.with_setting(routine, key))
            self.reload()
            return
        self._editing = key
        field = self.query_one("#routines-field", NeoInput)
        field.value = view.field_text(routine, key)
        field.display = True
        field.focus()
        self._say(t(view.SETTING_HELP[key]))

    def _close_field(self):
        """Put the field away and return to the list."""
        self._editing = ""
        self.query_one("#routines-field").display = False
        self.query_one("#routines-list").focus()

    def _close_editor(self):
        """Leave the in-place editor and redraw the routine."""
        self._editing_routine = False
        editor = self.query_one("#routines-editor", RoutineEditor)
        editor.display = False
        self._drawn.pop("keys", None)
        self._drawn.pop("editor", None)
        self._draw()

    def on_routine_editor_saved(self, event):
        """Save the edited routine as a new version."""
        event.stop()
        try:
            saved = store.save_routine(event.routine, "person")
        except (OSError, ValueError) as exc:
            self.query_one("#routines-editor", RoutineEditor).show_problem(str(exc))
            return
        self._editing_routine = False
        self._say(t("Saved as version %(number)d.", number=saved["version"]))
        self.reload()

    def on_routine_editor_revise(self, event):
        """Hand the change back to the agent, as Edit used to do."""
        event.stop()
        routine = self._routine() or event.routine
        self._hand_to_agent(t("I want to change the routine \"%(name)s\" (%(id)s). Ask me what should change.",
                              name=routine["name"], id=routine["id"]))

    def on_routine_editor_cancelled(self, event):
        """Leave the editor without saving."""
        event.stop()
        self._close_editor()

    def on_button_pressed(self, event):
        """Back is the filled button. Header buttons are handled by the app."""
        if (event.button.id or "") == "routines-back":
            event.stop()
            self.action_back()

    def on_input_submitted(self, event):
        """Save the field, or say what is wrong and keep it open."""
        if not self._editing:
            return
        event.stop()
        try:
            store.save_routine(view.with_setting(self._routine(), self._editing, event.value))
        except (OSError, ValueError) as exc:
            self._say(str(exc))
            return
        self._close_field()
        self.reload()


def copy_run_to_history(run):
    """Copy a run's session into chat History under a new id; return ``(session id, folder)``."""
    from hotfix_harness.conversation.store import default_sessions_dir, new_session_id, session_record_path

    folder = os.path.join(store.run_dir(run["routine_id"], run["run_id"]), "session")
    found = []
    for root, _folders, names in os.walk(folder):
        found.extend(os.path.join(root, name) for name in names if name.endswith(".json"))
    if not found:
        raise ValueError(t("This run's transcript is no longer kept."))
    with open(found[0], "r", encoding="utf-8") as handle:
        record = json.load(handle)
    record["session_id"] = new_session_id()
    record["name"] = "%s, %s" % (run.get("name") or run["routine_id"], str(run.get("started_at") or "")[:10])
    path = session_record_path(default_sessions_dir(), record["cwd"], record["session_id"])
    store.write_json(path, record)
    return record["session_id"], record["cwd"]
