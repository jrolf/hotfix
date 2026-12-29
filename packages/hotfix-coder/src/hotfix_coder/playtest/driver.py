"""Drive the Neo V7 terminal the way a person would, through Textual's pilot.

The person never imports Textual. Each step the driver builds an observation
whose main field is the painted viewport, plus the composer text and the
transcript tail, then applies one action. Widget names live in ``screen.py``.

Settle stops when the screen is idle, a question is up, a dialog is up, or
the turn times out. For a live person, settle also returns a ``tick`` while
the turn is still running, so they can steer, stop, or wait. A script keeps
waiting for the turn to finish, unless the step says ``during``.

A click, key, type, or send that leaves the viewport and the composer text
unchanged is recorded as a dead end. Keystroke time is kept apart from the
time the app itself stayed busy.
"""

import asyncio
import os
import re
import time

from hotfix_coder.playtest import screen
from hotfix_coder.playtest.facts import append_jsonl_row
from hotfix_coder.playtest.policies import take_persona_traces
from hotfix_coder.playtest.world import PlaytestError, changed_paths, capture_tree


# A sentence longer than this is placed in the box in one edit. Shorter text
# still goes through keys, so a one-word draft exercises the real input path.
PASTE_AT = 80
# How long a live person waits before the driver hands the running turn back.
TICK_S = 2.0
# A wait ends early when the painted screen changes in a way a person would
# notice. The cap stops one wait from sitting through a whole turn.
WAIT_CAP_S = 15.0
# How long to wait for a new dialog to finish painting.
STABLE_CAP_S = 5.0


def seal_app(app, home=""):
    """Keep a playtest inside its own world.

    The session driver and the crawl both use this, so an action the
    interface gains later is blocked in one place. No terminal window, file
    manager, or browser opens on this computer, and saved chats land in the
    world's private ``home`` instead of Downloads.
    """
    # Production contains an interface error and keeps the session. A
    # headless run does the same only when this flag is set.
    app.contain_ui_errors = True
    app._open_terminal = lambda argv, cwd: (False, "playtests open no terminal")
    app.reveal_file = lambda path: False
    app.open_url = lambda url, new_tab=True: None
    if home:
        app._export_folder = lambda: home


