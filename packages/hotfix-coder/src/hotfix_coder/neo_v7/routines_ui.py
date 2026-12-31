"""Routines in the chat: the approval card, and the app's side of proposals, runs, and the scheduler.

``RoutinesMixin`` is the app's half, kept out of ``app.py`` so that file only calls into
it. An agent proposes a routine by writing a file (``hotfix routines propose``). While a
turn runs, the app looks for files meant for this window and shows each as a
``RoutineCard``. The same poll also runs ``hotfix app`` requests. The click is
handled here and never spends a model turn.
"""

from datetime import datetime
import os
import time

from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import Button, Static, TextArea

from hotfix_coder.app_actions import take_actions
from hotfix_coder.neo_v7 import routines_view as view
from hotfix_coder.neo_v7.i18n import t
from hotfix_coder.neo_v7.kit import NeoInput
from hotfix_coder.neo_v7.syntax import diff_content
from hotfix_harness.routines import invoke, schedule, store, tick, waker


# How long after a turn ends to keep looking for a card the agent asked for.
PROPOSAL_TAIL_S = 5.0


class RoutineEditor(Vertical):
    """In-place editor for a routine draft or a saved routine.

    The prompt is a text box, name and folder are fields, and the schedule is
    the JSON form of the trigger list. Save Changes validates the draft.
    Ask Hotfix to Revise keeps the old chat path. Cancel Edit leaves without saving.
    """

    class Saved(Message):
        """The person saved a sound draft."""

        def __init__(self, routine):
            super().__init__()
            self.routine = routine

    class Revise(Message):
        """The person asked Hotfix to revise the draft in the chat."""

        def __init__(self, routine):
            super().__init__()
            self.routine = routine

    class Cancelled(Message):
        """The person left the editor without saving."""

    def __init__(self, **kwargs):
        super().__init__(classes="routine-editor", **kwargs)
        self._routine = {}

    def compose(self):
        """Compose the name, folder, prompt, schedule, example, problem line, and buttons."""
        yield Static(t("Name"), classes="routine-editor-label")
        yield NeoInput(id="routine-edit-name")
        yield Static(t("Folder"), classes="routine-editor-label")
        yield NeoInput(id="routine-edit-folder")
        yield Static(t("Prompt"), classes="routine-editor-label")
        yield TextArea("", id="routine-edit-prompt")
        yield Static(t("Schedule"), classes="routine-editor-label")
        yield TextArea("", id="routine-edit-schedule")
        yield Static(view.trigger_example(), classes="routine-editor-example", markup=False)
        yield Static("", classes="routine-editor-problem", markup=False)
        with Horizontal(classes="routine-editor-actions"):
            yield Button(t("Save Changes"), id="routine-edit-save", classes="neo-pipe-btn")
            yield Button(t("Ask Hotfix to Revise"), id="routine-edit-revise", classes="neo-pipe-btn")
            yield Button(t("Cancel Edit"), id="routine-edit-cancel", classes="neo-pipe-btn")

    def load(self, routine):
        """Fill the fields from ``routine``."""
        self._routine = dict(routine or {})
        self.query_one("#routine-edit-name", NeoInput).value = str(self._routine.get("name") or "")
        self.query_one("#routine-edit-folder", NeoInput).value = str(self._routine.get("cwd") or "")
        self.query_one("#routine-edit-prompt", TextArea).text = str(self._routine.get("prompt") or "")
        self.query_one("#routine-edit-schedule", TextArea).text = view.trigger_json(self._routine)
        self.show_problem("")

    def show_problem(self, text):
        """Show one validation problem, or clear the line."""
        box = self.query_one(".routine-editor-problem", Static)
        box.update(text)
        box.display = bool(text)

    def on_button_pressed(self, event):
        """Save, revise, or cancel."""
        bid = event.button.id or ""
        if bid not in ("routine-edit-save", "routine-edit-revise", "routine-edit-cancel"):
            return
        event.stop()
        if bid == "routine-edit-cancel":
            self.post_message(self.Cancelled())
            return
        if bid == "routine-edit-revise":
            self.post_message(self.Revise(self._routine))
            return
        try:
            edited = view.edited_routine(
                self._routine,
                self.query_one("#routine-edit-name", NeoInput).value,
                self.query_one("#routine-edit-folder", NeoInput).value,
                self.query_one("#routine-edit-prompt", TextArea).text,
                self.query_one("#routine-edit-schedule", TextArea).text,
            )
        except (OSError, ValueError) as exc:
            self.show_problem(str(exc))
            return
        self.post_message(self.Saved(edited))


