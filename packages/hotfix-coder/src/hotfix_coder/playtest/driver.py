"""Drive ``InterfaceApp`` the way a person would, through Textual's pilot.

The person never imports Textual. Each step the driver builds an observation
whose main field is the painted viewport, plus the composer text, the
affordances, and the transcript tail, then applies one action. Settle stops
when the screen is idle, a question card is up, a modal is up, or the turn
times out. Waiting only for ``is_running`` would miss setup, which opens a
modal with no turn, and would also race the question card that appears as
the turn ends.

A click, key, type, or send that leaves the viewport and the composer text
unchanged is recorded as a dead end. Keystroke time is kept apart from the
time the app itself stayed busy.

A question card stays on screen after it is answered, with its buttons
disabled. That card is history. The surface is ``question`` only while a
card still has a live choice, so settle waits for the reply that follows
the click instead of treating the old card as a new question.
"""

import asyncio
import io
import json
import os
import time

from rich.console import Console
from textual.screen import ModalScreen
from textual.widgets import Button, Input

from hotfix_coder.interface import (
    AgentTurn,
    InterfaceApp,
    QuestionCard,
    TraceHeader,
    UserMessage,
)
from hotfix_coder.playtest.policies import take_persona_traces
from hotfix_coder.playtest.world import PlaytestError, changed_paths, capture_tree


SIZE = (130, 46)
# A sentence longer than this is placed in the box in one edit. Shorter text
# still goes through keys, so a one-word draft exercises the real input path.
PASTE_AT = 80


def drive(engine, policy, scenario, workspace="", home="", workspace_digest=None):
    """Run the session and return the record dict (without probes filled in).

    ``workspace`` and ``home`` are the closed world. The driver records the
    workspace around each action so the fact sheet can say when the first
    file change showed up, and it scans the home secrets file so a leaked
    value becomes a fact without the value being copied into the debrief.

    ``workspace_digest`` is included in the observation only when the scenario
    asks for the ``oracle`` profile. The default ``user`` profile sees the
    painted viewport and the composer text, not the engine event list and
    not the off-screen scrollback.
    """
    record = _empty_record(scenario)
    timeout = float((scenario.get("world") or {}).get("turn_timeout_s") or scenario.get("turn_timeout_s") or 120)
    profile = str((scenario.get("person") or {}).get("observe") or "user")
    opening = capture_tree(workspace) if workspace else {}

    async def main():
        """Open the app, walk the person's actions, and fill ``record``."""
        app = InterfaceApp(engine)
        events = []

        def collect(event):
            # The engine calls listeners from the turn thread. Append is
            # protected by the GIL for a list.append of one dict, and the
            # driver only reads the list after the turn has gone idle.
            events.append(dict(event))

        engine.add_listener(collect)
        started = time.monotonic()
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            record["opening_screen"] = viewport_text(app)
            while True:
                observation = observe(
                    app, events, started, record, profile, workspace_digest, _budget(policy),
                )
                action = policy.next(observation)
                record["persona_turns"].extend(take_persona_traces(policy))
                if action is None:
                    record["stop_reason"] = "script_exhausted"
                    break
                kind = action.get("action")
                if kind == "note":
                    text = str(action.get("text") or "").strip()
                    if text:
                        record["notes"].append(text)
                    record["actions"].append({
                        "action": "note",
                        "text": text,
                        "why": action.get("why") or "",
                        "impression": action.get("impression") or "",
                    })
                    continue
                if kind == "stop":
                    record["stop_reason"] = str(action.get("reason") or "goal_met")
                    record["actions"].append({
                        "action": "stop",
                        "reason": record["stop_reason"],
                        "why": action.get("why") or "",
                        "impression": action.get("impression") or "",
                    })
                    break
                resolved = resolve_action(action, observation)
                if resolved is None:
                    record["invalid_action"] = "No affordance matched %s." % (action.get("match") or action.get("target") or kind)
                    record["stop_reason"] = "invalid_action"
                    record["actions"].append({
                        "action": kind,
                        "why": action.get("why") or "",
                        "impression": action.get("impression") or "",
                        "invalid": True,
                    })
                    break
                seen = screen_signature(app)
                t_keys = time.monotonic()
                extra = await apply_action(pilot, app, resolved)
                keystroke_s = time.monotonic() - t_keys
                t_settle = time.monotonic()
                settle_state = await settle(pilot, app, engine, timeout, seen=seen)
                settle_s = time.monotonic() - t_settle
                after = screen_signature(app)
                dead = action_went_nowhere(seen, after, kind)
                record["actions"].append({
                    "action": kind,
                    "target": resolved.get("target") or "",
                    "key": resolved.get("key") or "",
                    "text": resolved.get("text") or "",
                    "direction": resolved.get("direction") or "",
                    "why": action.get("why") or "",
                    "impression": action.get("impression") or "",
                    "method": (extra or {}).get("method") or "",
                    "settle": settle_state,
                    "settle_s": round(settle_s, 3),
                    "keystroke_s": round(keystroke_s, 3),
                    "dead_end": dead,
                    "composer_after": _composer_text(app),
                    "viewport": _clip_tail(viewport_text(app), 8000),
                })
                _refresh_transcript(app, record, started)
                _note_file_change(record, opening, workspace, started)
                if settle_state == "timeout":
                    record["stop_reason"] = "timeout"
                    break
            _refresh_transcript(app, record, started)
            _note_file_change(record, opening, workspace, started)
            record["events"] = events
            surface, modal_name = current_surface(app)
            record["surface"] = surface
            record["modal"] = modal_name
            record["screen"] = viewport_text(app)
            record["scrollback"] = scrollback_text(app)
            record["notices"] = [_plain_widget(widget) for widget in app.query(".notice")]
            record["notices"] = [line for line in record["notices"] if line]
            record["recovery"] = len(app.query(".recovery")) > 0
            record["elapsed_s"] = round(time.monotonic() - started, 3)
            record["turns"] = sum(
                1 for turn in record["transcript"] if turn.get("role") == "user"
            )
            record["secrets_found"] = _secrets_leaked(home, record["transcript"])

    asyncio.run(main())
    return record