def drive(engine, policy, scenario, workspace="", home="", workspace_digest=None, record_dir=""):
    """Run the session and return the record dict (without probes filled in).

    ``workspace`` and ``home`` are the closed world. The driver records the
    workspace around each action so the fact sheet can say when the first
    file change showed up, and it scans the home secrets file so a leaked
    value becomes a fact without the value being copied into the debrief.
    """
    record = _empty_record(scenario)
    timeout = float((scenario.get("world") or {}).get("turn_timeout_s") or scenario.get("turn_timeout_s") or 120)
    profile = str((scenario.get("person") or {}).get("observe") or "user")
    size = screen.size_of(scenario)
    record["size"] = [size[0], size[1]]
    opening = capture_tree(workspace) if workspace else {}
    live_person = str((scenario.get("person") or {}).get("policy") or "script") in ("persona", "hybrid")
    first_run = bool((scenario.get("world") or {}).get("first_run"))
    restore_discovery = _disable_local_discovery(scenario)
    during_turn = bool((scenario.get("person") or {}).get("during_turn"))
    step_dir = os.path.join(record_dir, "steps") if record_dir else ""
    if step_dir:
        os.makedirs(step_dir, exist_ok=True)

    async def main():
        """Open Neo V7, walk the person's actions, and fill ``record``."""
        nonlocal engine
        from hotfix_coder.neo_v7.app import NeoV7App
        from hotfix_harness.config import save_user_settings

        # Production passes save_user_settings, which is what opens first-run
        # when no language is saved. A scenario may name a language; otherwise
        # the saved language, or the first-run choice, decides.
        launch = {"motion": _motion_of(scenario, live_person)}
        named = str((scenario.get("world") or {}).get("language") or "").strip()
        if named:
            launch["language"] = named
        app = NeoV7App(
            engine=engine,
            settings=launch,
            skip_onboarding=not first_run,
            save_settings=save_user_settings,
            open_engine=_opener(scenario, workspace),
        )
        seal_app(app, home)
        events = []
        started = time.monotonic()

        def collect(event):
            # The engine calls listeners from the turn thread. The driver
            # reads the list after each settle, and append is safe for one dict.
            row = dict(event)
            row["elapsed_s"] = round(time.monotonic() - started, 3)
            events.append(row)
            _append_live_row(record_dir, "events.jsonl", row)

        engine.add_listener(collect)
        # A headless run shows no hover cards or toasts unless the scenario asks.
        world = scenario.get("world") or {}
        popups = {
            "tooltips": bool(world.get("tooltips")),
            "notifications": bool(world.get("notifications")),
        }
        async with app.run_test(size=size, **popups) as pilot:
            await pilot.pause()
            record["opening_screen"] = screen.viewport_text(app)
            _save_step(app, step_dir, 0)
            while True:
                live = _live_engine(app, engine)
                if live is not engine:
                    # A harness switch replaced the engine. Listen to the new
                    # one so later turns still land in the event list.
                    adder = getattr(live, "add_listener", None)
                    if callable(adder):
                        adder(collect)
                    engine = live
                observation = observe(
                    app, engine, events, started, record, profile, workspace_digest, _budget(policy),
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
                    _remember_action(record, record_dir, {
                        "action": "note",
                        "text": text,
                        "why": action.get("why") or "",
                        "impression": action.get("impression") or "",
                    })
                    continue
                if kind == "stop":
                    record["stop_reason"] = str(action.get("reason") or "goal_met")
                    if record["stop_reason"] in ("time_cap", "turn_cap"):
                        record["stop_detail"] = _stop_detail(record.get("actions") or [])
                    _remember_action(record, record_dir, {
                        "action": "stop",
                        "reason": record["stop_reason"],
                        "why": action.get("why") or "",
                        "impression": action.get("impression") or "",
                    })
                    break
                if kind == "wait":
                    t_wait = time.monotonic()
                    await _wait_until_changed(pilot, app, engine)
                    engine = _live_engine(app, engine)
                    _remember_action(record, record_dir, {
                        "action": "wait",
                        "why": action.get("why") or "",
                        "impression": action.get("impression") or "",
                        "settle": "tick" if engine.is_running() else "idle",
                        "settle_s": round(time.monotonic() - t_wait, 3),
                        "keystroke_s": 0,
                        "dead_end": False,
                        "composer_after": screen.composer_text(app),
                        "viewport": screen.viewport_text(app),
                        "engine": screen.engine_state(engine),
                        "reply_streaming": _reply_streaming(app, engine),
                    })
                    _refresh_transcript(engine, app, record, started)
                    _save_step(app, step_dir, len(record["actions"]))
                    continue
                if kind == "paste_key":
                    seen = screen_signature(app)
                    refused = await _paste_key(pilot, app, scenario)
                    after = screen_signature(app)
                    _remember_action(record, record_dir, {
                        "action": "paste_key",
                        "text": "[key]",
                        "why": action.get("why") or "",
                        "impression": action.get("impression") or "",
                        "refused": bool(refused),
                        "settle": "idle",
                        "settle_s": 0,
                        "keystroke_s": 0,
                        "dead_end": (not refused) and action_went_nowhere(seen, after, "paste_key"),
                        "composer_after": screen.composer_text(app),
                        "viewport": screen.viewport_text(app),
                        "engine": screen.engine_state(engine),
                        "reply_streaming": _reply_streaming(app, engine),
                    })
                    _refresh_transcript(engine, app, record, started)
                    _save_step(app, step_dir, len(record["actions"]))
                    continue
                resolved = resolve_action(action, observation, app)
                if resolved is None:
                    record["invalid_action"] = "Nothing on screen matched %s." % (
                        action.get("match") or action.get("target") or action.get("cell") or kind
                    )
                    record["stop_reason"] = "invalid_action"
                    _remember_action(record, record_dir, {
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
                # A theme cycle paints its name for about as long as settle
                # waits. Snapshot once the paint has landed, before that
                # flash can expire, so a real change is not recorded as a
                # dead end just because settle outlived it.
                await pilot.pause(0.15)
                painted = screen_signature(app)
                allow_tick = live_person or during_turn or bool(action.get("during"))
                t_settle = time.monotonic()
                settle_state = await settle(
                    pilot, app, engine, timeout, seen=seen, allow_tick=allow_tick,
                )
                engine = _live_engine(app, engine)
                settle_s = time.monotonic() - t_settle
                after = screen_signature(app)
                dead = action_went_nowhere(seen, painted, kind) and action_went_nowhere(seen, after, kind)
                row = {
                    "action": kind,
                    "target": resolved.get("target") or "",
                    "match": resolved.get("match") or "",
                    "cell": resolved.get("cell") or "",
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
                    "composer_after": screen.composer_text(app),
                    "viewport": screen.viewport_text(app),
                    "engine": screen.engine_state(engine),
                    "screen_class": type(app.screen).__name__,
                    "reply_streaming": _reply_streaming(app, engine),
                }
                if kind in ("click", "hover"):
                    row["control"] = _clicked_control(app, resolved)
                _remember_action(record, record_dir, row)
                _refresh_transcript(engine, app, record, started)
                _note_file_change(record, opening, workspace, started)
                _save_step(app, step_dir, len(record["actions"]))
                if settle_state == "timeout":
                    record["stop_reason"] = "timeout"
                    break
            _refresh_transcript(engine, app, record, started)
            _note_file_change(record, opening, workspace, started)
            record["events"] = events
            surface, modal_name = screen.current_surface(app)
            record["surface"] = surface
            record["modal"] = modal_name
            record["screen"] = screen.viewport_text(app)
            record["scrollback"] = screen.scrollback_text(app)
            record["notices"] = screen.notices(app)
            record["recovery"] = screen.recovery_visible(app)
            record["ui_errors"] = screen.ui_errors(app)
            record["ui_error_texts"] = screen.ui_error_texts(app)
            record["elapsed_s"] = round(time.monotonic() - started, 3)
            record["turns"] = sum(
                1 for turn in record["transcript"] if turn.get("role") == "user"
            )
            record["secrets_found"] = _secrets_leaked(home, record["transcript"])
            record["engine"] = screen.engine_state(engine)
            record["reply_streaming"] = _reply_streaming(app, engine)
            engine = _live_engine(app, engine)
            interviewer = getattr(policy, "interview", None)
            if live_person and callable(interviewer):
                record["interview"] = interviewer(observe(
                    app, engine, events, started, record, profile, workspace_digest, _budget(policy),
                ))
            # The session closer in ``run_scenario`` still closes the engine
            # this function was given. After a switch that object is already
            # closed, and the app's current engine is the one that must stop.
            if engine is not None:
                record["_live_engine"] = engine
            screenshot = str((scenario.get("world") or {}).get("screenshot") or "")
            if screenshot:
                try:
                    app.save_screenshot(screenshot)
                except Exception:
                    record["screenshot_error"] = "The screen capture did not write."

    try:
        asyncio.run(main())
    finally:
        if restore_discovery is not None:
            restore_discovery()
    return record


def _disable_local_discovery(scenario):
    """Hide host model servers for this session when the scenario asks.

    Returns a restore callable, or None when discovery stays as it is.
    """
    world = (scenario or {}).get("world") or {}
    if world.get("local_discovery", True):
        return None
    from hotfix_harness import onboarding

    original = onboarding.discover_ready_routes

    def hidden(*args, **kwargs):
        """Return no found routes."""
        return []

    onboarding.discover_ready_routes = hidden

    def restore():
        """Put the real discovery function back."""
        onboarding.discover_ready_routes = original

    return restore


def _opener(scenario, workspace):
    """Return the function Neo V7 calls to open another harness.

    The app calls ``open_engine(generation_id, resume=..., workspace=...,
    carry=..., session_id=...)``. A scripted session opens the new
    generation with the same scripted model. A live session uses the same
    opener the installed interface uses.
    """
    agent = (scenario or {}).get("agent") or {}
    scripted = agent.get("mode") == "scripted"
    home_workspace = workspace

    def opener(generation_id, resume="", workspace="", carry=None, session_id="default"):
        """Open ``generation_id`` in this playtest workspace."""
        chosen = workspace or home_workspace
        if scripted:
            from hotfix_coder.playtest.session import hosted_scripted_engine

            return hosted_scripted_engine(
                scenario,
                generation_id,
                chosen,
                resume=resume,
                session_id=session_id or "playtest",
                carry=carry,
            )
        from hotfix_coder.engine_client import open_engine

        overrides = dict(carry or {})
        return open_engine(
            generation_id,
            chosen,
            overrides=overrides,
            resume=resume,
            session_id=session_id or "playtest",
        )

    return opener


def _live_engine(app, engine):
    """Return the engine the app is using now, or ``engine`` when the app has none.

    After an in-session harness switch the app holds a different engine.
    The driver captured the first one. Reading ``app.engine`` keeps later
    observations, settles, and transcript refreshes on the live engine.
    """
    current = getattr(app, "engine", None)
    if current is not None:
        return current
    return engine


def _note_file_change(record, before, workspace, started):
    """Record paths that differ from the opening tree, and the first time."""
    if not workspace:
        return
    changed = changed_paths(before, capture_tree(workspace))
    record["changed_files"] = changed
    if changed and record.get("first_file_change_s") is None:
        record["first_file_change_s"] = round(time.monotonic() - started, 3)


def _secrets_leaked(home, transcript):
    """Return True when a secrets.json value of 6+ characters appears in the transcript."""
    import json
    import os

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
    """Ask the policy how much turn and time budget is left, if it has one."""
    reporter = getattr(policy, "remaining_budget", None)
    if reporter is None:
        return None
    return reporter()


def observe(app, engine, events, started, record, profile, workspace_digest, budget=None):
    """Build the observation dict the person is allowed to see right now.

    ``viewport`` is the painted terminal. ``composer_text`` is the draft.
    The engine event list stays on the observation for the fact sheet and
    is not copied into the persona prompt.
    """
    surface, modal_name = screen.current_surface(app)
    rows = screen.transcript_rows(engine)
    tail = []
    latest_agent = None
    for index, turn in enumerate(rows):
        if turn.get("role") == "agent":
            latest_agent = index
    start = 0
    if len(rows) > 6:
        start = len(rows) - 6
    for index, turn in enumerate(rows[start:], start=start):
        limit = 500
        if index == latest_agent and turn.get("role") == "agent":
            limit = 6000
        tail.append({"role": turn["role"], "text": _clip_marked(turn["text"], limit)})
    recent = []
    for event in events[-8:]:
        recent.append({
            "type": event.get("type"),
            "tool": event.get("toolName") or event.get("tool") or "",
            "error": bool(event.get("isError")),
        })
    sent = sum(1 for turn in rows if turn.get("role") == "user")
    observation = {
        "surface": surface,
        "modal": modal_name,
        "viewport": screen.viewport_text(app),
        "composer_text": screen.composer_text(app),
        "transcript_tail": tail,
        "recent_events": recent,
        "elapsed_s": round(time.monotonic() - started, 3),
        "turn_index": sent,
        "budget_remaining": budget,
        "running": bool(engine.is_running()),
        "reply_streaming": _reply_streaming(app, engine),
        "recent_actions": reduce_actions(record.get("actions") or [], limit=12),
        "your_actions": reduce_actions(record.get("actions") or [], limit=0),
    }
    warning = repeat_warning(record.get("actions") or [])
    if warning:
        observation["repeat_warning"] = warning
    if observation["reply_streaming"]:
        observation["screen_note"] = (
            "The reply is still being written. A sentence that stops mid-way is not finished yet."
        )
    if profile == "oracle" and workspace_digest:
        observation["workspace_digest"] = workspace_digest
    return observation


def resolve_action(action, observation, app=None):
    """Accept a click or hover when its words or cell are on the painted screen.

    Say, type, send, press, scroll, and wait pass through. A click whose
    words are not on the viewport is refused. When ``app`` is given, the
    cell prefers a control over the same words in plain text.
    """
    kind = action.get("action")
    if kind not in ("click", "hover"):
        return action
    viewport = observation.get("viewport") or ""
    if app is not None:
        cell = screen.click_target(app, action, viewport)
    else:
        cell = screen.click_cell(action, viewport)
    if cell is None:
        return None
    resolved = dict(action)
    resolved["cell"] = "%s,%s" % (cell[0], cell[1])
    return resolved


def screen_signature(app):
    """Return a fingerprint of what the person can currently see.

    Animation on the waiting line is folded out, and the header clock is
    replaced with a fixed time, so a scramble glyph or a ticking second is
    not treated as a changed screen. The rest of the header stays, so a
    rename or a theme change on that line still counts.
    """
    surface, modal_name = screen.current_surface(app)
    view = screen.stable_text(screen.viewport_text(app))
    lines = view.splitlines()
    if lines:
        lines[0] = re.sub(r"\d{2}:\d{2}:\d{2}", "00:00:00", lines[0])
    return (surface, modal_name, "\n".join(lines), screen.composer_text(app))


def action_went_nowhere(before, after, kind):
    """Return True when a product action did not change the screen fingerprint.

    The driver compares the fingerprint from before the action with the
    paint right after it and with the screen after settle. A dead end is
    when both of those later fingerprints still match the first.
    """
    if kind not in ("click", "press", "say", "type", "send", "scroll", "hover", "paste_key"):
        return False
    return before == after


async def settle(pilot, app, engine, timeout, seen=None, allow_tick=False):
    """Wait until the UI is ready for the next person action.

    Returns ``question``, ``modal``, ``onboarding``, ``idle``, ``tick``, or
    ``timeout``. A live person gets ``tick`` while the turn is still running,
    once the viewport has changed or ``TICK_S`` has passed, so they can act
    during the turn. A script waits for idle unless the step asked to act
    during the turn.

    The idle grace is 1.5 seconds. A scripted reply can be scheduled after
    the engine already looks idle.
    """
    deadline = time.monotonic() + float(timeout)
    await pilot.pause(0.05)
    idle_since = None
    tick_since = time.monotonic()
    start_view = screen.stable_text(screen.viewport_text(app))
    current = engine
    while time.monotonic() < deadline:
        surface, _modal = screen.current_surface(app)
        if surface == "question" and seen is not None and screen_signature(app) == seen:
            await pilot.pause(0.05)
            continue
        if surface in ("question", "modal", "onboarding"):
            # The card is in the widget tree a frame before it is painted.
            # Hand the screen over only once the paint has stopped moving.
            await _wait_for_stable_view(pilot, app, deadline)
            return surface
        current = _live_engine(app, current)
        if current.is_running():
            idle_since = None
            if allow_tick:
                changed = screen.stable_text(screen.viewport_text(app)) != start_view
                if changed or time.monotonic() - tick_since >= TICK_S:
                    return "tick"
        elif _question_pending(current):
            idle_since = None
        else:
            if idle_since is None:
                idle_since = time.monotonic()
            elif time.monotonic() - idle_since >= 1.5:
                surface, _modal = screen.current_surface(app)
                if surface in ("question", "modal", "onboarding"):
                    await _wait_for_stable_view(pilot, app, deadline)
                    return surface
                return "idle"
        await pilot.pause(0.05)
    return "timeout"


async def _wait_for_stable_view(pilot, app, deadline):
    """Wait until the painted viewport stays the same for three frames.

    A question card, a dialog, and the setup screen all mount before their
    text reaches the compositor. Three matching frames is enough for that
    paint to finish. Animation and clocks are ignored, and the wait is never
    longer than ``STABLE_CAP_S``, so a moving row cannot hold up the person.
    """
    last = None
    stable = 0
    deadline = min(deadline, time.monotonic() + STABLE_CAP_S)
    while time.monotonic() < deadline:
        view = _noticeable(screen.viewport_text(app))
        if view and view == last:
            stable += 1
            if stable >= 3:
                return
        else:
            stable = 0
            last = view
        await pilot.pause(0.05)


def _reply_streaming(app, engine):
    """Return True when a reply is still being written on screen.

    The engine can look idle while the transcript is still revealing text.
    The interface keeps its own running flag until the turn is closed on
    screen. Reading that flag works in every language and does not depend on
    the wording of the box.
    """
    if engine.is_running():
        return True
    state = getattr(app, "_state", None) or {}
    return bool(state.get("running"))


async def _wait_until_changed(pilot, app, engine):
    """Sit with the screen until it changes in a way a person would notice.

    A one-character clock tick does not count. New words, a new surface, or
    the turn ending does. The wait also ends at ``WAIT_CAP_S``.
    """
    start = _noticeable(screen.viewport_text(app))
    start_surface = screen.current_surface(app)[0]
    was_running = bool(engine.is_running())
    deadline = time.monotonic() + WAIT_CAP_S
    current = engine
    while time.monotonic() < deadline:
        await pilot.pause(0.25)
        current = _live_engine(app, current)
        view = _noticeable(screen.viewport_text(app))
        surface = screen.current_surface(app)[0]
        if surface != start_surface:
            return
        if was_running and not current.is_running():
            return
        if view != start and abs(len(view) - len(start)) > 8:
            return
        if view != start and view[:80] != start[:80]:
            return


def _noticeable(viewport):
    """Drop the header clock and animation so a ticking second is not a screen change.

    The rest of the header stays, so a rename or a theme flash on that
    line still counts as a change a wait should notice.
    """
    lines = screen.stable_text(viewport).splitlines()
    if lines:
        lines[0] = re.sub(r"\d{2}:\d{2}:\d{2}", "00:00:00", lines[0])
    return "\n".join(lines)


def _motion_of(scenario, live_person):
    """Return the motion setting for this session.

    A named ``world.motion`` wins. Otherwise a persona or hybrid session
    runs with full animation, and a script keeps motion off so exact
    screens stay comparable.
    """
    named = str(((scenario or {}).get("world") or {}).get("motion") or "").strip()
    if named in ("off", "subtle", "full"):
        return named
    if live_person:
        return "full"
    return "off"


def reduce_actions(actions, limit=12):
    """Return a short memory of earlier actions, oldest first.

    Each row keeps the action, a short ``what``, and a ``result``. Notes
    keep their text clipped to 80 characters. ``limit`` of 0 means every
    action, which is what the interview receives.
    """
    rows = list(actions or [])
    if limit and len(rows) > limit:
        rows = rows[-limit:]
    reduced = []
    for row in rows:
        reduced.append(_reduce_action(row))
    return reduced


def _reduce_action(row):
    """Reduce one action row to the fields the persona is allowed to remember."""
    row = row or {}
    kind = str(row.get("action") or "")
    if kind == "note":
        text = str(row.get("text") or "")
        if len(text) > 80:
            text = text[:80]
        return {"action": "note", "what": text, "result": ""}
    what = str(row.get("match") or row.get("key") or row.get("text") or row.get("target") or "")
    if len(what) > 60:
        what = what[:60]
    if row.get("invalid"):
        result = "not on screen"
    elif row.get("dead_end"):
        result = "nothing changed"
    else:
        result = "screen changed"
    return {"action": kind, "what": what, "result": result}


def _stop_detail(actions):
    """Return ``progressing`` or ``stalled`` for a session that hit a cap.

    Progressing means at least one of the last five product actions changed
    the screen, and the repeat warning is not active.
    """
    if repeat_warning(actions):
        return "stalled"
    product = []
    for row in actions or []:
        kind = str((row or {}).get("action") or "")
        if kind in ("note", "stop", "wait"):
            continue
        product.append(row)
    recent = product[-5:]
    for row in recent:
        if not row.get("dead_end") and not row.get("invalid"):
            return "progressing"
    return "stalled"


def repeat_warning(actions):
    """Warn when the last three product actions were the same and changed nothing."""
    product = []
    for row in actions or []:
        kind = str((row or {}).get("action") or "")
        if kind in ("note", "stop", "wait"):
            continue
        product.append(row)
    if len(product) < 3:
        return ""
    last = product[-3:]
    keys = []
    for row in last:
        target = row.get("match") or row.get("key") or row.get("text") or row.get("target") or ""
        keys.append((row.get("action"), target))
        if not row.get("dead_end"):
            return ""
    if keys[0] == keys[1] == keys[2]:
        return "You have done this three times and nothing changed. Try something else, or stop."
    return ""


def _save_step(app, step_dir, index):
    """Write the painted screen as text and as SVG for one step."""
    if not step_dir:
        return
    stem = os.path.join(step_dir, "%03d" % int(index))
    try:
        with open(stem + ".txt", "w", encoding="utf-8") as handle:
            handle.write(screen.viewport_text(app))
            handle.write("\n")
        app.save_screenshot(stem + ".svg")
    except Exception:
        return


def _question_pending(engine):
    """Return True when the last turn ended on an unanswered question."""
    memory = getattr(getattr(engine, "session", None), "memory", None)
    is_suspended = getattr(memory, "is_suspended", None)
    if is_suspended is None:
        state_fn = getattr(engine, "state", None)
        if callable(state_fn):
            try:
                return bool((state_fn() or {}).get("suspended"))
            except Exception:
                return False
        return False
    return bool(is_suspended())


def paste_key_allowed(scenario, widget):
    """Return True when ``paste_key`` may type into ``widget``.

    The scenario must be ``in_hand``, and the focused widget must be an
    input field. Any other case is refused and the session continues.
    """
    from hotfix_coder.playtest.world import key_state

    if key_state(scenario) != "in_hand":
        return False
    return _is_input_field(widget)


def _is_input_field(widget):
    """Return True when ``widget`` is a field a person can type into."""
    if widget is None:
        return False
    try:
        from textual.widgets import Input, TextArea
    except Exception:
        Input = tuple()
        TextArea = tuple()
    if isinstance(widget, (Input, TextArea)):
        return True
    name = type(widget).__name__
    return name in ("Input", "TextArea", "NeoComposer", "NeoInput")


async def _paste_key(pilot, app, scenario):
    """Type the persona key into the focused field. Return True when refused.

    The key is read from ``HOTFIX_PLAYTEST_PERSONA_KEY``. Nothing else is
    pressed. The value is not returned.
    """
    focused = getattr(app, "focused", None)
    if not paste_key_allowed(scenario, focused):
        return True
    secret = os.environ.get("HOTFIX_PLAYTEST_PERSONA_KEY") or ""
    if not secret:
        return True
    if hasattr(focused, "load_text") and hasattr(focused, "text"):
        focused.load_text(str(focused.text or "") + secret)
    elif hasattr(focused, "value"):
        focused.value = str(focused.value or "") + secret
    else:
        await pilot.press(*list(secret))
    await pilot.pause(0.05)
    return False


async def apply_action(pilot, app, action):
    """Perform one resolved action through the pilot.

    ``send`` presses Enter. ``say`` replaces the box, then sends. ``type``
    inserts and does not send. ``click`` and ``hover`` land on a painted
    cell. ``scroll`` moves the transcript stage.
    """
    kind = action.get("action")
    if kind == "send":
        await _focus_composer(pilot, app)
        await pilot.press("enter")
        return {"method": "keys"}
    if kind == "say":
        await _focus_composer(pilot, app)
        text = str(action.get("text") or "")
        app.query_one("#neo-composer").load_text(text)
        await pilot.pause(0.05)
        await pilot.press("enter")
        return {"method": "paste"}
    if kind == "type":
        text = str(action.get("text") or "")
        method = await _insert_text(pilot, app, text)
        return {"method": method}
    if kind == "scroll":
        direction = str(action.get("direction") or "down")
        stage = app.query_one("#neo-stage")
        if direction == "up":
            stage.scroll_page_up(animate=False)
        else:
            stage.scroll_page_down(animate=False)
        await pilot.pause(0.05)
        return {"method": ""}
    if kind == "press":
        key = str(action.get("key") or "")
        if not key:
            raise PlaytestError("A press action is missing its key.")
        await pilot.press(key)
        return {"method": "keys"}
    if kind in ("click", "hover"):
        cell = screen.parse_cell(action.get("cell") or "")
        if cell is None:
            raise PlaytestError("A %s action is missing its cell." % kind)
        if kind == "hover":
            await pilot.hover(offset=cell)
        else:
            widget, inner = _widget_under(app, cell)
            landed = await pilot.click(widget, offset=inner)
            if not landed:
                raise PlaytestError("Click missed %s." % (action.get("match") or action.get("cell")))
        return {"method": ""}
    raise PlaytestError("Cannot apply action %r." % kind)


def _remember_action(record, record_dir, row):
    """Append one action to the in-memory record and to ``actions.jsonl``.

    Writing as the action happens is what lets a later crash debrief see
    the steps that already ran. The finished session still rewrites the
    file from the complete record.
    """
    record["actions"].append(row)
    _append_live_row(record_dir, "actions.jsonl", row)


def _append_live_row(record_dir, name, row):
    """Append one row to a live record file when a record directory exists."""
    if not record_dir:
        return
    append_jsonl_row(os.path.join(record_dir, name), row)


def _clicked_control(app, action):
    """Return the control name under a resolved click or hover cell."""
    cell = screen.parse_cell((action or {}).get("cell") or "")
    if cell is None:
        return ""
    try:
        widget, _region = app.get_widget_at(cell[0], cell[1])
    except Exception:
        return ""
    return screen.control_name(widget)


def _widget_under(app, cell):
    """Return the widget painted at ``cell`` and the cell's offset inside that widget.

    A terminal mouse click names the widget under the pointer. The pilot names the
    whole screen when it is given only an offset, and a dialog then reads every
    click inside it as a click on its dimmed backdrop. Naming the widget keeps a
    scripted click the same as a real one.
    """
    from textual.errors import NoWidget

    try:
        widget, _region = app.get_widget_at(cell[0], cell[1])
    except NoWidget:
        raise PlaytestError("Nothing is painted at %s,%s." % (cell[0], cell[1]))
    origin = widget.region.offset
    return widget, (cell[0] - origin.x, cell[1] - origin.y)


async def _focus_composer(pilot, app):
    """Focus the Neo V7 composer and let the app paint that focus."""
    app.query_one("#neo-composer").focus()
    await pilot.pause(0.05)


async def _insert_text(pilot, app, text):
    """Insert ``text`` at the end of the composer and return ``paste`` or ``keys``."""
    await _focus_composer(pilot, app)
    if not text:
        return "keys"
    composer = app.query_one("#neo-composer")
    if len(text) > PASTE_AT:
        composer.load_text(str(composer.text or "") + text)
        await pilot.pause(0.05)
        return "paste"
    await pilot.press(*list(text))
    return "keys"


def _refresh_transcript(engine, app, record, started):
    """Copy the transcript into the record and note when a reply first became visible."""
    rows = screen.transcript_rows(engine)
    record["transcript"] = rows
    if record.get("first_agent_text_s") is None:
        for row in rows:
            if row.get("role") == "agent" and str(row.get("text") or "").strip():
                record["first_agent_text_s"] = round(time.monotonic() - started, 3)
                break


def _empty_record(scenario):
    """The record fields the rest of the pipeline expects."""
    person = scenario.get("person") or {}
    agent = scenario.get("agent") or {}
    return {
        "scenario_id": scenario.get("id") or "",
        "tags": list(scenario.get("tags") or []),
        "brief": _brief_sentence(scenario),
        "git_sha": "",
        "generation_id": "",
        "source_hash": "",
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
        "ui_errors": 0,
        "ui_error_texts": [],
        "secrets_found": False,
        "invalid_action": "",
        "size": [],
        "interview": {},
        "reply_streaming": False,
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
    return _clip_marked(text, limit)


def _clip_marked(text, limit):
    """Clip ``text`` and name how many characters were left out.

    The marker is exact so a person can tell a clipped record from a reply
    that the product itself cut off.
    """
    body = str(text or "")
    if len(body) <= limit:
        return body
    extra = len(body) - limit
    return body[:limit] + "[clipped by the playtest: %d more characters]" % extra
