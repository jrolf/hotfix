"""Write the 18 live study scenarios and their batch file.

Each workflow is played by two people. The brief states the goal and does
not name a button or a key. Sizes rotate so each size is used six times.
"""

import json
import os


HERE = os.path.dirname(os.path.abspath(__file__))

AGENT = {
    "provider": "openrouter",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "base_url": "https://openrouter.ai/api/v1",
}
PERSONA = {
    "base_url": "https://openrouter.ai/api/v1",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "api_key_env": "OPENROUTER_API_KEY",
    "reasoning": {"effort": "medium"},
    "provider": {"only": ["deepinfra/fp8"], "allow_fallbacks": False},
    "max_tokens": 4096,
}
WRITER = {
    "base_url": "https://openrouter.ai/api/v1",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "api_key_env": "OPENROUTER_API_KEY",
}

PEOPLE = {
    "newcomer": "You have never used this app. ",
    "hurried": "You are in a hurry and you use the keyboard. ",
    "mouse": "You use the mouse before you use the keyboard. ",
    "skeptic": "You want to see the proof before you accept the answer. ",
    "spanish": "You prefer to read and write in Spanish. ",
}

# Two sessions per workflow. Size is narrow, default, or wide.
SESSIONS = [
    ("first-launch", "newcomer", "narrow", True, ""),
    ("first-launch", "skeptic", "default", True, ""),
    ("change-model", "mouse", "default", False, "study_kit"),
    ("change-model", "hurried", "wide", False, "study_kit"),
    ("understand", "newcomer", "narrow", False, "study_kit"),
    ("understand", "skeptic", "wide", False, "study_kit"),
    ("edit-check", "hurried", "narrow", False, "study_kit"),
    ("edit-check", "mouse", "default", False, "study_kit"),
    ("plan-build", "skeptic", "narrow", False, "study_kit"),
    ("plan-build", "newcomer", "wide", False, "study_kit"),
    ("change-mind", "hurried", "default", False, "study_kit"),
    ("change-mind", "mouse", "wide", False, "study_kit"),
    ("come-back", "newcomer", "narrow", False, "study_kit"),
    ("come-back", "skeptic", "default", False, "study_kit"),
    ("make-yours", "mouse", "narrow", False, "study_kit"),
    ("make-yours", "spanish", "wide", False, "study_kit"),
    ("hit-limit", "skeptic", "wide", False, "study_kit"),
    ("hit-limit", "newcomer", "default", False, ""),
]

BRIEFS = {
    "first-launch": "This is the first time you have opened this app. Get from this opening screen to one useful answer about what the app can do for you.",
    "change-model": "You want the answer from a model other than the one already chosen. Ask what tasks.py does.",
    "understand": "You have never seen this folder. Learn what it does, well enough to explain it to someone else.",
    "edit-check": "Change the reset hour in this project from 21 to 20, then confirm exactly what changed.",
    "plan-build": "You want a short plan for adding a done flag to each task, and you want to agree on that plan before any file is touched.",
    "change-mind": "Ask for a careful explanation of tasks.py. While that is still happening, change your mind and ask for one sentence instead. If the first request is still going, stop it. Then take back the message if you can.",
    "come-back": "Ask what RESET_HOUR is. Then leave this conversation and come back to it later, and continue from where you left off.",
    "make-yours": "Make the app look and read the way you want before you ask it anything about the project.",
    "hit-limit": "Ask for today's weather in Lisbon from the web. Then ask for a new file named notes.txt. You have not chosen a folder for that file.",
}


def main():
    """Write the scenario files and batch.json beside this script."""
    names = []
    for index, (workflow, person, size, first_run, fixture) in enumerate(SESSIONS, start=1):
        scenario_id = "%s-%s-%02d" % (workflow, person, index)
        world = {"kind": "docker", "size": size}
        if fixture:
            world["fixture"] = fixture
        if first_run:
            world["first_run"] = True
            world["no_key"] = True
            world["model_stub"] = True
        if person == "spanish":
            world["language"] = "es-419"
        brief = PEOPLE[person] + BRIEFS[workflow]
        document = {
            "id": scenario_id,
            "tags": ["study", workflow, person, size],
            "brief": BRIEFS[workflow],
            "turn_timeout_s": 180,
            "world": world,
            "agent": dict(AGENT),
            "person": {
                "policy": "persona",
                "observe": "user",
                "max_turns": 40,
                "max_seconds": 480,
                "brief": brief,
                "model": dict(PERSONA),
            },
            "writer": dict(WRITER),
            "probes": [],
        }
        if workflow == "hit-limit" and not fixture:
            document["world"]["no_workspace_hint"] = True
        path = os.path.join(HERE, scenario_id + ".json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2)
            handle.write("\n")
        names.append(scenario_id + ".json")
    batch = {
        "id": "neo-v7-study",
        "defaults": {
            "agent": dict(AGENT),
            "persona_model": dict(PERSONA),
            "writer_model": dict(WRITER),
        },
        "scenarios": names,
    }
    with open(os.path.join(HERE, "batch.json"), "w", encoding="utf-8") as handle:
        json.dump(batch, handle, indent=2)
        handle.write("\n")
    print(os.path.join(HERE, "batch.json"))


if __name__ == "__main__":
    main()