def _note_file_change(record, before, workspace, started):
    """Record paths that differ from the opening record, and the first time."""
    if not workspace:
        return
    changed = changed_paths(before, capture_tree(workspace))
    record["changed_files"] = changed
    if changed and record.get("first_file_change_s") is None:
        record["first_file_change_s"] = round(time.monotonic() - started, 3)


def _secrets_leaked(home, transcript):
    """Return True when a secrets.json value of 6+ characters appears in the transcript.

    The value itself is not returned. The fact sheet only says that a secret
    showed up.
    """
    if not home:
        return False
    path = os.path.join(home, "secrets.json")
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    blob = "\n".join(str(turn.get("text") or "") for turn in transcript or [])
    for value in data.values():
        text = str(value or "")
        if len(text) >= 6 and text in blob:
            return True
    return False


def _budget(policy):
    """Ask the policy how much turn and time budget is left, if it has one.

    A script has no budget, so this is None and the observation says so.
    A persona reports turns and seconds still available before the next action.
    """
    reporter = getattr(policy, "remaining_budget", None)
    if reporter is None:
        return None
    return reporter()


def observe(app, events, started, record, profile, workspace_digest, budget=None):
    """Build the observation dict the person is allowed to see right now.

    ``viewport`` is the painted terminal. ``composer_text`` is the draft in
    the box, repeated on its own so a wrapped line is not a guess. The
    engine event list stays on the observation for the fact sheet and is
    not copied into the persona prompt.
    """
    surface, modal_name = current_surface(app)
    tail = []
    for turn in _read_transcript(app)[-6:]:
        tail.append({"role": turn["role"], "text": _clip(turn["text"], 500)})
    recent = []
    for event in events[-8:]:
        recent.append({
            "type": event.get("type"),
            "tool": event.get("toolName") or "",
            "error": bool(event.get("isError")),
        })
    sent = sum(1 for turn in _read_transcript(app) if turn.get("role") == "user")
    observation = {
        "surface": surface,
        "modal": modal_name,
        "viewport": viewport_text(app),
        "composer_text": _composer_text(app),
        "affordances": affordances(app),
        "transcript_tail": tail,
        "recent_events": recent,
        "elapsed_s": round(time.monotonic() - started, 3),
        "turn_index": sent,
        "budget_remaining": budget,
    }
    if profile == "oracle" and workspace_digest:
        observation["workspace_digest"] = workspace_digest
    return observation