class RoutineCard(Vertical):
    """One question about routines: a title, a few facts, and up to four short choices.

    ``lines`` is ``[(label, value)]``. ``detail`` is text a click on the first line opens:
    the full prompt, or the diff of an edit. ``choices`` is ``[(id, label)]``; Escape
    answers with the last one, which is always the way out.
    """

    can_focus = True

    def __init__(self, title, name, lines, choices, on_answer, detail=None, note="", routine=None, **kwargs):
        super().__init__(classes="neo-routine-card", **kwargs)
        self._title = title
        self._name = name
        self._lines = list(lines)
        self._choices = list(choices)
        self._on_answer = on_answer
        self._detail = detail
        self._note = note
        self.routine = dict(routine) if routine else None
        self._editing = False
        self.answered = False

    def compose(self):
        """Compose the title, the facts, the folded detail, the result line, and the choices."""
        yield Static(self._title, classes="routine-card-title")
        if self._name:
            yield Static(self._name, classes="routine-card-name", markup=False)
        if self._note:
            yield Static(self._note, classes="routine-card-note", markup=False)
        wide = max([len(label) for label, _value in self._lines] or [0]) + 2
        for index, (label, value) in enumerate(self._lines):
            opens = " routine-card-opens" if index == 0 and self._detail is not None else ""
            with Horizontal(classes="routine-card-line" + opens):
                tag = Static(label, classes="routine-card-label", markup=False)
                tag.styles.width = wide
                yield tag
                yield Static(value, classes="routine-card-value", markup=False)
        if self._detail is not None:
            yield Static(self._detail, classes="routine-card-detail", markup=False)
        yield Static("", classes="routine-card-result", markup=False)
        yield RoutineEditor()
        with Horizontal(classes="routine-card-actions"):
            for index, (choice, label) in enumerate(self._choices):
                first = " routine-card-first" if index == 0 else ""
                yield Button(label, id="routine-choice-%s" % choice, classes="routine-card-btn" + first)

    def on_mount(self):
        """Fold the detail and offer the first choice, unless the person is typing."""
        for box in self.query(".routine-card-detail, .routine-card-result, RoutineEditor"):
            box.display = False
        composer = list(self.app.query("#neo-composer"))
        if not composer or not composer[0].text.strip():
            self.query(Button).first().focus()

    def on_click(self, event):
        """Open or fold the detail from the first line."""
        node = event.widget
        while node is not None and node is not self:
            if node.has_class("routine-card-opens"):
                box = self.query_one(".routine-card-detail")
                box.display = not box.display
                return
            node = node.parent

    def on_key(self, event):
        """Left and Right move between the choices."""
        if self._editing:
            return
        if event.key not in ("left", "right"):
            return
        buttons = list(self.query(Button))
        if self.app.focused in buttons:
            event.stop()
            step = 1 if event.key == "right" else -1
            buttons[(buttons.index(self.app.focused) + step) % len(buttons)].focus()

    def on_button_pressed(self, event):
        """Answer with the clicked choice. Edit opens the in-place editor."""
        bid = event.button.id or ""
        if bid.startswith("routine-edit-"):
            return
        event.stop()
        choice = bid.replace("routine-choice-", "")
        if choice == "edit" and self.routine is not None:
            self.enter_edit()
            return
        self.answer(choice)

    def enter_edit(self):
        """Turn this card into the in-place editor."""
        if self.routine is None:
            return
        self._editing = True
        for box in self.query(".routine-card-line, .routine-card-detail, .routine-card-actions"):
            box.display = False
        editor = self.query_one(RoutineEditor)
        editor.display = True
        editor.load(self.routine)
        editor.query_one("#routine-edit-prompt", TextArea).focus()

    def leave_edit(self):
        """Show the facts and the original choices again."""
        self._editing = False
        self.query_one(RoutineEditor).display = False
        for box in self.query(".routine-card-line, .routine-card-actions"):
            box.display = True
        if self._detail is not None:
            self.query_one(".routine-card-detail").display = False

    def on_routine_editor_saved(self, event):
        """Keep the edited draft and offer Approve, Edit, Run Once, and Cancel again."""
        event.stop()
        self.routine = dict(event.routine)
        self._name = self.routine.get("name") or self._name
        self._detail = self.routine.get("prompt")
        self._lines = view.card_lines(self.routine, datetime.now())
        name_box = self.query(".routine-card-name")
        if name_box:
            name_box.first().update(self._name)
        values = list(self.query(".routine-card-value"))
        for widget, (_label, value) in zip(values, self._lines):
            widget.update(value)
        detail = list(self.query(".routine-card-detail"))
        if detail:
            detail[0].update(self._detail or "")
        self.leave_edit()
        self.show_result(t("Draft updated. Approve to save it."))
        self.reopen()

    def on_routine_editor_revise(self, event):
        """Ask the agent what should change, the old Edit path."""
        event.stop()
        self.leave_edit()
        self.answer("edit")

    def on_routine_editor_cancelled(self, event):
        """Leave the editor and offer the original choices."""
        event.stop()
        self.leave_edit()
        self.reopen()

    def answer(self, choice):
        """Close the card and report the choice once."""
        if self.answered:
            return
        self.close()
        self._on_answer(self, choice)

    def escape(self):
        """Leave the editor, or answer with the way out."""
        if self._editing:
            self.leave_edit()
            self.reopen()
            return
        self.answer(self._choices[-1][0])

    def close(self):
        """Turn the choices off."""
        self.answered = True
        for button in self.query(Button):
            button.disabled = True

    def reopen(self):
        """Offer the choices again."""
        self.answered = False
        for button in self.query(Button):
            button.disabled = False
        self.query(Button).first().focus()

    def follow_up(self, choices, on_answer, result=""):
        """Keep this card open with a new set of choices after a successful save.

        ``choices`` is ``[(id, label)]``. ``on_answer(card, choice)`` runs on the
        next click. ``result`` is the saved summary shown above the buttons.
        """
        self._choices = list(choices)
        self._on_answer = on_answer
        self.answered = False
        row = self.query_one(".routine-card-actions", Horizontal)
        row.remove_children()
        buttons = []
        for index, (choice, label) in enumerate(self._choices):
            first = " routine-card-first" if index == 0 else ""
            buttons.append(Button(label, id="routine-choice-%s" % choice, classes="routine-card-btn" + first))
        row.mount(*buttons)
        self.show_result(result)
        if buttons:
            buttons[0].focus()

    def show_result(self, text):
        """Show one line about what happened."""
        box = self.query_one(".routine-card-result", Static)
        box.update(text)
        box.display = bool(text)


