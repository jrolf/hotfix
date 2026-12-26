"""Walk the Neo V7 surface with a scripted person and no model.

A tour opens the real screen at each requested size, takes one scripted
path across the coverage map, and saves the viewport as text. It reports
mechanical findings only: a click that changed nothing, a dialog that
Escape did not close, and a contained interface error. It does not grade
the session.
"""

import os

from hotfix_coder.playtest.coverage import write_coverage
from hotfix_coder.playtest.screen import SIZES
from hotfix_coder.playtest.session import run_scenario
from hotfix_coder.playtest.world import PlaytestError, default_cache_dir, default_vault_dir, playtests_dir


# One script that touches the composer, a mode key, settings, and escape.
# The agent is scripted and answers the one message the script sends.
TOUR_STEPS = [
    {"action": "press", "key": "ctrl+m", "why": "Open the mode picker."},
    {"action": "press", "key": "escape", "why": "Close the mode picker."},
    {"action": "press", "key": "ctrl+s", "why": "Open settings."},
    {"action": "press", "key": "escape", "why": "Close settings."},
    {"action": "press", "key": "ctrl+k", "why": "Open shortcuts."},
    {"action": "press", "key": "escape", "why": "Close shortcuts."},
    {"action": "say", "text": "Say hello in one sentence.", "why": "Send one message."},
    {"action": "stop", "reason": "goal_met", "why": "The tour finished its stops."},
]


def run_tour(sizes=None, cache_dir="", vault_dir="", harness_id=""):
    """Run the tour at each size and return the findings path.

    ``sizes`` is a list of size names. The default is all three. Each size
    is its own host session. The coverage report is written beside the
    debriefs.
    """
    names = list(sizes or ("narrow", "default", "wide"))
    cache = cache_dir or default_cache_dir()
    vault = vault_dir or default_vault_dir()
    batch = "tour"
    findings = []
    records = []
    for name in names:
        if name not in SIZES:
            raise PlaytestError("Unknown tour size %r." % name)
        scenario = _tour_scenario(name, harness_id)
        shot_dir = os.path.join(cache, batch, scenario["id"])
        os.makedirs(shot_dir, exist_ok=True)
        scenario["world"]["screenshot"] = os.path.join(shot_dir, "tour-%s.svg" % name)
        scenario_path = os.path.join(playtests_dir(), "generated", "tour-%s.json" % name)
        os.makedirs(os.path.dirname(scenario_path), exist_ok=True)
        _write_json(scenario_path, scenario)
        try:
            run_scenario(
                scenario_path,
                cache_dir=cache,
                vault_dir=vault,
                batch_id=batch,
                scenario=scenario,
            )
        except PlaytestError as exc:
            findings.append("%s: the tour session failed: %s" % (name, exc))
            continue
        record_dir = os.path.join(cache, batch, scenario["id"])
        record = _load_record(record_dir)
        records.append(record)
        findings.extend(_mechanical(name, record))
        _save_tour_screen(record_dir, name, record)
    batch_dir = os.path.join(vault, "debriefs", batch)
    write_coverage(batch_dir, records, vault)
    path = os.path.join(batch_dir, "tour-findings.md")
    lines = ["# Tour findings", ""]
    if not findings:
        lines.append("No mechanical finding. Every scripted stop changed the screen or closed on Escape.")
    for line in findings:
        lines.append("- %s" % line)
    os.makedirs(batch_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines).rstrip() + "\n")
    return path


def _tour_scenario(size_name, harness_id):
    """Return one host scenario for a tour at ``size_name``."""
    scenario = {
        "id": "tour-%s" % size_name,
        "tags": ["tour"],
        "brief": "Walk the Neo V7 screen at the %s size" % size_name,
        "turn_timeout_s": 30,
        "world": {
            "kind": "host",
            "fixture": "calc",
            "size": size_name,
            "screenshot": "",
        },
        "agent": {
            "mode": "scripted",
            "replies": [{
                "match": "Say hello",
                "steps": [{"text": "Hello. The workspace has calc.py."}],
            }],
        },
        "person": {"policy": "script", "steps": list(TOUR_STEPS)},
        "probes": [],
    }
    if harness_id:
        scenario["harness"] = {"id": harness_id}
    return scenario


def _mechanical(size_name, record):
    """Return mechanical findings for one tour record."""
    findings = []
    for action in record.get("actions") or []:
        if action.get("dead_end") and action.get("action") in ("click", "press"):
            findings.append(
                "%s: %s %s changed nothing on screen."
                % (size_name, action.get("action"), action.get("key") or action.get("match") or "")
            )
    if int(record.get("ui_errors") or 0) > 0:
        findings.append("%s: the screen contained %s interface errors." % (size_name, record.get("ui_errors")))
    # The tour presses Escape after each dialog. The Escape action's own
    # settle is the evidence: idle means the dialog closed.
    for action in record.get("actions") or []:
        if action.get("key") == "escape" and action.get("settle") == "modal":
            findings.append("%s: Escape did not close the dialog." % size_name)
    return findings


def _save_tour_screen(record_dir, size_name, record):
    """Write the final viewport text beside the record."""
    path = os.path.join(record_dir, "tour-%s.txt" % size_name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(record.get("screen") or ""))
        handle.write("\n")


def _load_record(record_dir):
    """Rebuild the pieces of a record the coverage and findings readers need."""
    import json

    record = {"actions": [], "screen": "", "opening_screen": "", "surface": "", "ui_errors": 0, "generation_id": ""}
    actions_path = os.path.join(record_dir, "actions.jsonl")
    if os.path.isfile(actions_path):
        with open(actions_path, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    record["actions"].append(json.loads(line))
    screen_path = os.path.join(record_dir, "screen.txt")
    if os.path.isfile(screen_path):
        with open(screen_path, "r", encoding="utf-8") as handle:
            record["screen"] = handle.read()
    manifest = os.path.join(record_dir, "manifest.json")
    if os.path.isfile(manifest):
        with open(manifest, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        record["surface"] = data.get("surface") or ""
        record["ui_errors"] = data.get("ui_errors") or 0
        record["generation_id"] = data.get("generation_id") or ""
        record["engine"] = data.get("engine") or {}
    return record


def _write_json(path, document):
    """Write one JSON document."""
    import json

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2)
        handle.write("\n")