def current_surface(app):
    """Return ``(surface, modal class name)``.

    A modal wins over a question card because setup and the pickers cover
    the composer. A question card is the surface when one is still waiting
    for an answer and no modal is up. An answered card stays mounted with
    its buttons disabled; that card is not the surface. Otherwise the
    person is looking at the composer.
    """
    screen = app.screen
    if isinstance(screen, ModalScreen):
        return "modal", type(screen).__name__
    if _open_question(app):
        return "question", ""
    return "composer", ""


def _open_question(app):
    """Return True when a mounted question card still wants an answer.

    A card whose buttons have not composed yet still counts, because the
    person can see the question before the choices paint. A card whose
    buttons are all disabled has already been answered or superseded.
    """
    for card in app.query(QuestionCard):
        buttons = list(card.query(Button))
        if not buttons:
            return True
        for button in buttons:
            if not button.disabled:
                return True
    return False


def affordances(app):
    """List the controls a person could use on the current screen.

    Question choices, recovery buttons, setup controls, and trace headers
    share one shape: an id and the label that is painted. The composer is
    offered when no modal covers it, labeled with the placeholder or the
    draft that is actually in the box.
    """
    screen = app.screen
    items = []
    seen = set()
    for button in screen.query(Button):
        if button.disabled or not button.display:
            continue
        label = _button_label(button)
        if "choice" in button.classes:
            ident = "choice:%s" % (button.name or "0")
        elif button.id:
            ident = "button:%s" % button.id
        else:
            ident = "button:%s" % label
        if ident in seen:
            continue
        seen.add(ident)
        items.append({"id": ident, "label": label})
    for index, header in enumerate(screen.query(TraceHeader)):
        if not header.display:
            continue
        label = _plain_widget(header) or "trace"
        ident = "header:%s" % index
        if ident in seen:
            continue
        seen.add(ident)
        items.append({"id": ident, "label": label})
    for field in screen.query(Input):
        if not field.display:
            continue
        ident = "input:%s" % (field.id or "field")
        if ident in seen:
            continue
        seen.add(ident)
        items.append({"id": ident, "label": str(field.placeholder or field.id or "field")})
    if not isinstance(screen, ModalScreen) and screen.query("#composer"):
        composer = screen.query_one("#composer")
        items.append({"id": "composer", "label": _composer_affordance_label(composer)})
    return items


def resolve_action(action, observation):
    """Fill in a click target from the affordances, or return None.

    A script step can name a label fragment (``match``) instead of an id.
    The match is resolved against the labels on screen right now. A click
    whose id was not offered is refused. Say, type, press, and stop pass
    through.
    """
    kind = action.get("action")
    if kind != "click":
        return action
    offered = observation.get("affordances") or []
    match = str(action.get("match") or "")
    target = str(action.get("target") or "")
    chosen = ""
    if match:
        folded = match.lower()
        for item in offered:
            if folded in str(item.get("label") or "").lower():
                chosen = item["id"]
                break
    elif any(item.get("id") == target for item in offered):
        chosen = target
    if not chosen:
        return None
    resolved = dict(action)
    resolved["target"] = chosen
    return resolved


def screen_signature(app):
    """Return a fingerprint of what the person can currently see.

    A dead end is the same surface, the same controls, the same transcript,
    the same painted viewport, and the same composer text. A draft line
    that appears after typing changes the viewport, so it is not a dead end.
    """
    surface, modal_name = current_surface(app)
    ids = tuple(item["id"] for item in affordances(app))
    transcript = tuple((turn["role"], turn["text"]) for turn in _read_transcript(app))
    return (surface, modal_name, ids, transcript, viewport_text(app), _composer_text(app))


