"""Scripted probes for Neo V7 bugs and regressions.

Each probe is a host session with a scripted person and, when a reply is
needed, a scripted agent. No model and no Docker. A probe records what it
expected and what the screen did. A miss is a lead for the report. It is
not yet a confirmed bug: the report replays it before saying confirmed.

The probes cover the 24 December notes, the dialogs, the modes, themes,
and languages, and the two leads from the earlier pilot: the first click
on a mode row, and the mode picker at 80 columns.
"""

import json
import os

from hotfix_coder.playtest.session import run_scenario
from hotfix_coder.playtest.world import PlaytestError, default_cache_dir, default_vault_dir


SIZES = ("narrow", "default", "wide")


def run_probes(cache_dir="", vault_dir=""):
    """Run every probe and write ``probe-findings.md``. Return that path."""
    cache = cache_dir or default_cache_dir()
    vault = vault_dir or default_vault_dir()
    batch = "probes"
    rows = []
    for probe in _probes():
        rows.extend(_run_one(probe, cache, vault, batch))
    out_dir = os.path.join(vault, "debriefs", batch)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "probe-findings.md")
    lines = ["# Probe findings", ""]
    misses = [row for row in rows if not row["ok"]]
    lines.append("%s checks, %s misses." % (len(rows), len(misses)))
    lines.append("")
    for row in rows:
        mark = "held" if row["ok"] else "miss"
        lines.append("- %s [%s] %s: %s" % (row["id"], row["size"], mark, row["detail"]))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines).rstrip() + "\n")
    return path


def _run_one(probe, cache, vault, batch):
    """Run one probe at each size it asks for and return result rows."""
    rows = []
    sizes = probe.get("sizes") or SIZES
    for size in sizes:
        scenario = dict(probe["scenario"])
        scenario["id"] = "%s-%s" % (probe["id"], size)
        world = dict(scenario.get("world") or {})
        world["kind"] = "host"
        world["size"] = size
        scenario["world"] = world
        folder = os.path.join(cache, batch)
        os.makedirs(folder, exist_ok=True)
        scenario_path = os.path.join(folder, scenario["id"] + ".json")
        with open(scenario_path, "w", encoding="utf-8") as handle:
            json.dump(scenario, handle, indent=2)
            handle.write("\n")
        try:
            run_scenario(
                scenario_path,
                cache_dir=cache,
                vault_dir=vault,
                batch_id=batch,
                scenario=scenario,
            )
        except PlaytestError as exc:
            rows.append({
                "id": probe["id"],
                "size": size,
                "ok": False,
                "detail": "the session failed: %s" % exc,
            })
            continue
        record_dir = os.path.join(cache, batch, scenario["id"])
        ok, detail = probe["check"](record_dir, size)
        rows.append({"id": probe["id"], "size": size, "ok": ok, "detail": detail})
    return rows


def _probes():
    """Return the probe list. Each item has an id, a scenario, and a check."""
    return [
        {"id": "theme-preview", "sizes": ("default",), "scenario": _theme_preview(), "check": _check_theme_preview},
        {"id": "model-choice", "sizes": ("default",), "scenario": _model_choice(), "check": _check_model_choice},
        {"id": "wordmark-top", "sizes": SIZES, "scenario": _hello(), "check": _check_wordmark},
        {"id": "next-steps", "sizes": SIZES, "scenario": _next_steps(), "check": _check_next_steps},
        {"id": "review-changes", "sizes": ("default",), "scenario": _review(), "check": _check_review},
        {"id": "key-card-composer", "sizes": ("default",), "scenario": _key_card(), "check": _check_key_card},
        {"id": "dialogs", "sizes": SIZES, "scenario": _dialogs(), "check": _check_dialogs},
        {"id": "mode-click", "sizes": SIZES, "scenario": _mode_click(), "check": _check_mode_click},
        {"id": "model-click", "sizes": ("default", "wide"), "scenario": _model_click(), "check": _check_model_click},
        {"id": "mode-picker-fit", "sizes": ("narrow",), "scenario": _mode_open(), "check": _check_mode_fit},
        {"id": "language-cycle", "sizes": ("default",), "scenario": _language(), "check": _check_language},
        {"id": "theme-cycle", "sizes": ("default",), "scenario": _theme_cycle(), "check": _check_theme_cycle},
        {"id": "undo", "sizes": ("default",), "scenario": _undo(), "check": _check_undo},
        {"id": "edit-cancel", "sizes": SIZES, "scenario": _edit_cancel(), "check": _check_edit_cancel},
        {"id": "edit-send", "sizes": SIZES, "scenario": _edit_send(), "check": _check_edit_send},
        {"id": "edit-while-running", "sizes": ("default",), "scenario": _edit_running(), "check": _check_edit_running},
        {"id": "edit-after-steer", "sizes": ("default",), "scenario": _edit_after_steer(), "check": _check_edit_after_steer},
        {"id": "stop", "sizes": ("default",), "scenario": _stop(), "check": _check_stop},
        {"id": "rename", "sizes": ("default",), "scenario": _rename(), "check": _check_rename},
        {"id": "first-run-splash", "sizes": SIZES, "scenario": _first_run(), "check": _check_first_run},
        {"id": "setup-cards-fit", "sizes": SIZES, "scenario": _setup_cards_fit(), "check": _check_setup_cards_fit},
        {"id": "skip-setup", "sizes": ("default",), "scenario": _skip_setup(), "check": _check_skip_setup},
        {"id": "rail-beside-chat", "sizes": SIZES, "scenario": _rail_beside_chat(), "check": _check_rail_beside_chat},
        {"id": "rail-resume", "sizes": ("default",), "scenario": _rail_resume(), "check": _check_rail_resume},
        {"id": "settings-saved", "sizes": ("default",), "scenario": _settings_saved(), "check": _check_settings_saved},
    ]