class RoutinesMixin:
    """The app's side of routines. Every method is quiet when there is no live engine."""

    def _routines_start(self):
        """Begin once the main screen is up: the mark, what ran while away, and the fallback tick."""
        self._routine_card = None
        self._routine_watch = {}
        self._routines_tail_until = 0.0
        self._routines_timer = None
        if self._engine is None:
            return
        self._routines_timer = self.set_interval(1.0, self._routines_poll, pause=True)
        self._routines_sync_mark()
        if self.is_headless:
            return
        self.run_worker(self._routines_catch_up, thread=True, group="routines-launch")
        self.set_interval(30.0, self._routines_fallback_tick)

    def _routines_catch_up(self):
        """Read what ran since the last launch, off the interface thread."""
        try:
            waker.refresh()
        except OSError as exc:
            self.call_from_thread(self._log, "routines", "Could not refresh the scheduler: %s" % exc)
        if not os.path.isdir(store.routines_home()):
            return
        state = store.load_scheduler()
        words = view.since_text(store.load_runs(), state.get("seen_ts") or 0)
        store.update_scheduler(lambda saved: saved.update({"seen_ts": time.time()}))
        if words:
            self.call_from_thread(self.notify, words, timeout=10)

    def _routines_fallback_tick(self):
        """Run due routines from this window when the scheduler is off."""
        now = datetime.now()
        if waker.is_on() or tick.nothing_to_do(os.path.dirname(store.routines_home()), now):
            return
        self.run_worker(lambda: tick.tick(now), thread=True, exclusive=True, group="routines-tick")

    def _routines_sync_mark(self):
        """Color the top-bar icon while a problem is unseen. Reads one small file."""
        waiting = bool(store.load_scheduler().get("attention"))
        for header in self._each_header():
            for button in header.query("#neo-routines-btn"):
                button.set_class(waiting, "attention")

    # -------------------------------------------------------------- opening the dashboard

    def open_routines(self, page="overview", routine_id="", run_id=""):
        """Open the dashboard over the chat."""
        from hotfix_coder.neo_v7.routines_screen import RoutinesScreen

        if isinstance(self.screen, RoutinesScreen):
            return
        self.push_screen(RoutinesScreen(page, routine_id, run_id), lambda _result: self._routines_sync_mark())

    def _routines_slash(self, text):
        """Open the page a slash word names. Return True when it was one of ours."""
        page = view.SLASH_PAGES.get(text.strip().lower())
        if page is None:
            return False
        self.open_routines(page)
        return True

    def _routines_escape(self):
        """Give Escape to the dashboard or an open card. Return True when one took it."""
        from hotfix_coder.neo_v7.routines_screen import RoutinesScreen

        if isinstance(self.screen, RoutinesScreen):
            self.screen.action_back()
            return True
        card = getattr(self, "_routine_card", None)
        if card is not None and card.is_attached and not card.answered and not self._state.get("running"):
            card.escape()
            return True
        return False

    def routines_ask_agent(self, text):
        """Return to the chat and send ``text`` to the agent, which has the routines skill."""
        self._send_from_composer(text)

    # -------------------------------------------------------------- proposals

    def _routines_running(self, running):
        """Look for proposals during a turn and a few seconds after it."""
        timer = getattr(self, "_routines_timer", None)
        if timer is None:
            return
        self._routines_tail_until = 0.0 if running else time.monotonic() + PROPOSAL_TAIL_S
        timer.resume()

    def _routines_poll(self):
        """Show new proposals, run window actions the agent asked for, and report watched runs."""
        client_id = os.environ.get("HOTFIX_CLIENT_ID") or ""
        for proposal in store.take_proposals(client_id):
            self._routines_show(proposal)
        # The agent opens Menu actions with ``hotfix app``. The same poll that
        # picks up routine cards picks up those requests, during a turn and
        # for a few seconds after.
        for action in take_actions(client_id):
            runner = getattr(self, "run_app_action", None)
            if callable(runner):
                runner(action.get("id") or "", action.get("arg") or "")
        for run_id in list(self._routine_watch):
            run = store.find_run(run_id)
            if run is None or run.get("state") not in store.LIVE_STATES:
                self._routine_watch.pop(run_id)(run or {})
        tail_over = self._routines_tail_until and time.monotonic() > self._routines_tail_until
        if tail_over and not self._routine_watch:
            self._routines_timer.pause()

    def _routines_card(self, card):
        """Mount a card at the end of the chat."""
        previous = self._routine_card
        if previous is not None and previous.is_attached and not previous.answered:
            # A new draft replaces the one it revises.
            previous.close()
        self._routine_card = card
        self._mount_to_stage(card)

    def _routines_notice(self, text):
        """Put one quiet line in the chat."""
        from hotfix_coder.neo_v7.transcript import NoticeLine

        self._mount_to_stage(NoticeLine(text))

    def _routines_show(self, proposal):
        """Mount the card for one proposal."""
        routine = store.normalize_routine(proposal.get("routine"))
        kind = proposal.get("kind")
        now = datetime.now()
        if kind == "run":
            lines = [(t("Does"), view.does_text(routine))]
            if proposal.get("input"):
                lines.append((t("Input"), view.one_line(proposal["input"])))
            choices = [("approve", t("Run")), ("cancel", t("Cancel"))]
            self._routines_card(RoutineCard(
                t("Run routine"), routine["name"], lines, choices,
                lambda card, choice: self._routines_answer_run(routine, proposal, choice), detail=routine["prompt"],
            ))
            return
        if kind == "remove":
            choices = [("approve", t("Delete")), ("cancel", t("Cancel"))]
            self._routines_card(RoutineCard(
                t("Delete routine"), routine["name"], [(t("Does"), view.does_text(routine))], choices,
                lambda card, choice: self._routines_answer_remove(routine, choice),
            ))
            return

        before = store.load_routine(routine["id"]) if kind == "edit" else None
        if before is None and not routine["model"]:
            # Pin the model in use now, so the routine behaves the same every time.
            routine["model"] = {"provider": self._state.get("provider"), "model": self._state.get("model")}
        detail = routine["prompt"]
        if before is not None and before["prompt"] != routine["prompt"]:
            detail = diff_content(view.text_diff(before["prompt"], routine["prompt"]))
        choices = [
            ("approve", t("Approve")), ("edit", t("Edit")), ("once", t("Run Once")), ("cancel", t("Cancel")),
        ]
        self._routines_card(RoutineCard(
            t("Edit routine") if before is not None else t("New routine"), routine["name"],
            view.card_lines(routine, now, before), choices,
            lambda card, choice: self._routines_answer_save(card, card.routine or routine, choice),
            detail=detail, routine=routine,
        ))

    def _routines_answer_save(self, card, routine, choice):
        """Act on Approve, Edit, Run Once, or Cancel."""
        if choice == "approve":
            now = datetime.now()
            try:
                saved = store.save_routine(routine, "agent", now)
            except (OSError, ValueError) as exc:
                card.show_result(str(exc))
                card.reopen()
                return
            moments = [moment for trigger in saved["triggers"] if trigger["enabled"]
                       for moment in schedule.next_times(trigger, now, 1)]
            if moments:
                summary = t("Routine saved. Next run %(time)s.", time=schedule.when_text(min(moments), now))
            else:
                summary = t("Routine saved. Say \"run %(name)s\" at any time.", name=saved["name"])
            self._routines_notice(summary)
            # Keep the card up so the person can run it or open the dashboard
            # without hunting for the Routines icon.
            self._saved_routine = saved
            self._saved_routine_moments = bool(moments)
            card.follow_up(
                [
                    ("run", t("Run now")),
                    ("schedule", t("See schedule")),
                    ("runs", t("See runs")),
                    ("done", t("Done")),
                ],
                lambda saved_card, next_choice: self._routines_answer_saved(saved_card, next_choice),
                result=summary,
            )
        elif choice == "edit":
            # Manual Edit stays on the card. This path is Ask Hotfix to Revise.
            self._routines_notice(t("What should change?"))
            self._focus_composer()
        elif choice == "once":
            result = invoke.invoke(routine["id"], "person", draft=routine)
            if not result["ok"]:
                card.show_result(result["reason"])
                card.reopen()
                return
            card.show_result(t("Running..."))

            def _ended(run):
                if card.is_attached:
                    words = t(view.STATE_WORDS.get(run.get("state"), "")).capitalize()
                    card.show_result("%s: %s" % (words, view.summary_text(run)))
                    card.reopen()

            self._routines_follow(result["run_id"], _ended)
        else:
            self._routines_notice(t("Routine not saved."))
            self._focus_composer()

    def _routines_answer_saved(self, card, choice):
        """Act on Run now, See schedule, See runs, or Done after a save."""
        saved = getattr(self, "_saved_routine", None) or {}
        if choice == "run":
            result = invoke.invoke(saved.get("id") or "", "person")
            if not result["ok"]:
                card.show_result(result["reason"])
                card.reopen()
                return
            card.show_result(t("Running..."))

            def _ended(run):
                if card.is_attached:
                    words = t(view.STATE_WORDS.get(run.get("state"), "")).capitalize()
                    card.show_result("%s: %s" % (words, view.summary_text(run)))
                    card.reopen()

            self._routines_follow(result["run_id"], _ended)
            return
        if choice == "schedule":
            self.open_routines("schedule")
            card.reopen()
            return
        if choice == "runs":
            self.open_routines("runs")
            card.reopen()
            return
        card.close()
        moments = bool(getattr(self, "_saved_routine_moments", False))
        if moments and not waker.is_on() and not store.load_scheduler().get("asked"):
            self._routines_offer_scheduler()
        else:
            self._focus_composer()

    def _routines_follow(self, run_id, on_end):
        """Call ``on_end(run)`` once a run is over."""
        self._routine_watch[run_id] = on_end
        self._routines_timer.resume()

    def _routines_answer_run(self, routine, proposal, choice):
        """Start the run an agent asked for, and say how it ended."""
        if choice != "approve":
            self._routines_notice(t("Not started."))
            return
        result = invoke.invoke(routine["id"], "person", input_text=proposal.get("input") or "")
        if not result["ok"]:
            self._routines_notice(result["reason"])
            return
        self._routines_notice(t("%(name)s is running.", name=routine["name"]))
        self._routines_follow(result["run_id"], lambda run: self._routines_notice("%s, %s: %s" % (
            routine["name"], t(view.STATE_WORDS.get(run.get("state"), "")), view.summary_text(run),
        )))

    def _routines_answer_remove(self, routine, choice):
        """Delete the routine, or leave it."""
        if choice == "approve" and store.remove_routine(routine["id"]):
            self._routines_notice(t("%(name)s is deleted. Its runs are still in the log.", name=routine["name"]))
        else:
            self._routines_notice(t("Nothing was deleted."))
        self._focus_composer()

    # -------------------------------------------------------------- the scheduler

    def _routines_offer_scheduler(self):
        """Ask once whether routines may run while Hotfix is closed."""
        self._routines_card(RoutineCard(
            t("Run while Hotfix is closed?"), "", [], [("on", t("Turn On")), ("later", t("Not Now"))],
            self._routines_answer_scheduler,
            note=t("Hotfix can add a small background entry to this computer that checks for due routines "
                   "each minute. Without it, routines run only while Hotfix is open."),
        ))

    def _routines_answer_scheduler(self, _card, choice):
        """Install the entry, or remember that the person was asked."""
        self._focus_composer()
        if choice != "on":
            store.update_scheduler(lambda state: state.update({"asked": True}))
            self._routines_notice(t("Routines run only while Hotfix is open. Turn this on any time with /schedule."))
            return
        self.routines_turn_on(self._routines_notice)

    def routines_turn_on(self, say):
        """Install the scheduler off the interface thread and report with ``say(text)``."""
        def _install():
            try:
                waker.turn_on()
                words = t("The scheduler is on. Routines now run while Hotfix is closed.")
            except OSError as exc:
                words = t("The scheduler could not be turned on: %(detail)s", detail=exc)
            self.call_from_thread(say, words)

        self.run_worker(_install, thread=True, exclusive=True, group="routines-scheduler")