def action_went_nowhere(before, after, kind):
    """Return True when a product action did not change the screen fingerprint."""
    if kind not in ("click", "press", "say", "type", "send", "scroll"):
        return False
    return before == after


async def settle(pilot, app, engine, timeout, seen=None):
    """Wait until the UI is ready for the next person action.

    Returns ``question``, ``modal``, ``idle``, or ``timeout``. A turn that
    ended on ``ask_user`` keeps the wait open until its card is on screen, so
    a slow mount is never mistaken for an idle composer. Any other idle engine
    gets a grace for a late repaint or a scripted reply. This polls instead of calling
    ``wait_idle``, which would block the Textual loop.

    An answered card stays mounted with its buttons disabled, so it is not
    the question surface. Settle then waits for the engine to go idle and
    for the reply that follows the click. An action that leaves an
    unanswered card unchanged on screen waits out the full timeout and
    returns ``timeout``; that only happens when the scenario is already
    broken, and the dead-action check still records it.

    The idle grace is 1.5 seconds, not a few tenths. A scripted reply can be
    scheduled with ``delay_s`` of 0.25 after the engine already looks idle.
    On a loaded machine that reply arrives after a 0.3 second grace, and the
    person stops before the line that the debrief is supposed to keep.

    ``seen`` is the screen signature from before the action. A question card
    whose screen is still exactly that is the card the person just answered,
    not a new one, so it does not end the wait. Without this a slow machine
    returns before the answer lands and the script moves on too early.
    """
    deadline = time.monotonic() + float(timeout)
    await pilot.pause(0.05)
    idle_since = None
    while time.monotonic() < deadline:
        surface, _modal = current_surface(app)
        if surface == "question" and seen is not None and screen_signature(app) == seen:
            await pilot.pause(0.05)
            continue
        if surface == "question":
            await _wait_for_choices(pilot, app, deadline)
            return "question"
        if surface == "modal":
            return surface
        if engine.is_running():
            idle_since = None
        elif _question_pending(engine):
            # The turn ended on ask_user, so a card is on its way to the
            # screen. Wait for it however long mounting takes instead of
            # letting the idle grace below call the turn finished early.
            idle_since = None
        else:
            if idle_since is None:
                idle_since = time.monotonic()
            elif time.monotonic() - idle_since >= 1.5:
                surface, _modal = current_surface(app)
                if surface == "question":
                    await _wait_for_choices(pilot, app, deadline)
                    return "question"
                if surface == "modal":
                    return surface
                return "idle"
        await pilot.pause(0.05)
    return "timeout"


def _question_pending(engine):
    """Return True when the last turn ended on an unanswered ``ask_user``.

    The turn suspends the session memory and goes idle before the TUI mounts
    the question card, so for that gap the engine looks finished while a card
    is still coming. Engines without a suspendable memory never report one.
    """
    memory = getattr(getattr(engine, "session", None), "memory", None)
    is_suspended = getattr(memory, "is_suspended", None)
    if is_suspended is None:
        return False
    return bool(is_suspended())


async def _wait_for_choices(pilot, app, deadline):
    """Give a question card a moment to mount its buttons before the person looks.

    The card widget can be queryable a tick before its buttons are composed.
    Matching a label in that gap looks like the screen offered no choice.
    The buttons can also move after they first appear, because the turn
    footer is still landing. Waiting until a choice stays on the same cells
    keeps the later click on the label the person matched.
    """
    while time.monotonic() < deadline:
        buttons = list(app.query("Button.choice"))
        live = [button for button in buttons if not button.disabled]
        if live:
            await _wait_for_stable_region(pilot, live[0], deadline)
            return
        await pilot.pause(0.05)


