"""Turn a saved playtest record back into a script scenario.

The product actions become script steps. Notes are dropped. A scripted
replay rebuilds the agent from the transcript, so it needs no model and
no Docker.
"""

import json
import os

from hotfix_coder.environment_notice import strip_environment_notice


PRODUCT_ACTIONS = (
    "type",
    "send",
    "say",
    "click",
    "press",
    "scroll",
    "hover",
    "wait",
    "paste_key",
)


def scenario_from_record(record_dir, scripted=False):
    """Return a script scenario rebuilt from ``record_dir``.

    ``person.policy`` is ``script``. Each product action becomes a step.
    A click keeps its ``match`` and drops the cell, so the replay finds
    the words again. ``paste_key`` is kept. The last step is ``stop``.
    With ``scripted=True`` the live agent is replaced by replies built
    from ``transcript.md``, and ``world.kind`` becomes ``host``.
    """
    scenario = _read_json(os.path.join(record_dir, "scenario.json"))
    if not scenario:
        scenario = {"id": os.path.basename(os.path.abspath(record_dir)), "world": {"kind": "host"}}
    rebuilt = dict(scenario)
    rebuilt["person"] = {
        "policy": "script",
        "steps": _steps_from_actions(record_dir),
    }
    if scripted:
        rebuilt["agent"] = _scripted_agent_from_transcript(record_dir)
        world = dict(rebuilt.get("world") or {})
        world["kind"] = "host"
        rebuilt["world"] = world
    return rebuilt


def _steps_from_actions(record_dir):
    """Turn saved product actions into script steps, then stop."""
    steps = []
    for row in _actions(record_dir):
        kind = str(row.get("action") or "")
        if kind not in PRODUCT_ACTIONS:
            continue
        step = {"action": kind}
        if kind in ("type", "say"):
            step["text"] = str(row.get("text") or "")
        elif kind == "click" or kind == "hover":
            step["match"] = str(row.get("match") or row.get("text") or "")
        elif kind == "press":
            step["key"] = str(row.get("key") or "")
        elif kind == "scroll":
            step["direction"] = str(row.get("direction") or "down")
        steps.append(step)
    steps.append({"action": "stop", "reason": "goal_met"})
    return steps


def _scripted_agent_from_transcript(record_dir):
    """Build a scripted agent with one reply per person message."""
    turns = _transcript_turns(os.path.join(record_dir, "transcript.md"))
    replies = []
    pending = None
    for turn in turns:
        if turn["role"] == "user":
            spoken = strip_environment_notice(turn["text"]).strip()
            pending = spoken[:40]
            continue
        if turn["role"] == "agent" and pending is not None:
            replies.append({
                "match": pending,
                "steps": [{"text": turn["text"]}],
            })
            pending = None
    return {"mode": "scripted", "replies": replies}


def _transcript_turns(path):
    """Parse ``transcript.md`` into ``[{"role", "text"}]``."""
    text = _read(path)
    turns = []
    current = None
    for line in text.splitlines():
        if line.startswith("**Person.** "):
            if current is not None:
                turns.append(current)
            current = {"role": "user", "text": line[len("**Person.** "):]}
            continue
        if line.startswith("**Hotfix.** "):
            if current is not None:
                turns.append(current)
            current = {"role": "agent", "text": line[len("**Hotfix.** "):]}
            continue
        if current is not None:
            current["text"] = current["text"] + "\n" + line
    if current is not None:
        turns.append(current)
    return turns


def _actions(record_dir):
    """Read actions.jsonl as a list of dicts."""
    path = os.path.join(record_dir, "actions.jsonl")
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _read_json(path):
    """Read a JSON object, or return an empty dict."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict):
        return data
    return {}


def _read(path):
    """Read a text file, or return an empty string."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""
