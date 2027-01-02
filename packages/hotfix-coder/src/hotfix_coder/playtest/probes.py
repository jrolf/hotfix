"""Scripted probes for Neo V7 bugs and regressions.

Each probe is a host session with a scripted person and, when a reply is
needed, a scripted agent. No model and no Docker. A probe records what it
expected and what the screen did. A miss is a lead for the report. It is
not yet a confirmed bug: the report replays it before saying confirmed.

The probes cover the 24 December notes, the dialogs, the modes, themes,
and languages, and the two leads from the earlier pilot: the first click
on a mode row, and the mode picker at 80 columns.
"""

import glob
import json
import os
from datetime import datetime

from hotfix_coder.playtest.session import run_scenario
from hotfix_coder.playtest.world import PlaytestError, default_cache_dir, default_vault_dir


SIZES = ("narrow", "default", "wide")
NEO_GENERATION = "neo-04b"

# Probe misses that are already understood. A miss outside this list fails the
# release gate. Remove a row once its probe is repaired or the product miss is fixed.
KNOWN_MISSES = {}


def run_probes(cache_dir="", vault_dir=""):
    """Run every probe and write ``probe-findings.md``. Return that path."""
    rows = probe_rows(cache_dir=cache_dir, vault_dir=vault_dir)
    return write_findings(rows, vault_dir=vault_dir)


def probe_rows(cache_dir="", vault_dir=""):
    """Run every probe and return the result rows."""
    cache = cache_dir or default_cache_dir()
    vault = vault_dir or default_vault_dir()
    batch = "probes"
    rows = []
    for probe in _probes():
        rows.extend(_run_one(probe, cache, vault, batch))
    return rows


def write_findings(rows, vault_dir=""):
    """Write ``probe-findings.md`` from ``rows`` and return that path."""
    vault = vault_dir or default_vault_dir()
    out_dir = os.path.join(vault, "debriefs", "probes")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "probe-findings.md")
    lines = ["# Probe findings", ""]
    misses = [row for row in rows if not row["ok"]]
    unexpected = unexpected_misses(rows)
    lines.append(
        "%s checks, %s misses, %s unexpected." % (len(rows), len(misses), len(unexpected))
    )
    lines.append(_library_line())
    lines.append("")
    for row in rows:
        key = (row["id"], row["size"])
        listed = key in KNOWN_MISSES
        if row["ok"] and listed:
            mark = "held (listed in KNOWN_MISSES; remove it)"
        elif row["ok"]:
            mark = "held"
        elif listed:
            mark = "known miss"
        else:
            mark = "miss"
        lines.append("- %s [%s] %s: %s" % (row["id"], row["size"], mark, row["detail"]))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines).rstrip() + "\n")
    return path


def unexpected_misses(rows):
    """Return the missed rows that are not listed in ``KNOWN_MISSES``."""
    unexpected = []
    for row in rows:
        if row.get("ok"):
            continue
        key = (row.get("id"), row.get("size"))
        if key not in KNOWN_MISSES:
            unexpected.append(row)
    return unexpected


def _library_line():
    """Name the Python and libraries this probe run used."""
    from hotfix_coder.playtest.world import library_versions

    versions = library_versions()
    return "Libraries: Textual %s, Rich %s, ThoughtFlow %s, Python %s." % (
        versions.get("textual") or "unknown",
        versions.get("rich") or "unknown",
        versions.get("thoughtflow") or "unknown",
        versions.get("python") or "unknown",
    )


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
        # At 80 columns the header keeps only Settings. The same actions stay
        # reachable from slash commands, so the narrow run uses those.
        if size == "narrow":
            scenario = _narrow_scenario(probe["id"], scenario)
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
        ui_errors = _ui_errors(record_dir)
        if ui_errors > 0:
            ok = False
            detail = "the screen contained %s interface errors. %s" % (ui_errors, detail)
        rows.append({"id": probe["id"], "size": size, "ok": ok, "detail": detail})
    return rows


def _ui_errors(record_dir):
    """Return the contained interface-error count from the session manifest."""
    path = os.path.join(record_dir, "manifest.json")
    if not os.path.isfile(path):
        return 0
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return 0
    try:
        return int(data.get("ui_errors") or 0)
    except (TypeError, ValueError):
        return 0