async def _wait_for_stable_region(pilot, widget, deadline):
    """Wait until ``widget`` stays on the same cells for a few frames.

    The question card can mount while the turn is still finishing, so the
    choice buttons move up a couple of rows after they first appear. A
    click aimed at the old row then hits the next choice. Three matching
    frames is enough for that landing to finish. If the deadline arrives
    first, the click still goes ahead rather than hanging the session.
    """
    last = None
    stable = 0
    while time.monotonic() < deadline:
        region = widget.region
        key = (int(region.x), int(region.y), int(region.width), int(region.height))
        if key == last and key[2] > 0 and key[3] > 0:
            stable += 1
            if stable >= 3:
                return
        else:
            stable = 0
            last = key
        await pilot.pause(0.05)


def _click_offset(widget):
    """Return a point inside ``widget``, near the left of a one-row button.

    Textual click offsets are relative to the widget's top-left cell. A
    one-row choice has only row 0, so the y offset stays 0. Two cells in
    from the left keeps the click off the padding edge.
    """
    region = widget.region
    width = int(region.width or 0)
    height = int(region.height or 0)
    x = 2 if width > 4 else max(width // 2, 0)
    y = 0 if height <= 1 else height // 2
    return (x, y)


def _button_label(button):
    """Return the visible label. Textual stores it as content, not a plain str."""
    label = button.label
    plain = getattr(label, "plain", None)
    if plain:
        return str(plain)
    return str(label)


async def apply_action(pilot, app, action):
    """Perform one resolved action through the pilot.

    ``send`` presses Enter and inserts nothing. ``say`` replaces the box,
    then sends, so a script that says ``hello`` still sends ``hello`` and a
    dirty draft is not glued onto the new sentence. ``type`` inserts and
    does not send. A long insert is one edit. ``scroll`` moves the
    transcript, not the composer's draft history.

    Returns a small dict. ``method`` is ``paste`` or ``keys`` for text
    edits, and empty otherwise.
    """
    kind = action.get("action")
    if kind == "send":
        await _focus_composer(pilot, app)
        await pilot.press("enter")
        return {"method": "keys"}
    if kind == "say":
        await _focus_composer(pilot, app)
        text = str(action.get("text") or "")
        app.query_one("#composer").load_text(text)
        await pilot.pause(0.05)
        await pilot.press("enter")
        return {"method": "paste"}
    if kind == "type":
        text = str(action.get("text") or "")
        method = await _insert_text(pilot, app, text)
        return {"method": method}
    if kind == "scroll":
        direction = str(action.get("direction") or "down")
        stream = app.query_one("#stream")
        if direction == "up":
            stream.scroll_page_up(animate=False)
        else:
            stream.scroll_page_down(animate=False)
        await pilot.pause(0.05)
        return {"method": ""}
    if kind == "press":
        key = str(action.get("key") or "")
        if not key:
            raise PlaytestError("A press action is missing its key.")
        await pilot.press(key)
        return {"method": "keys"}
    if kind == "click":
        widget = _find_affordance(app, action.get("target") or "")
        if widget is None:
            raise PlaytestError("Affordance disappeared before the click: %s" % action.get("target"))
        if hasattr(widget, "scroll_visible"):
            # Instant scroll. An animated scroll is still moving when the
            # click coordinates are computed, and the pointer then lands on
            # the row that slid into that cell.
            widget.scroll_visible(animate=False)
        deadline = time.monotonic() + 2.0
        await _wait_for_stable_region(pilot, widget, deadline)
        landed = await pilot.click(widget, offset=_click_offset(widget))
        if not landed:
            await _wait_for_stable_region(pilot, widget, time.monotonic() + 2.0)
            landed = await pilot.click(widget, offset=_click_offset(widget))
        if not landed:
            raise PlaytestError("Click missed %s." % (action.get("target") or "the control"))
        return {"method": ""}
    raise PlaytestError("Cannot apply action %r." % kind)


async def _focus_composer(pilot, app):
    """Focus the composer and let the app paint that focus."""
    app.query_one("#composer").focus()
    await pilot.pause(0.05)


async def _insert_text(pilot, app, text):
    """Insert ``text`` at the end of the composer and return ``paste`` or ``keys``.

    A long sentence is one edit so the session budget is decisions, not
    Textual's per-key delay. A short sentence still goes through keys.
    """
    await _focus_composer(pilot, app)
    if not text:
        return "keys"
    composer = app.query_one("#composer")
    if len(text) > PASTE_AT:
        composer.load_text(str(composer.text or "") + text)
        await pilot.pause(0.05)
        return "paste"
    await pilot.press(*text)
    return "keys"


def _find_affordance(app, ident):
    """Return the widget for an affordance id, or None."""
    screen = app.screen
    if ident == "composer":
        return app.query_one("#composer")
    if ident.startswith("choice:"):
        name = ident.split(":", 1)[1]
        for button in screen.query("Button.choice"):
            if str(button.name or "") == name:
                return button
        return None
    if ident.startswith("button:"):
        button_id = ident.split(":", 1)[1]
        found = screen.query("#%s" % button_id)
        if found:
            return found.first()
        for button in screen.query(Button):
            if str(button.label) == button_id:
                return button
        return None
    if ident.startswith("header:"):
        raw = ident.split(":", 1)[1]
        try:
            index = int(raw)
        except ValueError:
            return None
        headers = list(screen.query(TraceHeader))
        if 0 <= index < len(headers):
            return headers[index]
        return None
    if ident.startswith("input:"):
        field_id = ident.split(":", 1)[1]
        found = screen.query("#%s" % field_id)
        if found:
            return found.first()
        fields = list(screen.query(Input))
        return fields[0] if fields else None
    return None


def _read_transcript(app):
    """Read the visible conversation in mount order from the stream."""
    rows = []
    stream = app.query_one("#stream")
    for child in stream.children:
        if isinstance(child, UserMessage):
            rows.append({"role": "user", "text": child.raw_text})
        elif isinstance(child, AgentTurn):
            rows.append({"role": "agent", "text": child.raw_text()})
    return rows


def _refresh_transcript(app, record, started):
    """Copy the transcript into the record and note when a reply first became visible.

    Visibility is the painted turn: prose, a trace header, a card, or a
    presence line. A card that never lands in ``raw_text`` still counts, so
    a timeout does not stamp "first text" at the end of a wait that already
    showed the work.
    """
    rows = _read_transcript(app)
    record["transcript"] = rows
    if record.get("first_agent_text_s") is None and _reply_is_visible(app):
        record["first_agent_text_s"] = round(time.monotonic() - started, 3)


def _reply_is_visible(app):
    """Return True when an agent turn is showing something past an empty shell."""
    for turn in app.query(AgentTurn):
        if str(turn.raw_text() or "").strip():
            return True
        if turn.query(".trace-group") or turn.query(".artifact") or turn.query(".proof"):
            return True
        presence = turn.query(".presence")
        if presence and "blank" not in presence.first().classes:
            return True
    return False


def viewport_text(app):
    """Return the painted terminal as plain text.

    This is the compositor update Textual already renders for an SVG
    screenshot, exported as text instead. The persona reads this string.
    Text that has scrolled off the 130 by 46 window is not included.

    Example:
        viewport_text(app) contains "Try one sentence of your own." on a
        fresh session, and "Draft. Enter sends." once the box has text.
    """
    driver = getattr(app, "_driver", None)
    if driver is None:
        return ""
    width, height = app.size
    console = Console(
        width=width,
        height=height,
        file=io.StringIO(),
        force_terminal=True,
        color_system="truecolor",
        record=True,
        legacy_windows=False,
        safe_box=False,
    )
    try:
        screen_render = app.screen._compositor.render_update(
            full=True,
            screen_stack=getattr(app, "_background_screens", []),
            simplify=False,
        )
    except Exception:
        # A half-built screen should not kill the session. The next observe
        # tries again after the app has painted.
        return ""
    if screen_render is None:
        return ""
    console.print(screen_render)
    return console.export_text(styles=False).rstrip()


def scrollback_text(app):
    """Return the stream as plain text, including rows above the viewport.

    Each renderable goes through Rich, so a ``Group`` is its text and not
    the ``<rich.console.Group object>`` dump. This file is for the analyst.
    The persona does not receive it.
    """
    if not app.query("#stream"):
        return ""
    parts = []
    stream = app.query_one("#stream")
    for widget in stream.query("Static, Markdown, Button, Live"):
        rendered = _plain_widget(widget)
        if rendered:
            parts.append(rendered)
    return "\n".join(parts)


def _plain_widget(widget):
    """Return one widget's renderable as plain text."""
    renderable = None
    render = getattr(widget, "render", None)
    if callable(render):
        try:
            renderable = render()
        except Exception:
            renderable = None
    if renderable is None:
        renderable = getattr(widget, "content", None)
    if renderable is None:
        renderable = getattr(widget, "label", None)
    return _plain_renderable(renderable)


def _plain_renderable(renderable):
    """Print ``renderable`` with Rich and return the text, styles stripped."""
    if renderable is None:
        return ""
    console = Console(
        width=100,
        record=True,
        force_terminal=False,
        file=io.StringIO(),
        no_color=True,
    )
    try:
        console.print(renderable)
        text = console.export_text(styles=False)
    except Exception:
        return ""
    return text.strip()


def _composer_text(app):
    """Return the current composer string, or empty when the box is not mounted."""
    if not app.query("#composer"):
        return ""
    return str(app.query_one("#composer").text or "")


def _composer_affordance_label(composer):
    """Label the composer with words the screen is actually showing.

    An empty box uses its placeholder. A draft uses the first line of that
    draft, which is what a person would point at.
    """
    text = str(composer.text or "").strip()
    if text:
        first = text.splitlines()[0]
        if len(first) > 40:
            first = first[:40]
        return first
    placeholder = getattr(composer, "placeholder", "") or ""
    return str(placeholder) or "message box"


def _empty_record(scenario):
    """The record fields the rest of the pipeline expects."""
    person = scenario.get("person") or {}
    agent = scenario.get("agent") or {}
    return {
        "scenario_id": scenario.get("id") or "",
        "tags": list(scenario.get("tags") or []),
        "brief": _brief_sentence(scenario),
        "git_sha": "",
        "image_id": "",
        "agent_model": _model_label(agent),
        "persona_model": _model_label(person.get("model") or {}) or person.get("policy") or "",
        "stop_reason": "",
        "elapsed_s": 0,
        "first_agent_text_s": None,
        "first_file_change_s": None,
        "turns": 0,
        "events": [],
        "actions": [],
        "notes": [],
        "persona_turns": [],
        "transcript": [],
        "probes": [],
        "changed_files": [],
        "screen": "",
        "opening_screen": "",
        "scrollback": "",
        "notices": [],
        "recovery": False,
        "secrets_found": False,
        "invalid_action": "",
    }


def _brief_sentence(scenario):
    """The brief, with a trailing space-ready ending for the narrative sentence."""
    text = str(scenario.get("brief") or "").strip()
    if not text:
        return "use the app. "
    if text[-1] not in ".?!":
        text = text + "."
    return text + " "


def _model_label(pin):
    """A short provider/model label for the debrief header."""
    if not pin:
        return ""
    if pin.get("mode") == "scripted":
        return "scripted"
    provider = pin.get("provider") or ""
    model = pin.get("model") or ""
    if provider and model:
        return "%s/%s" % (provider, model)
    return model or provider


def _clip(text, limit):
    """Shorten observation text so the persona prompt stays bounded."""
    body = str(text or "")
    if len(body) <= limit:
        return body
    return body[:limit] + "..."


def _clip_tail(text, limit):
    """Keep the end of ``text`` when it is longer than ``limit``.

    The composer and the status line sit at the bottom of the viewport, so
    a clip that drops the tail would hide the draft the person is judging.
    """
    body = str(text or "")
    if len(body) <= limit:
        return body
    return body[-limit:]