def _script(steps, agent=None, world=None, brief="Probe the screen"):
    """Build a host script scenario."""
    scenario = {
        "brief": brief,
        "turn_timeout_s": 25,
        "world": world or {"fixture": "calc"},
        "agent": agent or {"mode": "scripted", "replies": [{"match": "hello", "steps": [{"text": "Hello."}]}]},
        "person": {"policy": "script", "steps": steps},
        "probes": [],
        "tags": ["probe"],
    }
    return scenario


def _theme_preview():
    """Open settings, move the theme highlight, and leave with Escape."""
    return _script([
        {"action": "press", "key": "ctrl+s"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "escape"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _model_choice():
    """Open the model picker and look for more than the current model."""
    return _script([
        {"action": "press", "key": "ctrl+p"},
        {"action": "press", "key": "escape"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _hello():
    """Send one message so the conversation has a top to scroll to."""
    return _script([
        {"action": "say", "text": "hello"},
        {"action": "scroll", "direction": "up"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _next_steps():
    """Ask for a reply that offers next steps, then click one."""
    agent = {
        "mode": "scripted",
        "replies": [{
            "match": "hello",
            "steps": [
                {"tool": "suggest_next_steps", "arguments": {"steps": ["Show the rate", "Leave the file alone"]}},
                {"text": "calc.py defines add and sets RATE = 1."},
            ],
        }, {
            "match": "Show the rate",
            "steps": [{"text": "RATE is 1."}],
        }],
    }
    return _script([
        {"action": "say", "text": "hello"},
        {"action": "hover", "match": "Show the rate"},
        {"action": "click", "match": "Show the rate"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _review():
    """A turn that changes no file should not offer Review changes."""
    return _hello()


def _key_card():
    """Open a key card, then type a normal message in the composer."""
    agent = {
        "mode": "scripted",
        "replies": [{
            "match": "Search the web",
            "steps": [{"tool": "request_secret", "arguments": {"name": "BRAVE_API_KEY", "purpose": "Search the web."}}],
        }, {
            "match": "Never mind",
            "steps": [{"text": "The key request was dismissed."}],
        }],
    }
    return _script([
        {"action": "say", "text": "Search the web"},
        {"action": "say", "text": "Never mind, just say hello", "when": "question"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _dialogs():
    """Open each dialog by key and close it with Escape."""
    steps = []
    for key in ("ctrl+m", "ctrl+p", "ctrl+r", "ctrl+s", "ctrl+k", "ctrl+l"):
        steps.append({"action": "press", "key": key})
        steps.append({"action": "press", "key": "escape"})
    steps.append({"action": "stop", "reason": "goal_met"})
    return _script(steps)


def _mode_click():
    """Open the mode picker and click Thinker once."""
    return _script([
        {"action": "press", "key": "ctrl+m"},
        {"action": "click", "match": "Thinker"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _model_click():
    """Open the model picker and click one visible model row once."""
    return _script([
        {"action": "press", "key": "ctrl+p"},
        {"action": "click", "match": "GLM-5.3"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _mode_open():
    """Open the mode picker and leave it open for the fit check."""
    return _script([
        {"action": "press", "key": "ctrl+m"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _language():
    """Cycle the language once and look for a translated composer hint."""
    return _script([
        {"action": "press", "key": "ctrl+o"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _theme_cycle():
    """Cycle the theme once."""
    return _script([
        {"action": "press", "key": "ctrl+t"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _undo():
    """Send a message, then click Undo."""
    return _script([
        {"action": "say", "text": "hello"},
        {"action": "click", "match": "\u21ba"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _edit_agent(delay_s=0):
    """A scripted agent with one distinct reply per message the edit probes send."""
    replies = []
    for word in ("alpha", "bravo", "charlie", "delta"):
        replies.append({"match": word, "steps": [{"text": "Reply to %s." % word}]})
    return {"mode": "scripted", "delay_s": delay_s, "replies": replies}


def _edit_cancel():
    """Leave a draft, edit the last message, then cancel."""
    return _script([
        {"action": "say", "text": "alpha"},
        {"action": "say", "text": "bravo"},
        {"action": "type", "text": "my draft"},
        {"action": "scroll", "direction": "up"},
        {"action": "click", "match": "\u270e"},
        {"action": "click", "match": "Cancel"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=_edit_agent())


def _edit_send():
    """Send two messages, then edit the first one and send it."""
    return _script([
        {"action": "say", "text": "alpha"},
        {"action": "say", "text": "bravo"},
        {"action": "scroll", "direction": "up"},
        {"action": "scroll", "direction": "up"},
        {"action": "click", "match": "\u270e"},
        {"action": "say", "text": "charlie"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=_edit_agent())


def _edit_running():
    """Edit a message while its reply is still being written."""
    return _script([
        {"action": "say", "text": "alpha", "during": True},
        {"action": "click", "match": "\u270e", "during": True},
        {"action": "say", "text": "charlie"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=_edit_agent(delay_s=3))


def _edit_after_steer():
    """Steer the first turn, then edit the second message.

    A click lands on the first match. The steered reply is long, so the first
    message is off screen and the only Edit in view is the second message's.
    """
    agent = _edit_agent(delay_s=3)
    agent["replies"][0]["steps"].insert(0, {"tool": "ls", "arguments": {"path": "."}})
    long_reply = "Reply to delta.\n\n" + "\n".join("- item %d" % number for number in range(40))
    agent["replies"][3]["steps"] = [{"text": long_reply}]
    return _script([
        {"action": "say", "text": "alpha", "during": True},
        {"action": "say", "text": "delta"},
        {"action": "say", "text": "bravo"},
        {"action": "click", "match": "\u270e"},
        {"action": "say", "text": "charlie"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _stop():
    """Start a delayed reply and stop it."""
    agent = {
        "mode": "scripted",
        "delay_s": 8,
        "replies": [{"match": "hello", "steps": [{"text": "This should not finish."}]}],
    }
    return _script([
        {"action": "say", "text": "hello", "during": True},
        {"action": "press", "key": "escape"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _rename():
    """Open the session name and type a new one."""
    return _script([
        {"action": "click", "match": "Hotfix Coder"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _live_setup_agent():
    """A live-style pin so first-run setup asks for a model. The person is a script."""
    return {
        "provider": "openrouter",
        "model": "deepseek/deepseek-v4.1-flash-1017",
        "base_url": "https://openrouter.ai/api/v1",
    }


def _first_run():
    """A fresh home should open on Get Started."""
    return _script(
        [{"action": "stop", "reason": "goal_met"}],
        agent=_live_setup_agent(),
        world={"first_run": True, "no_key": True},
    )


def _setup_cards_fit():
    """Walk first-run as far as the two setup choices."""
    return _script(
        [
            {"action": "click", "match": "Get Started"},
            {"action": "click", "match": "Continue"},
            {"action": "stop", "reason": "goal_met"},
        ],
        agent=_live_setup_agent(),
        world={"first_run": True, "no_key": True},
    )


def _skip_setup():
    """Skip first-run setup with no key, then try to send a message."""
    return _script(
        [
            {"action": "click", "match": "Get Started"},
            {"action": "click", "match": "Continue"},
            {"action": "click", "match": "Skip for now"},
            {"action": "say", "text": "hello"},
            {"action": "stop", "reason": "goal_met"},
        ],
        agent=_live_setup_agent(),
        world={"first_run": True, "no_key": True},
    )


def _rail_beside_chat():
    """Open the side panel, then send one message."""
    return _script([
        {"action": "press", "key": "ctrl+b"},
        {"action": "say", "text": "hello"},
        {"action": "scroll", "direction": "up"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _screen(record_dir):
    """Read the final screen text."""
    path = os.path.join(record_dir, "screen.txt")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


def _actions(record_dir):
    """Read the action rows."""
    path = os.path.join(record_dir, "actions.jsonl")
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _viewport_after(record_dir, key):
    """Return the viewport stored on the first action with this key or match."""
    for row in _actions(record_dir):
        if row.get("key") == key or row.get("match") == key:
            return str(row.get("viewport") or "")
    return ""


def _check_theme_preview(record_dir, size):
    """Escape from a theme highlight should leave settings, and the session should finish."""
    del size
    text = _screen(record_dir)
    if "Settings" in text and "THEME" in text:
        return False, "Escape left the settings dialog open."
    return True, "Settings closed after a theme highlight and Escape."


def _check_model_choice(record_dir, size):
    """The model picker should list a model the person can choose."""
    del size
    view = _viewport_after(record_dir, "ctrl+p")
    if "Model" not in view and "model" not in view.lower():
        return False, "Ctrl+P did not show a model picker."
    return True, "The model picker opened."


def _check_wordmark(record_dir, size):
    """After scrolling up, the wordmark should still be reachable at the top."""
    del size
    opening = ""
    path = os.path.join(record_dir, "opening.txt")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            opening = handle.read()
    if "HOTFIX" not in opening and "Hotfix" not in opening:
        return False, "The opening screen did not show the Hotfix wordmark."
    scrolled = _viewport_after(record_dir, "") 
    # The scroll action stores its own viewport. Find it.
    for row in _actions(record_dir):
        if row.get("action") == "scroll":
            scrolled = str(row.get("viewport") or "")
    if "HOTFIX" not in scrolled and "Hotfix" not in scrolled and "Patch fast" not in scrolled:
        return False, "After scrolling up, the wordmark was not on screen."
    return True, "The wordmark was on the opening screen and after scrolling up."


def _check_next_steps(record_dir, size):
    """Optional Next Steps should appear, and a click should send that row."""
    del size
    blob = _screen(record_dir)
    for row in _actions(record_dir):
        blob += "\n" + str(row.get("viewport") or "")
    if "Optional Next Steps:" not in blob:
        return False, "The heading Optional Next Steps: never appeared."
    transcript = ""
    path = os.path.join(record_dir, "transcript.md")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            transcript = handle.read()
    if "Show the rate" not in transcript:
        return False, "Clicking the next-step row did not send its label."
    if "Optional Next Steps:" in _screen(record_dir):
        return False, "The next-step rows were still open after a choice."
    return True, "Next steps appeared, a click sent the row, and the rows closed."


def _check_review(record_dir, size):
    """A reply that changed no file should not show Review changes."""
    del size
    if "Review changes" in _screen(record_dir) or "Review Changes" in _screen(record_dir):
        return False, "Review changes appeared after a turn that changed no file."
    return True, "Review changes stayed hidden when no file changed."


def _check_key_card(record_dir, size):
    """Typing in the composer should dismiss the key card."""
    del size
    path = os.path.join(record_dir, "transcript.md")
    text = ""
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    if "dismissed" not in text.lower() and "Never mind" not in text:
        return False, "The composer message did not dismiss the key card."
    return True, "Typing in the composer dismissed the key card."


def _check_dialogs(record_dir, size):
    """Each dialog key should open a modal, and Escape should close it."""
    misses = []
    rows = _actions(record_dir)
    for index, row in enumerate(rows):
        if row.get("action") != "press" or row.get("key") == "escape":
            continue
        if row.get("settle") != "modal":
            misses.append("%s did not open a dialog at %s" % (row.get("key"), size))
        if index + 1 < len(rows) and rows[index + 1].get("key") == "escape":
            if rows[index + 1].get("settle") == "modal":
                misses.append("Escape did not close the dialog opened by %s" % row.get("key"))
    if misses:
        return False, "; ".join(misses)
    return True, "Each dialog opened and Escape closed it."


def _check_mode_click(record_dir, size):
    """One click on Thinker should select Thinker."""
    del size
    text = _screen(record_dir)
    clicks = [row for row in _actions(record_dir) if row.get("action") == "click"]
    if not clicks:
        return False, "The click on Thinker did not land."
    if clicks[0].get("dead_end"):
        return False, "The first click on Thinker left the screen unchanged."
    if "Thinker" not in text:
        return False, "After one click, the screen did not show Thinker."
    if "Select Mode" in text:
        return False, "After one click, the mode picker was still open."
    return True, "One click selected Thinker and closed the picker."


def _check_model_click(record_dir, size):
    """One click on a model row should select it, the same as Enter.

    A certified row closes the picker. An uncertified row stays open and
    writes a probe result under the table. Either outcome means the click
    selected the row. At 80 columns that status line is clipped, so this
    probe runs at the default and wide sizes.
    """
    del size
    text = _screen(record_dir)
    clicks = [row for row in _actions(record_dir) if row.get("action") == "click"]
    if not clicks:
        return False, "The click on a model row did not land."
    blob = text
    for row in _actions(record_dir):
        blob += "\n" + str(row.get("viewport") or "")
    if "Select Model" not in text:
        return True, "One click selected a model and closed the picker."
    if "not functional" in blob or "HTTP 401" in blob:
        return True, "One click selected the model row and the picker reported the probe."
    if clicks[0].get("dead_end"):
        return False, "The first click on a model row left the screen unchanged."
    return False, "After one click, the model picker neither closed nor reported a probe."


def _check_mode_fit(record_dir, size):
    """At 80 columns the mode picker should still show the last mode."""
    del size
    view = _viewport_after(record_dir, "ctrl+m") or _screen(record_dir)
    if "Breaker" not in view:
        return False, "At 80 columns the mode picker did not show Breaker."
    return True, "The mode picker showed Breaker at 80 columns."


def _check_language(record_dir, size):
    """Cycling language should change a visible English string."""
    del size
    text = _screen(record_dir)
    if "Ask anything" in text:
        return False, "Ctrl+O left the English composer hint on screen."
    return True, "Ctrl+O changed the composer hint."


def _check_theme_cycle(record_dir, size):
    """Cycling the theme should change the screen."""
    del size
    rows = [row for row in _actions(record_dir) if row.get("key") == "ctrl+t"]
    if not rows or rows[0].get("dead_end"):
        return False, "Ctrl+T did not change the screen."
    return True, "Ctrl+T changed the screen."


def _check_undo(record_dir, size):
    """Undo should remove the sent message from the transcript."""
    del size
    path = os.path.join(record_dir, "transcript.md")
    text = ""
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    if "**Person.** hello" in text:
        return False, "Undo left the message in the transcript."
    return True, "Undo removed the message."


def _transcript(record_dir):
    """Read the engine's own transcript."""
    path = os.path.join(record_dir, "transcript.md")
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def _check_edit_cancel(record_dir, size):
    """Cancel should bring the draft back and leave both exchanges in place."""
    del size
    rows = _actions(record_dir)
    clicks = [row for row in rows if row.get("action") == "click"]
    if len(clicks) != 2:
        return False, "Edit or Cancel was not on screen to click."
    if clicks[0].get("composer_after") not in ("alpha", "bravo"):
        return False, "Edit put %r in the composer." % clicks[0].get("composer_after")
    if clicks[1].get("composer_after") != "my draft":
        return False, "Cancel left %r in the composer." % clicks[1].get("composer_after")
    if "Cancel" in _screen(record_dir):
        return False, "The Cancel button stayed after the edit was closed."
    text = _transcript(record_dir)
    if "Reply to alpha." not in text or "Reply to bravo." not in text:
        return False, "Cancel changed the conversation."
    return True, "Cancel restored the draft and left the conversation as it was."


def _edit_result(record_dir, gone, kept):
    """Say whether the edited message replaced ``gone`` and left ``kept`` in both views."""
    text = _transcript(record_dir)
    shown = ""
    path = os.path.join(record_dir, "scrollback.txt")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            shown = handle.read()
    for word in gone:
        if word in text or word in shown:
            return False, "%s was still in the conversation after the edit." % word
    for word in kept:
        if word not in text or word not in shown:
            return False, "%s was missing after the edit." % word
    if "Cancel" in _screen(record_dir):
        return False, "The Cancel button stayed after the edit was sent."
    return True, "The edited message replaced the old one and everything after it."


def _check_edit_send(record_dir, size):
    """Sending an edit of the first message should leave only the new exchange."""
    del size
    return _edit_result(record_dir, ("alpha", "bravo"), ("charlie", "Reply to charlie."))


def _check_edit_running(record_dir, size):
    """An edit during a reply should stop that reply and answer the new text."""
    del size
    return _edit_result(record_dir, ("alpha", "Stopped"), ("charlie", "Reply to charlie."))


def _check_edit_after_steer(record_dir, size):
    """The steered exchange before the edited message should survive the edit."""
    del size
    return _edit_result(record_dir, ("bravo",), ("alpha", "delta", "Reply to delta.", "charlie", "Reply to charlie."))


def _check_stop(record_dir, size):
    """Escape during a delayed reply should stop before that reply lands."""
    del size
    path = os.path.join(record_dir, "transcript.md")
    text = ""
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    if "This should not finish." in text:
        return False, "Escape did not stop the delayed reply."
    return True, "Escape stopped the delayed reply."


def _check_rename(record_dir, size):
    """Clicking the header name should open a rename field or change the screen."""
    del size
    rows = [row for row in _actions(record_dir) if row.get("action") == "click"]
    if not rows:
        return False, "The header name was not on screen to click."
    if rows[0].get("dead_end"):
        return False, "Clicking the header name changed nothing."
    return True, "Clicking the header name changed the screen."


def _check_first_run(record_dir, size):
    """A fresh home should show Get Started."""
    del size
    opening = ""
    path = os.path.join(record_dir, "opening.txt")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            opening = handle.read()
    if "Get Started" not in opening:
        return False, "A fresh home did not open on Get Started."
    return True, "A fresh home opened on Get Started."


def _check_setup_cards_fit(record_dir, size):
    """Both setup choices should be fully named on the route step."""
    del size
    text = _screen(record_dir)
    if "Connect Cloud API" not in text:
        return False, "The route step did not show Connect Cloud API."
    if "Connect Local Server" not in text:
        return False, "The route step did not show Connect Local Server."
    return True, "Both setup choices were on screen."


def _check_skip_setup(record_dir, size):
    """After Skip with no key, one Connect Model prompt should appear and no failed certification."""
    del size
    text = _screen(record_dir)
    if text.count("Connect Model") != 1:
        return False, "Connect Model appeared %s times after skipping setup." % text.count("Connect Model")
    if "Retry Last" in text:
        return False, "Retry Last was offered when no model was connected."
    if "could not be certified" in text:
        return False, "Skipping setup still posted a failed certification."
    return True, "Skip showed one Connect Model prompt and no failed certification."


def _check_rail_beside_chat(record_dir, size):
    """The open panel should sit beside the chat, and Ctrl+B should change the screen."""
    del size
    text = _screen(record_dir)
    has_model = False
    you_column = -1
    for line in text.splitlines():
        if "MODEL" in line:
            has_model = True
        if "YOU" in line and you_column < 0:
            you_column = line.find("YOU")
    if you_column < 0:
        for row in _actions(record_dir):
            for line in str(row.get("viewport") or "").splitlines():
                if "YOU" in line:
                    you_column = line.find("YOU")
                    break
            if you_column >= 0:
                break
    if not has_model:
        return False, "The open panel did not show the MODEL heading."
    if "Resume a session" not in text:
        return False, "The open panel did not show Resume a session."
    if you_column < 26:
        return False, "YOU started at column %s, so the panel was not beside the chat." % you_column
    presses = [row for row in _actions(record_dir) if row.get("key") == "ctrl+b"]
    if not presses or presses[0].get("dead_end"):
        return False, "Ctrl+B did not change the screen."
    return True, "The panel sat beside the chat and Ctrl+B opened it."


def _rail_resume():
    """Open the side panel and click Resume a session."""
    return _script([
        {"action": "press", "key": "ctrl+b"},
        {"action": "click", "match": "Resume a session"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_rail_resume(record_dir, size):
    """Clicking Resume a session should open the resume dialog."""
    del size
    clicks = [row for row in _actions(record_dir) if row.get("action") == "click"]
    if not clicks:
        return False, "Resume a session was not on screen to click."
    if clicks[0].get("settle") != "modal":
        return False, "Clicking Resume a session did not open a dialog."
    return True, "Clicking Resume a session opened the resume dialog."


def _settings_saved():
    """Open Settings and confirm the highlighted choice."""
    return _script([
        {"action": "press", "key": "ctrl+s"},
        {"action": "press", "key": "enter"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_settings_saved(record_dir, size):
    """After a Settings choice, the dialog should say the choice was saved."""
    del size
    if "Saved." not in _screen(record_dir):
        return False, "Settings did not say the choice was saved."
    return True, "Settings said the choice was saved."