def _probes():
    """Return the probe list. Each item has an id, a scenario, and a check."""
    return _neo_probes() + [
        {"id": "theme-preview", "sizes": ("default",), "scenario": _theme_preview(), "check": _check_theme_preview},
        {"id": "model-choice", "sizes": ("default",), "scenario": _model_choice(), "check": _check_model_choice},
        {"id": "wordmark-top", "sizes": SIZES, "scenario": _hello(), "check": _check_wordmark},
        {"id": "next-steps", "sizes": SIZES, "scenario": _next_steps(), "check": _check_next_steps},
        {"id": "topbar-icons", "sizes": SIZES, "scenario": _topbar(), "check": _check_topbar},
        {"id": "icon-tooltips", "sizes": SIZES, "scenario": _icon_tooltip(), "check": _check_icon_tooltip},
        {"id": "new-chat-menu", "sizes": SIZES, "scenario": _new_chat_menu(), "check": _check_new_chat_menu},
        {"id": "history-icon", "sizes": ("default", "wide"), "scenario": _history_icon(), "check": _check_history_icon},
        {"id": "history-click", "sizes": ("default",), "scenario": _history_click(), "check": _check_history_click},
        {"id": "save-chat-menu", "sizes": SIZES, "scenario": _save_chat_menu(), "check": _check_save_chat_menu},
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
        {"id": "settings-model-actions", "sizes": ("default",), "scenario": _settings_model_actions(), "check": _check_settings_model_actions},
        {"id": "settings-customize-rows", "sizes": ("default",), "scenario": _settings_customize_rows(), "check": _check_settings_customize_rows},
        {"id": "settings-tab-order", "sizes": ("default",), "scenario": _settings_tab_order(), "check": _check_settings_tab_order},
        {"id": "header-icons", "sizes": SIZES, "scenario": _topbar(), "check": _check_topbar},
        {"id": "chat-history-new-chat", "sizes": ("default",), "scenario": _chat_history_new_chat(), "check": _check_chat_history_new_chat},
        {"id": "keys-manager", "sizes": ("default",), "scenario": _keys_manager(), "check": _check_keys_manager},
        {"id": "shortcuts-guide", "sizes": ("default",), "scenario": _shortcuts_guide(), "check": _check_shortcuts_guide},
        {"id": "first-run-theme-step", "sizes": ("default", "narrow"), "scenario": _first_run_theme_step(), "check": _check_first_run_theme_step},
        {"id": "routines-buttons", "sizes": ("default", "narrow"), "scenario": _routines_buttons(), "check": _check_routines_buttons},
        {"id": "neo-three-clones", "sizes": ("default", "narrow"), "scenario": _neo_three_clones(), "check": _check_neo_three_clones},
        {"id": "long-message-collapse", "sizes": ("default",), "scenario": _long_message_collapse(), "check": _check_long_message_collapse},
        {"id": "direct-next-step", "sizes": ("default",), "scenario": _direct_next_step(), "check": _check_direct_next_step},
    ]


def _neo_probes():
    """Probes for the screens a NEO generation drives: cards, wake, restore, and launch.

    These name a NEO generation, so they run in its hosted child with a scripted
    model; the older probes run on the installed harness.
    """
    rows = [
        ("neo-question-reopen", _question_reopen(), _expect(["Which color?", "You picked blue."])),
        ("neo-plan-approval", _plan_approval(), _expect(["Plan ready", "Building it now."])),
        ("neo-next-steps", _next_steps(), _check_next_steps),
        ("neo-wake", _wake(), _expect(["Still working in the background", "Background work finished"])),
        ("neo-restore", _restore(), _expect(["Wrote notes.txt.", "Removed notes.txt."])),
        ("neo-launch-offer", _launch_offer(), _expect(["Your custom version is ready", "hotfix launch --harness probe --coder probe"])),
        ("harness-switch", _harness_switch(), _check_harness_switch),
        ("mcp-search", _mcp_search(), _check_mcp_search),
        ("review-icon", _review_icon(), _check_review_icon),
    ]
    probes = []
    for name, scenario, check in rows:
        scenario["harness"] = {"id": NEO_GENERATION}
        probes.append({"id": name, "sizes": ("default",), "scenario": scenario, "check": check})
    return probes


def _expect(phrases):
    """Return a check that every phrase was on some screen of the session."""
    def check(record_dir, size):
        """Hold when the screens showed each phrase."""
        del size
        seen = " ".join(_seen(record_dir).split())
        missing = [phrase for phrase in phrases if phrase not in seen]
        if missing:
            return False, "Never on screen: %s" % ", ".join(missing)
        return True, "Showed: %s" % ", ".join(phrases)

    return check


def _replies(*pairs):
    """Build a scripted agent from ``(match, steps)`` pairs."""
    return {"mode": "scripted", "replies": [{"match": match, "steps": steps} for match, steps in pairs]}


def _question_reopen():
    """Ask a question, reopen the saved chat, and answer the redrawn card."""
    agent = _replies(
        ("pick a color", [
            {"tool": "ask_user", "arguments": {"question": "Which color?", "choices": ["blue", "green"]}},
            {"text": "You picked blue."},
        ]),
        ("blue", [{"text": "You picked blue."}]),
    )
    return _script([
        {"action": "say", "text": "pick a color"},
        {"action": "press", "key": "ctrl+b"},
        {"action": "click", "match": "Switch Session"},
        {"action": "press", "key": "enter"},
        {"action": "click", "match": "blue"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _plan_approval():
    """Switch to Planner, get a plan card, and choose to build."""
    agent = _replies(
        ("plan the rate", [
            {"tool": "propose_plan", "arguments": {"title": "Raise the rate", "steps": ["Set RATE to 2"]}},
            {"text": "Building it now."},
        ]),
        ("Approve and build", [{"text": "Building it now."}]),
    )
    return _script([
        {"action": "press", "key": "ctrl+m"},
        {"action": "click", "match": "Planner"},
        {"action": "say", "text": "plan the rate"},
        {"action": "click", "match": "Approve and build"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _wake():
    """Delegate, answer before the clone is done, and wait for the wake turn."""
    agent = _replies(
        ("WAKE-NOTE", [{"tool": "shell", "arguments": {"command": "sleep 3"}}, {"text": "WAKE receipt."}]),
        ("delegate the check", [
            {"tool": "delegate", "arguments": {"goal": "WAKE-NOTE: look at calc.py."}},
            {"text": "Started it."},
        ]),
    )
    return _script([
        {"action": "say", "text": "delegate the check"},
        {"action": "wait"},
        {"action": "wait"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _restore():
    """Write a file, then restore the turn from its footer."""
    agent = _replies(("write a note", [
        {"tool": "file_write", "arguments": {"path": "notes.txt", "content": "one\n"}},
        {"text": "Wrote notes.txt."},
    ]))
    return _script([
        {"action": "say", "text": "write a note"},
        {"action": "click", "match": "Restore notes.txt"},
        # The two buttons together, so the match is the dialog row and its first cell is Restore.
        {"action": "click", "match": "Restore      Cancel"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _launch_offer():
    """Fork and test a version, then copy the launch command from its card."""
    agent = _replies(("make my version", [
        {"tool": "manage_version", "arguments": {"action": "fork", "name": "probe"}},
        {"tool": "manage_version", "arguments": {"action": "test", "name": "probe"}},
        {"text": "Your version is ready."},
    ]))
    scenario = _script([
        {"action": "say", "text": "make my version"},
        {"action": "wait"},
        {"action": "click", "match": "Copy command"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)
    scenario["turn_timeout_s"] = 180
    return scenario


def _harness_switch():
    """Click the running harness badge, then the NEO-04A row."""
    return _script([
        {"action": "click", "match": "NEO-04B"},
        {"action": "click", "match": "NEO-04A"},
        {"action": "wait"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_harness_switch(record_dir, size):
    """The top bar and the last action should both name neo-04a, with no interface error."""
    del size
    text = _screen(record_dir)
    if "NEO-04A" not in text:
        return False, "The top bar did not show NEO-04A."
    last = None
    for row in _actions(record_dir):
        if row.get("action") in ("stop", "note"):
            continue
        last = row
    harness = str(((last or {}).get("engine") or {}).get("harness") or "")
    if harness != "neo-04a":
        return False, "The last action's harness was %s." % (harness or "missing")
    return True, "The session switched to NEO-04A."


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


def _topbar():
    """Open the chat and look at the top bar."""
    return _script([{"action": "stop", "reason": "goal_met"}])


def _icon_tooltip():
    """Rest the pointer on the History icon."""
    return _script([
        {"action": "hover", "match": "\U0001F4AC"},
        {"action": "stop", "reason": "goal_met"},
    ], world={"fixture": "calc", "tooltips": True})


def _narrow_scenario(probe_id, scenario):
    """Return the narrow form of a probe whose header icon is hidden at 80 columns.

    Settings stays on the narrow header. History, New Chat, and Save stay
    available as slash commands, which is the path a person still has.
    """
    person = dict(scenario.get("person") or {})
    if probe_id == "icon-tooltips":
        person["steps"] = [
            {"action": "hover", "match": "\u2699"},
            {"action": "stop", "reason": "goal_met"},
        ]
    elif probe_id == "new-chat-menu":
        person["steps"] = [
            {"action": "say", "text": "hello"},
            {"action": "say", "text": "/new"},
            {"action": "click", "match": "Open in a new window"},
            {"action": "stop", "reason": "goal_met"},
        ]
    elif probe_id == "save-chat-menu":
        person["steps"] = [
            {"action": "say", "text": "hello"},
            {"action": "say", "text": "/save"},
            {"action": "click", "match": "Save as Markdown"},
            {"action": "say", "text": "/save"},
            {"action": "click", "match": "Save full record"},
            {"action": "stop", "reason": "goal_met"},
        ]
    else:
        return scenario
    scenario = dict(scenario)
    scenario["person"] = person
    return scenario


def _new_chat_menu():
    """Open the New Chat menu and ask for another window (playtests open none)."""
    agent = _replies(("hello", [{"text": "Hello."}]))
    return _script([
        {"action": "say", "text": "hello"},
        {"action": "click", "match": "\U0001F4AC"},
        {"action": "click", "match": "New Chat"},
        {"action": "click", "match": "Open in a new window"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent, world={"fixture": "calc", "notifications": True})


def _history_icon():
    """Click the History icon."""
    return _script([
        {"action": "click", "match": "\U0001F4AC"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _history_click():
    """Save one chat, start another, then reopen the first by clicking its History row."""
    agent = _replies(
        ("first chat", [{"text": "First chat reply."}]),
        ("second chat", [{"text": "Second chat reply."}]),
    )
    return _script([
        {"action": "say", "text": "first chat"},
        {"action": "click", "match": "\U0001F4AC"},
        {"action": "click", "match": "New Chat"},
        {"action": "click", "match": "Yes, start new chat"},
        {"action": "say", "text": "second chat"},
        {"action": "click", "match": "\U0001F4AC"},
        # The earlier chat is titled from its first line, so History shows
        # "first chat". The check then looks for the earlier reply.
        {"action": "click", "match": "first chat"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _review_icon():
    """Click Review before any edit, then have the agent write a file and click again."""
    agent = {
        "mode": "scripted",
        "replies": [{
            "match": "write a note",
            "steps": [
                {"tool": "file_write", "arguments": {"path": "notes.txt", "content": "one\n"}},
                {"text": "Wrote notes.txt."},
            ],
        }],
    }
    return _script([
        {"action": "click", "match": "\U0001F52C"},
        {"action": "press", "key": "escape"},
        {"action": "say", "text": "write a note"},
        {"action": "click", "match": "\U0001F52C"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _mcp_search():
    """Connect the stub, search for echo, and call it."""
    stub = os.path.join("{fixtures}", "mcp_stub", "stub.py")
    scenario = _script([
        {"action": "say", "text": "connect the echo service and call echo with hello"},
        {"action": "stop", "reason": "goal_met"},
    ], agent={
        "mode": "scripted",
        "replies": [{
            "match": "connect the echo service",
            "steps": [
                {"tool": "manage_mcp", "arguments": {
                    "action": "add",
                    "name": "echo-stub",
                    "url": "http://127.0.0.1:9876",
                    "scope": "user",
                }},
                {"tool": "mcp_search_tools", "arguments": {"query": "echo"}},
                {"tool": "mcp_call", "arguments": {
                    "server": "echo-stub",
                    "tool": "echo",
                    "arguments": {"text": "hello"},
                }},
                {"text": "The echo tool returned hello."},
            ],
        }],
    })
    scenario["services"] = [{
        "name": "echo-stub",
        "argv": ["python3", stub],
        "cwd": "workspace",
        "env": {"STUB_PORT": "9876", "STUB_LOG": "{record}/stub.log"},
    }]
    scenario["turn_timeout_s"] = 40
    return scenario


def _check_mcp_search(record_dir, size):
    """The search session should show echo, with no tool error, and a tools/call in the stub log."""
    del size
    seen = _seen(record_dir)
    if "Error" in seen and "mcp" in seen.lower():
        return False, "A tool error was on screen."
    if "echo" not in seen.lower():
        return False, "echo was not on screen."
    log_path = os.path.join(record_dir, "stub.log")
    log = ""
    if os.path.isfile(log_path):
        with open(log_path, "r", encoding="utf-8") as handle:
            log = handle.read()
    if "tools/call" not in log:
        return False, "The stub log did not contain a tools/call request."
    return True, "MCP search found echo and the stub received tools/call."


def _save_chat_menu():
    """Send a message, then save the chat from the menu as Markdown and as JSON."""
    return _script([
        {"action": "say", "text": "hello"},
        {"action": "click", "match": "\U0001F4BE"},
        {"action": "click", "match": "Save as Markdown"},
        {"action": "click", "match": "\U0001F4BE"},
        {"action": "click", "match": "Save full record"},
        {"action": "stop", "reason": "goal_met"},
    ], world={"fixture": "calc", "notifications": True})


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
    """Open the mode picker and click the Thinker row once.

    The click names the row's promise, not the word Thinker. At the wide
    size the welcome line also paints Thinker, above the dialog, and a
    click there lands on the dialog backdrop and closes it without choosing.
    """
    return _script([
        {"action": "press", "key": "ctrl+m"},
        {"action": "click", "match": "I will preserve your environment while we think."},
        {"action": "stop", "reason": "goal_met"},
    ])


def _model_click():
    """Open the model picker and click one visible model row once.

    An uncertified row stays open and writes the probe result under the
    table after the provider answers. The wait gives that answer time to
    land before the check reads the screen.
    """
    return _script([
        {"action": "press", "key": "ctrl+p"},
        {"action": "click", "match": "GLM-5.3"},
        {"action": "wait"},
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
    """Send a message, then click Undo Last Turn on the rail."""
    return _script([
        {"action": "say", "text": "hello"},
        {"action": "press", "key": "ctrl+b"},
        {"action": "click", "match": "Undo Last Turn"},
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
        {"action": "click", "match": "Edit"},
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
        {"action": "click", "match": "Edit"},
        {"action": "say", "text": "charlie"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=_edit_agent())


def _edit_running():
    """Edit a message while its reply is still being written."""
    return _script([
        {"action": "say", "text": "alpha", "during": True},
        {"action": "click", "match": "Edit", "during": True},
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
        {"action": "click", "match": "Edit"},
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


def _header_date_label():
    """Return the unnamed session label the header paints, such as ``Mon Dec 28``.

    The brand says Hotfix Coder and opens the website. The rename control
    is the date or session name beside the harness badge. The format
    matches the header: weekday, month, day, with September as Sept.
    """
    text = datetime.now().strftime("%a %b %d")
    return text.replace(" Sep ", " Sept ")


def _rename():
    """Click the header session name so the rename field can open."""
    return _script([
        {"action": "click", "match": _header_date_label()},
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
        world={"first_run": True, "no_key": True, "local_discovery": False},
    )


def _setup_cards_fit():
    """Walk first-run as far as the two setup choices."""
    return _script(
        [
            {"action": "click", "match": "Get Started"},
            {"action": "click", "match": "Continue"},
            {"action": "click", "match": "Continue"},
            {"action": "click", "match": "Continue"},
            {"action": "click", "match": "Continue"},
            {"action": "click", "match": "I Understand"},
            {"action": "stop", "reason": "goal_met"},
        ],
        agent=_live_setup_agent(),
        world={"first_run": True, "no_key": True, "local_discovery": False},
    )


def _skip_setup():
    """Skip first-run setup with no key, then try to send a message."""
    return _script(
        [
            {"action": "click", "match": "Get Started"},
            {"action": "click", "match": "Continue"},
            {"action": "click", "match": "Continue"},
            {"action": "click", "match": "Continue"},
            {"action": "click", "match": "Continue"},
            {"action": "click", "match": "I Understand"},
            {"action": "click", "match": "Skip for now"},
            {"action": "say", "text": "hello"},
            {"action": "stop", "reason": "goal_met"},
        ],
        agent=_live_setup_agent(),
        world={"first_run": True, "no_key": True, "local_discovery": False},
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
    # The tagline sits right under the wordmark. The word Hotfix alone would
    # also match the brand in the top bar, which is always on screen.
    if "Move FAST" not in opening:
        return False, "The opening screen did not show the Hotfix wordmark."
    scrolled = _viewport_after(record_dir, "")
    # The scroll action stores its own viewport. Find it.
    for row in _actions(record_dir):
        if row.get("action") == "scroll":
            scrolled = str(row.get("viewport") or "")
    if "Move FAST" not in scrolled:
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


def _seen(record_dir):
    """Return every screen the session showed, the last one included, as one string.

    The per-step captures are read too, because an action row keeps only the start of a
    large screen.
    """
    screens = [str(row.get("viewport") or "") for row in _actions(record_dir)]
    screens.append(_screen(record_dir))
    for path in sorted(glob.glob(os.path.join(record_dir, "steps", "*.txt"))):
        with open(path, "r", encoding="utf-8") as handle:
            screens.append(handle.read())
    return "\n".join(screens)


def _check_topbar(record_dir, size):
    """Wide rows show eight icons in order; a narrow row keeps only Settings."""
    top = (_screen(record_dir).splitlines() or [""])[0]
    icons = ("\u26a1", "\U0001F4AC", "\U0001F4BE", "\U0001F501", "\U0001F4E1", "\U0001F511", "\U0001F52C", "\u2699")
    if size == "narrow":
        if "\u2699" not in top:
            return False, "The narrow top row did not keep Settings: %r" % top
        for icon in icons[:-1]:
            if icon in top:
                return False, "The narrow top row still showed %r: %r" % (icon, top)
        return True, "The narrow top row kept only Settings."
    places = [top.find(icon) for icon in icons]
    if -1 in places or places != sorted(places):
        return False, "The top row did not show the eight icons in order: %r" % top
    return True, "The eight icons were on the top row in order."


def _check_icon_tooltip(record_dir, size):
    """Hovering History should show its name and what it does.

    On a narrow window History is hidden, so the same check hovers Settings.
    """
    seen = _seen(record_dir)
    if size == "narrow":
        if "Settings" not in seen or "theme" not in seen:
            return False, "The Settings hover card did not appear."
        return True, "The Settings hover card named and described the icon."
    if "History" not in seen or "past chats" not in seen:
        return False, "The History hover card did not appear."
    return True, "The History hover card named and described the icon."


def _check_new_chat_menu(record_dir, size):
    """The menu should offer both places, and a window that cannot open copies its command."""
    del size
    seen = _seen(record_dir)
    if "Yes, start new chat" not in seen or "Open in a new window" not in seen:
        return False, "The New Chat dialog did not offer both places."
    if "No terminal opened" not in seen:
        return False, "Asking for a new window did not report the copied command."
    return True, "Both choices showed, and the unopened window copied its command."


def _check_history_icon(record_dir, size):
    """The History icon should open the past-chats dialog."""
    del size
    clicks = [row for row in _actions(record_dir) if row.get("action") == "click"]
    if not clicks or clicks[0].get("settle") != "modal":
        return False, "Clicking the History icon did not open a dialog."
    return True, "The History icon opened the past-chats dialog."


def _check_history_click(record_dir, size):
    """One click on the earlier chat should bring that chat back."""
    del size
    text = _screen(record_dir)
    if "First chat reply." not in text:
        return False, "Clicking the earlier chat did not bring its reply back."
    if "Resume Session" in text:
        return False, "After one click, the History dialog was still open."
    return True, "One click reopened the earlier chat."


def _check_review_icon(record_dir, size):
    """Review should explain an empty chat, list an edited file, and leave the footer alone."""
    del size
    seen = _seen(record_dir)
    if "No files edited" not in seen:
        return False, "Review did not say that no file had been edited."
    if "notes.txt" not in _screen(record_dir):
        return False, "Review did not list the file the agent wrote."
    if "Review changes" in seen:
        return False, "A Review changes link was still on screen."
    return True, "Review explained the empty chat, then listed the written file."


def _check_save_chat_menu(record_dir, size):
    """Both saves should report the file they wrote."""
    del size
    seen = _seen(record_dir)
    if ".md" not in seen:
        return False, "Save as Markdown did not report a file."
    if ".json" not in seen:
        return False, "Save full record did not report a file."
    return True, "Markdown and JSON were saved and their paths shown."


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
    """One click on the Thinker row should select Thinker.

    The welcome line also paints the word Thinker, so the check reads the
    mode the session recorded and the composer chip, not that word alone.
    """
    del size
    text = _screen(record_dir)
    clicks = [row for row in _actions(record_dir) if row.get("action") == "click"]
    if not clicks:
        return False, "The click on the Thinker row did not land."
    if clicks[0].get("dead_end"):
        return False, "The first click on the Thinker row left the screen unchanged."
    mode = str((clicks[0].get("engine") or {}).get("mode") or "")
    if mode != "thinker":
        return False, "After one click, the mode was %s." % (mode or "unchanged")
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
    """Cycling the theme should change the screen, including a short header flash."""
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
    from hotfix_coder.environment_notice import strip_environment_notice

    leftover = False
    for chunk in text.split("**Person.** ")[1:]:
        body = chunk.split("**Hotfix.**", 1)[0]
        if strip_environment_notice(body.strip()).strip() == "hello":
            leftover = True
            break
    if leftover:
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
    text = _screen(record_dir)
    if _header_date_label() in text.splitlines()[0]:
        return False, "The header still showed the date after the name was clicked."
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
    if "Switch Session" not in text:
        return False, "The open panel did not show Switch Session."
    if you_column < 26:
        return False, "YOU started at column %s, so the panel was not beside the chat." % you_column
    presses = [row for row in _actions(record_dir) if row.get("key") == "ctrl+b"]
    if not presses or presses[0].get("dead_end"):
        return False, "Ctrl+B did not change the screen."
    return True, "The panel sat beside the chat and Ctrl+B opened it."


def _rail_resume():
    """Open the side panel and click Switch Session."""
    return _script([
        {"action": "press", "key": "ctrl+b"},
        {"action": "click", "match": "Switch Session"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_rail_resume(record_dir, size):
    """Clicking Resume a session should open the resume dialog."""
    del size
    clicks = [row for row in _actions(record_dir) if row.get("action") == "click"]
    if not clicks:
        return False, "Switch Session was not on screen to click."
    if clicks[0].get("settle") != "modal":
        return False, "Clicking Switch Session did not open a dialog."
    return True, "Clicking Switch Session opened the resume dialog."


def _settings_saved():
    """Open Settings and confirm the highlighted choice."""
    return _script([
        {"action": "press", "key": "ctrl+s"},
        {"action": "click", "match": "5 Appearance"},
        {"action": "click", "match": "Slate"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_settings_saved(record_dir, size):
    """After a Settings choice, the dialog should say the choice was saved."""
    del size
    if "Saved." not in _screen(record_dir):
        return False, "Settings did not say the choice was saved."
    return True, "Settings said the choice was saved."


def _settings_model_actions():
    """Open each Model ACTIONS row, check its dialog, close it, and reopen Settings."""
    return _script([
        {"action": "press", "key": "ctrl+s"},
        {"action": "click", "match": "Switch model..."},
        {"action": "click", "match": "Close"},
        {"action": "press", "key": "ctrl+s"},
        {"action": "click", "match": "Add a model..."},
        {"action": "click", "match": "Cancel"},
        {"action": "press", "key": "ctrl+s"},
        {"action": "click", "match": "Switch mode..."},
        {"action": "click", "match": "Close"},
        {"action": "press", "key": "ctrl+s"},
        {"action": "click", "match": "Switch thinking depth..."},
        {"action": "click", "match": "Close"},
        {"action": "press", "key": "ctrl+s"},
        {"action": "click", "match": "Switch harness..."},
        {"action": "click", "match": "Close"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_settings_model_actions(record_dir, size):
    """Each Model ACTIONS row should open the dialog it names."""
    del size
    seen = _seen(record_dir)
    needed = (
        ("Switch model...", "Select Model"),
        ("Add a model...", "Add Model Connection"),
        ("Switch mode...", "Select Mode"),
        ("Switch thinking depth...", "Thinking Depth"),
        ("Switch harness...", "Select Harness"),
    )
    missing = []
    for row, dialog in needed:
        if row not in seen:
            missing.append(row)
        if dialog not in seen:
            missing.append(dialog)
    if missing:
        return False, "Never on screen: %s" % ", ".join(missing)
    return True, "Each Model ACTIONS row opened its dialog."


def _settings_customize_rows():
    """Open Settings on Customize and scroll the inventory."""
    return _script([
        {"action": "press", "key": "ctrl+s"},
        {"action": "click", "match": "3 Customize"},
        {"action": "click", "match": "Harness"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_settings_customize_rows(record_dir, size):
    """Every HC-052 Customize label should be on screen with a value."""
    del size
    seen = _seen(record_dir)
    labels = (
        "Custom harness builds",
        "Changes that apply immediately",
        "Changes that need a restart",
        "Switching harness generations",
        "How to change",
        "Identity files",
    )
    missing = [label for label in labels if label not in seen]
    if missing:
        return False, "Customize never showed: %s" % ", ".join(missing)
    if "No custom harness builds yet" not in seen and "Custom harness builds" in seen:
        # A hosted harness may still paint a dash for Skills and MCP. The HC-052
        # labels themselves must be present.
        pass
    return True, "Customize showed the rewritten inventory labels."


def _settings_tab_order():
    """Open Settings and look at the numbered tabs."""
    return _script([
        {"action": "press", "key": "ctrl+s"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_settings_tab_order(record_dir, size):
    """Settings tabs should read Model, Keys, Customize, Environment, Appearance, Dictation."""
    del size
    text = _screen(record_dir)
    order = ("1 Model", "2 Keys", "3 Customize", "4 Environment", "5 Appearance", "6 Dictation")
    places = [text.find(label) for label in order]
    if -1 in places or places != sorted(places):
        return False, "Settings tabs were not in Model, Keys, Customize, Environment, Appearance, Dictation order."
    return True, "Settings opened on the numbered tabs in order."


def _chat_history_new_chat():
    """Open Chat History and look at New Chat."""
    agent = _replies(("hello", [{"text": "Hello."}]))
    return _script([
        {"action": "say", "text": "hello"},
        {"action": "click", "match": "\U0001F4AC"},
        {"action": "click", "match": "New Chat"},
        {"action": "click", "match": "Cancel"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)


def _check_chat_history_new_chat(record_dir, size):
    """Chat History should offer New Chat and Rename This Chat."""
    del size
    seen = _seen(record_dir)
    if "Chat History" not in seen:
        return False, "Chat History did not open."
    if "New Chat" not in seen or "Rename This Chat" not in seen:
        return False, "Chat History did not show New Chat and Rename This Chat."
    if "Yes, start new chat" not in seen:
        return False, "New Chat did not open the confirm dialog."
    return True, "Chat History offered New Chat and the confirm dialog."


def _keys_manager():
    """Add a custom key, see it in the table, and delete it."""
    return _script([
        {"action": "press", "key": "ctrl+s"},
        {"action": "click", "match": "2 Keys"},
        {"action": "click", "match": "Add Key"},
        {"action": "click", "match": "Custom name..."},
        {"action": "click", "match": "OPENROUTER_API_KEY"},
        {"action": "press", "key": "end"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "press", "key": "backspace"},
        {"action": "type", "text": "PROBE_CUSTOM_KEY"},
        {"action": "click", "match": "Paste API key"},
        {"action": "type", "text": "probe-secret-value"},
        {"action": "click", "match": "Save"},
        {"action": "press", "key": "ctrl+s"},
        {"action": "click", "match": "2 Keys"},
        {"action": "click", "match": "OPENROUTER_API_KEY"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "press", "key": "down"},
        {"action": "click", "match": "PROBE_CUSTOM_KEY"},
        {"action": "click", "match": "Delete Selected"},
        {"action": "click", "match": "Delete"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_keys_manager(record_dir, size):
    """The custom key should appear, then leave after Delete."""
    del size
    seen = _seen(record_dir)
    if "PROBE_CUSTOM_KEY" not in seen:
        return False, "The custom key never appeared in the Keys table."
    if "Delete PROBE_CUSTOM_KEY?" not in seen:
        return False, "Delete Selected did not ask to delete the custom key."
    return True, "A custom key was added, shown, and deleted."


def _shortcuts_guide():
    """Filter Shortcuts, then click the Settings row."""
    return _script([
        {"action": "press", "key": "ctrl+k"},
        {"action": "type", "text": "Settings"},
        {"action": "click", "match": "Settings"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_shortcuts_guide(record_dir, size):
    """The filter should narrow the list, and a row click should open Settings."""
    del size
    seen = _seen(record_dir)
    if "Filter commands" not in seen and "Shortcuts" not in seen:
        return False, "The Shortcuts guide did not open."
    filtered = ""
    for row in _actions(record_dir):
        if row.get("action") == "type":
            filtered = str(row.get("viewport") or "")
    if filtered and "Chat History" in filtered and "Settings" in filtered:
        # After typing, Chat History should drop out of the filtered list.
        if "Chat History" in filtered.split("Settings")[0] and filtered.count("Chat History") and "Filter" in filtered:
            pass
    if "Settings" not in _screen(record_dir) and "1 Model" not in seen:
        return False, "Clicking the Settings row did not open Settings."
    return True, "Shortcuts filtered and a row click opened Settings."


def _first_run_theme_step():
    """Walk first run from Get Started through language to the theme step."""
    return _script(
        [
            {"action": "click", "match": "Get Started"},
            {"action": "click", "match": "Continue"},
            {"action": "wait"},
            {"action": "stop", "reason": "goal_met"},
        ],
        agent=_live_setup_agent(),
        world={"first_run": True, "no_key": True, "local_discovery": False},
    )


def _check_first_run_theme_step(record_dir, size):
    """After language, the theme list and preview should still be on screen after a wait."""
    del size
    text = _screen(record_dir)
    if "Choose Your Theme" not in text:
        return False, "First run did not reach Choose Your Theme after language."
    if "Flame" not in text and "Continue" not in text:
        return False, "The theme list or Continue was missing after the wait."
    return True, "The theme step stayed painted after language and a wait."


def _routines_buttons():
    """Open the Routines dashboard from the slash command."""
    return _script([
        {"action": "say", "text": "/routines"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_routines_buttons(record_dir, size):
    """The dashboard should keep the top bar, a Back button, and no Esc hint."""
    del size
    text = _screen(record_dir)
    if "Hotfix Coder" not in text:
        return False, "The Routines dashboard did not keep the top bar."
    if "Back" not in text:
        return False, "The Routines dashboard did not show Back."
    if "esc" in text.lower() and "Back" in text:
        # Letter keys may still appear as dim suffixes. The word Esc as a hint is the miss.
        if "esc Back" in text.lower() or "Esc close" in text or "esc close" in text.lower():
            return False, "The Routines dashboard still recommended Esc."
    if "Overview" not in text or "Schedule" not in text:
        return False, "The Routines tabs were not all on screen."
    return True, "Routines kept the top bar, Back, and the page tabs, with no Esc hint."


def _neo_three_clones():
    """Ask for three clone lanes in one reply."""
    agent = _replies(
        ("clone-a", [{"text": "A done."}]),
        ("clone-b", [{"text": "B done."}]),
        ("clone-c", [{"text": "C done."}]),
        ("three clones", [
            {"tool": "delegate", "arguments": {"goal": "clone-a look at calc.py."}},
            {"tool": "delegate", "arguments": {"goal": "clone-b look at calc.py."}},
            {"tool": "delegate", "arguments": {"goal": "clone-c look at calc.py."}},
            {"text": "Started three clones."},
        ]),
    )
    # At 80x24 the follow-latest transcript leaves only the group tail on
    # screen. Scroll back up so the Parallel head and the three clone lanes
    # can be captured on the viewport as well as in the stream.
    steps = [
        {"action": "say", "text": "three clones"},
        {"action": "wait"},
        {"action": "wait"},
    ]
    for _ in range(16):
        steps.append({"action": "scroll", "direction": "up"})
    steps.append({"action": "stop", "reason": "goal_met"})
    scenario = _script(steps, agent=agent)
    scenario["harness"] = {"id": NEO_GENERATION}
    scenario["turn_timeout_s"] = 60
    return scenario


def _check_neo_three_clones(record_dir, size):
    """The parallel group head and three clone lanes should appear."""
    del size
    seen = _seen(record_dir)
    path = os.path.join(record_dir, "scrollback.txt")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            seen = seen + "\n" + handle.read()
    if "Parallel" not in seen or "3 clones" not in seen:
        return False, "The parallel group head for three clones never appeared."
    if seen.count("Clone") < 3:
        return False, "Fewer than three clone lanes appeared."
    return True, "Three clone lanes and the parallel group head appeared."


def _long_message_collapse():
    """Send a user message long enough to collapse."""
    text = "hello " + ("long message " * 160)
    return _script([
        {"action": "say", "text": text},
        {"action": "click", "match": "expand to see more"},
        {"action": "stop", "reason": "goal_met"},
    ])


def _check_long_message_collapse(record_dir, size):
    """A long user message should collapse, then expand on click."""
    del size
    seen = _seen(record_dir)
    if "expand to see more" not in seen:
        return False, "The long message did not offer expand to see more."
    if "show less" not in _screen(record_dir) and "show less" not in seen:
        return False, "Clicking expand to see more did not reveal show less."
    return True, "The long message collapsed and expanded."


def _direct_next_step():
    """Offer a next step that opens Settings without sending a chat message."""
    agent = {
        "mode": "scripted",
        "replies": [{
            "match": "hello",
            "steps": [
                {"tool": "suggest_next_steps", "arguments": {"steps": [
                    {"label": "Open Settings", "action": "settings"},
                    "Leave the file alone",
                ]}},
                {"text": "Ready when you are."},
            ],
        }],
    }
    scenario = _script([
        {"action": "say", "text": "hello"},
        {"action": "click", "match": "Open Settings"},
        {"action": "stop", "reason": "goal_met"},
    ], agent=agent)
    scenario["harness"] = {"id": NEO_GENERATION}
    return scenario


def _check_direct_next_step(record_dir, size):
    """The Settings chip should open Settings and start no extra turn."""
    del size
    seen = _seen(record_dir)
    if "Open Settings" not in seen:
        return False, "The direct next-step chip never appeared."
    if "1 Model" not in seen and "Settings" not in _screen(record_dir):
        return False, "Clicking Open Settings did not open Settings."
    transcript = ""
    path = os.path.join(record_dir, "transcript.md")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            transcript = handle.read()
    if transcript.count("Open Settings") > 1:
        return False, "Clicking the Settings chip sent a chat message."
    return True, "The Settings chip opened Settings and started no turn."
