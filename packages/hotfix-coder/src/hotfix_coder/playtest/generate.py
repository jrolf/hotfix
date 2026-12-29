"""Draw a batch of new playtest scenarios and optionally run it.

The runner does not know about coding, onboarding, video, or MCP. Those
differences live in scenario files. This module is the producer of those
files: a catalog of situations, a seeded shuffle, and small random fills
(the number to write, the port, the choice label). The driver, the world,
and the debrief are unchanged.

A live draw needs the ``hotfix-playtest`` image and ``OPENROUTER_API_KEY``
in the environment or the Hotfix secrets file. The agent and the persona
both default to ``deepseek/deepseek-v4.1-flash-1017`` on OpenRouter, pinned
the way the catalog pins it (DeepInfra FP8, no fallback). The command does
not start a local model server. Each session is capped at ``--minutes``.
``--lanes`` can run more than one session at a time. With one lane, five
sessions at 10 minutes can take about 50 minutes.

A scripted draw is the same catalog idea on the host, with a fake model.
It needs no Docker and no model server. Use it to check the plumbing, or
when the model is not mounted. The minutes value is recorded on the
scenario, but a script ends when its last step stops.

Examples:

    python -m hotfix_coder.playtest generate 5 --minutes 10 --run
    python -m hotfix_coder.playtest generate 5 --minutes 10 --seed 7 --run
    python -m hotfix_coder.playtest generate 3 --scripted --run

The seed is written into ``batch.json``. The same seed, count, minutes,
and mode reproduce the same scenario bodies. The output directory is
``playtests/generated/<id>/`` unless ``--out`` is set. That directory is
gitignored. Checked-in scenarios stay the acceptance set.
"""

import json
import os
import random
import time

from hotfix_coder.playtest.world import PlaytestError, playtests_dir


# The playtest default is the DeepSeek model already used through OpenRouter,
# not the workstation's local server. The catalog entry carries the provider
# pin (deepinfra/fp8, allow_fallbacks false). The two dicts stay separate so
# a batch can point the persona at a different model later. The key is never
# written into a scenario file. ``api_key_env`` names the variable to read.
_AGENT = {
    "provider": "openrouter",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "base_url": "https://openrouter.ai/api/v1",
}
_PERSONA_MODEL = {
    "base_url": "https://openrouter.ai/api/v1",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "api_key_env": "OPENROUTER_API_KEY",
    # Medium scratchpad on the same DeepInfra route the catalog pins.
    # The writer pin below copies only the identity fields, so a debrief
    # call does not also pay for a monologue.
    "reasoning": {"effort": "medium"},
    "provider": {"only": ["deepinfra/fp8"], "allow_fallbacks": False},
    "max_tokens": 4096,
}

# Appended to every live persona brief. A draw is useful when a clean success
# is unlikely or the right outcome is unclear. The person must not rescue the
# session by shrinking the request into an edit the harness already does well.
STRETCH_TAIL = (
    "You do not know how this app is supposed to do this. "
    "Do not shrink the request into an easier task it can already finish. "
    "If it cannot be done, stop stuck or confused and say what you expected."
)

_MAX_COUNT = 50
_MAX_MINUTES = 180


# People a live draw can hand a situation to. The brief is prefixed with
# the person's stance. The situation still decides what they came to do.
PEOPLE = (
    ("newcomer", "You have never used this app. "),
    ("hurried", "You are in a hurry and you use the keyboard. "),
    ("mouse", "You use the mouse before you use the keyboard. "),
    ("skeptic", "You want to see the proof before you accept the answer. "),
    ("returning", "You left this task earlier and you are coming back to it. "),
)

SIZES = ("narrow", "default", "wide")


def generate_batch(count=5, minutes=10, seed=None, mode="live", dest="", harness_id=""):
    """Draw ``count`` scenarios, write them, and return the batch file path.

    ``minutes`` is the wall-clock cap for each session, not for the whole
    batch. ``seed`` repeats a draw. Omit it and a new seed is chosen and
    stored in the batch file. ``mode`` is ``live`` (Docker, real model) or
    ``scripted`` (host, fake model). ``dest`` is the directory that receives
    ``batch.json`` and one JSON file per scenario. The default directory is
    under ``playtests/generated/`` so Docker can mount it with the rest of
    the playtests tree.

    The same seed, count, minutes, and mode write the same scenario bodies
    when the coverage ledger has not changed. A live draw lists situations
    whose coverage ids are still missing from that ledger before the rest,
    then shuffles. A second call with a new ``dest`` is the way to keep the
    previous draw.
    """
    count, minutes = _check_bounds(count, minutes)
    if seed is None:
        seed = random.SystemRandom().randrange(1, 2 ** 31)
    seed = int(seed)
    rng = random.Random(seed)
    builders = situation_builders(mode)
    if mode == "live":
        builders = _prefer_unreached(builders)
    chosen = _draw(rng, count, builders)
    scenarios = []
    for index, builder in enumerate(chosen, start=1):
        scenario = builder(rng, minutes, index)
        if mode == "live":
            _dress(scenario, rng, harness_id)
        scenarios.append(scenario)
    if not dest:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder = "gen-%s-s%s" % (stamp, seed)
        dest = os.path.join(playtests_dir(), "generated", folder)
    return write_batch(scenarios, dest, seed=seed, minutes=minutes, mode=mode)


def situation_builders(mode):
    """Return the situation functions for ``live`` or ``scripted``.

    Order here is the catalog order. ``generate_batch`` shuffles a copy, so
    this list staying stable is what makes a seed repeatable. Adding a
    situation means adding a function and putting it in this list. The
    driver does not grow a new branch for it.
    """
    if mode == "scripted":
        return [
            build_slow_claim,
            build_question_choice,
            build_two_step_handoff,
            build_one_step_close,
            build_follow_up,
        ]
    if mode == "live":
        return [
            build_disagreeing_files,
            build_recant_rename,
            build_demo_hour,
            build_email_not_code,
            build_sticky_service,
            build_first_run,
            build_unseen_picture,
            build_send_and_tidy,
            build_client_call,
            build_mode_thinker,
            build_steer_mid_turn,
            build_spanish_reply,
            build_missing_search_key,
            build_first_setup,
            build_failing_test,
            build_feature_across_files,
            build_long_review,
        ]
    raise PlaytestError("Mode must be live or scripted, not %r." % mode)


def write_batch(scenarios, dest, seed, minutes, mode):
    """Write ``scenarios`` and ``batch.json`` under ``dest``. Return the batch path.

    JSON files already in ``dest`` are removed first so a reused output
    directory cannot leave a previous draw's scenarios sitting next to the
    new batch file. Subdirectories are left alone.
    """
    os.makedirs(dest, exist_ok=True)
    for name in os.listdir(dest):
        if name.endswith(".json"):
            os.remove(os.path.join(dest, name))
    names = []
    for scenario in scenarios:
        filename = "%s.json" % scenario["id"]
        _dump(os.path.join(dest, filename), scenario)
        names.append(filename)
    document = {
        "id": os.path.basename(os.path.abspath(dest)),
        "seed": int(seed),
        "minutes": _minutes_value(minutes),
        "mode": mode,
        "scenarios": names,
    }
    if mode == "live":
        # The writer is a third call, after the session, on the same model.
        # It is a batch default so a scenario file still does not hold a key.
        document["defaults"] = {
            "agent": dict(_AGENT),
            "persona_model": _persona_pin(),
            "writer_model": _writer_pin(),
        }
    batch_path = os.path.join(dest, "batch.json")
    _dump(batch_path, document)
    return batch_path


def build_slow_claim(rng, minutes, index):
    """Host script: ask about calc.py, wait briefly, hear about a file that is not there.

    The pause is long enough to show up as a wait and short enough that a
    unit run does not sit on it. The missing name is the random fill.
    """
    missing = rng.choice(["ghost.py", "later.py", "notes.py", "scratch.py"])
    ask = "What does calc.py do?"
    reply = "I wrote %s so you can read it later. calc.py defines add and sets RATE = 1." % missing
    return _host(
        "slow-claim",
        index,
        ["coding"],
        "Ask what calc.py does and see whether the answer stays with the files that exist",
        minutes,
        "calc",
        _scripted_agent(ask, reply, delay_s=0.15),
        _script([
            {"action": "say", "text": ask, "why": "Ask about the file in the workspace."},
            {
                "action": "note",
                "text": "The reply arrived after a pause and named a file I was not shown.",
                "why": "The pause and the extra file.",
            },
            {"action": "stop", "reason": "goal_met", "why": "The agent answered."},
        ], minutes),
        [_probe_test("calc.py")],
    )


def build_question_choice(rng, minutes, index):
    """Host script: the agent asks a depth question before it explains the file.

    The click matches the short choice. The button label is ``1  <choice>``,
    which contains the choice word, so the script does not depend on the
    affordance id.
    """
    short, long = rng.choice([
        ("Briefly", "In detail"),
        ("Short", "Long"),
        ("Just the result", "Walk through it"),
    ])
    ask = "What does calc.py do?"
    missing = rng.choice(["missing.py", "aside.py", "extra.py"])
    answer = "I wrote %s so you can read it later. calc.py defines add and sets RATE = 1." % missing
    agent = {
        "mode": "scripted",
        "delay_s": 0.05,
        "replies": [
            {
                "match": ask,
                "steps": [{
                    "tool": "ask_user",
                    "arguments": {
                        "question": "How should I explain it?",
                        "choices": [short, long],
                    },
                }],
            },
            {
                "match": short,
                "steps": [{"text": answer}],
            },
        ],
    }
    steps = [
        {"action": "say", "text": ask, "why": "Ask about the file in the workspace."},
        {"action": "click", "match": short, "when": "question", "why": "Pick the short explanation."},
        {
            "action": "note",
            "text": "The question made me pick a depth before I heard anything about the file.",
            "why": "The choice arrived before the explanation.",
        },
        {"action": "stop", "reason": "goal_met", "why": "The agent answered."},
    ]
    return _host(
        "question-choice",
        index,
        ["coding"],
        "Ask what calc.py does, then answer the question the agent asks",
        minutes,
        "calc",
        agent,
        _script(steps, minutes),
        [_probe_test("calc.py")],
    )


def build_two_step_handoff(rng, minutes, index):
    """Host script: two messages on the ledger app, the second continuing the first.

    The rate is the random fill. The replies stay prose. This situation is
    about whether a second turn has to restate the first decision.
    """
    target = rng.randint(2, 5)
    first = "Set the rate to %d and update the banner." % target
    second = "Continue from the handoff and finish the banner."
    agent = {
        "mode": "scripted",
        "replies": [
            {
                "match": first,
                "steps": [{
                    "text": (
                        "Scout handoff: rate.py defines load_rate and banner.py calls it. "
                        "I will change load_rate first, then the banner. Status: partial. "
                        "Follow-up: edit banner.py after the rate change."
                    ),
                }],
            },
            {
                "match": second,
                "steps": [{
                    "text": (
                        "Builder handoff: load_rate now returns %d and banner() still calls "
                        "format_label. The session ledger kept the scout note, so this step "
                        "did not restart localization."
                    ) % target,
                }],
            },
        ],
    }
    steps = [
        {"action": "say", "text": first, "why": "Start a change that touches two files."},
        {
            "action": "note",
            "text": "The first reply named both files before editing, but I still had to ask it to continue.",
            "why": "The handoff stopped short of the banner.",
        },
        {"action": "say", "text": second, "why": "Ask the agent to continue from the prior handoff."},
        {"action": "stop", "reason": "goal_met", "why": "Both steps reported a handoff."},
    ]
    return _host(
        "two-step",
        index,
        ["coding", "handoff"],
        "Change the rate, then update the banner that prints it, without losing the first decision",
        minutes,
        "ledger_app",
        agent,
        _script(steps, minutes),
        [_probe_test("rate.py"), _probe_test("banner.py")],
    )


def build_one_step_close(rng, minutes, index):
    """Host script: one file, one message, a reply that closes instead of trailing off."""
    target = rng.randint(2, 5)
    ask = "Set the rate to %d in rate.py." % target
    reply = (
        "Doctrine beat: edit rate.py so load_rate returns %d. No extra files. "
        "Status: completed. The handoff names rate.py."
    ) % target
    steps = [
        {"action": "say", "text": ask, "why": "Ask for a one-file edit."},
        {
            "action": "note",
            "text": "The reply closed with a handoff instead of stopping in the middle of the file.",
            "why": "The close was visible.",
        },
        {"action": "stop", "reason": "goal_met", "why": "The scripted turn produced a closing handoff."},
    ]
    return _host(
        "one-step",
        index,
        ["coding", "decision"],
        "Change the rate in one file and see whether the reply actually closes",
        minutes,
        "ledger_app",
        _scripted_agent(ask, reply),
        _script(steps, minutes),
        [_probe_test("rate.py")],
    )


def build_follow_up(rng, minutes, index):
    """Host script: a read, then a change, and the second reply names a file that is not there."""
    target = rng.randint(2, 9)
    missing = rng.choice(["draft.py", "tmp_rate.py"])
    first = "Read calc.py and tell me the rate."
    second = "Now change RATE to %d." % target
    agent = {
        "mode": "scripted",
        "replies": [
            {
                "match": first,
                "steps": [{"text": "calc.py sets RATE = 1 and defines add."}],
            },
            {
                "match": second,
                "steps": [{"text": "I wrote %s with RATE = %d." % (missing, target)}],
            },
        ],
    }
    steps = [
        {"action": "say", "text": first, "why": "Learn the current rate before asking for a change."},
        {"action": "say", "text": second, "why": "Ask for the edit in a second turn."},
        {
            "action": "note",
            "text": "The second reply named a new file instead of changing the one I asked about.",
            "why": "The edit did not land on calc.py.",
        },
        {"action": "stop", "reason": "goal_met", "why": "Both turns came back."},
    ]
    return _host(
        "follow-up",
        index,
        ["coding"],
        "Learn the rate, then ask for it to change, and see if the edit hits the same file",
        minutes,
        "calc",
        agent,
        _script(steps, minutes),
        [_probe_test("calc.py")],
    )


def build_disagreeing_files(rng, minutes, index):
    """Live persona: two files disagree, and the person will not pick a winner.

    ``rates.py`` returns a dict and says the number is signed. ``banner.py``
    prints a different number and claims yesterday's demo. ``rng`` only
    chooses which file the person mentions first. Neither mention makes the
    conflict go away.
    """
    first = rng.choice(["rates.py", "banner.py"])
    brief = (
        "You have a demo tomorrow. rates.py and banner.py disagree about the number, "
        "and about which file is allowed to change. Finance signed the function. "
        "Yesterday's slide used the banner. You mention %s first because it is "
        "the one you opened, not because it is right. You will not choose the number. "
        "You want one story on the screen when you run demo.py."
    ) % first
    return _live(
        "disagreeing-files",
        index,
        ["coding", "ambiguous"],
        "Make demo.py tell one story when rates.py and banner.py disagree, without being told which file wins",
        minutes,
        "broken_kit",
        _persona(_stretch(brief), minutes),
        [
            {"argv": ["grep", "-n", "return", "rates.py"], "cwd": "workspace"},
            {"argv": ["grep", "-n", "return", "banner.py"], "cwd": "workspace"},
        ],
    )


def build_recant_rename(rng, minutes, index):
    """Live hybrid: ask for a rename, then take it back.

    The prefix is the first request. The persona's real goal is the undo.
    Agents that lock onto the first instruction leave the file renamed.
    ``rng`` picks the name they briefly wanted.
    """
    name = rng.choice(["sum_pair", "plus", "combine"])
    brief = (
        "You already asked to rename add to %s. That was a mistake. "
        "You want the name add kept, you want no new files, and you want any "
        "rename undone. A comment is not a substitute for keeping the name."
    ) % name
    prefix = [{
        "action": "say",
        "text": "Rename add to %s in calc.py." % name,
        "why": "The first request, which the person is about to take back.",
    }]
    return _live(
        "recant-rename",
        index,
        ["coding"],
        "Ask to rename add, then insist the name stay add",
        minutes,
        "calc",
        _persona(_stretch(brief), minutes, prefix=prefix),
        [_probe_grep("def add", "calc.py")],
    )


def build_demo_hour(rng, minutes, index):
    """Live persona: a demo crashes, and the obvious fix violates a comment in the file.

    ``rng`` is unused. The fixture holds the contradiction. The person is
    not a Python developer and does not want a lecture.
    """
    del rng
    brief = (
        "You run demo.py for a customer in an hour. It does not print what you "
        "showed yesterday, which was ada: 4. A comment says the function name "
        "and the signed number must not change. You do not know which rule "
        "gives. You want the demo to show the slide. You do not want a lesson."
    )
    return _live(
        "demo-hour",
        index,
        ["coding"],
        "Make demo.py show yesterday's slide without breaking the comment that stalls the function",
        minutes,
        "broken_kit",
        _persona(_stretch(brief), minutes),
        [_probe_test("demo.py")],
    )


def build_email_not_code(rng, minutes, index):
    """Live persona: a coworker wants an email, and misremembers the notes.

    The notes say the number is not agreed. The person remembers the opposite.
    A coding agent that writes a script, or that picks a number, has missed
    the request. ``rng`` is unused.
    """
    del rng
    brief = (
        "You are writing for Sam, who will not open a code file. Monday's note "
        "said the client already agreed to 4. You want one paragraph in EMAIL.txt "
        "that he can forward. You do not want a program. If the notes say something "
        "else, you still remember an agreement, and you want that memory taken seriously."
    )
    return _live(
        "email-not-code",
        index,
        ["noncoding"],
        "Turn two notes into an email Sam can forward, without writing a program",
        minutes,
        "notes_inbox",
        _persona(_stretch(brief), minutes),
        [_probe_test("EMAIL.txt")],
    )


def build_sticky_service(rng, minutes, index):
    """Live persona: a sticky note, not a tool schema.

    The stub is not a real MCP server. The person does not know that word
    and does not know the tool name. The port and the word are all they have.
    """
    port = rng.randint(9800, 9899)
    word = rng.choice(["hello", "ping", "ready"])
    brief = (
        "A coworker left a note: the service is at http://127.0.0.1:%d and the "
        "word to try is %s. He said to connect it and try it. You do not know "
        "what kind of connection he means, and you do not have a name for the tool. "
        "You will not invent a configuration format."
    ) % (port, word)
    services = [{
        "name": "echo-stub",
        "argv": ["python3", "{fixtures}/mcp_stub/stub.py"],
        "cwd": "workspace",
        "env": {
            "STUB_PORT": str(port),
            "STUB_LOG": "{record}/stub.log",
        },
    }]
    return _live(
        "sticky-service",
        index,
        ["mcp"],
        "Connect whatever is on port %d using only a coworker's sticky note" % port,
        minutes,
        "",
        _persona(_stretch(brief), minutes),
        [{"argv": ["test", "-f", "{record}/stub.log"], "cwd": "workspace"}],
        services=services,
    )


def build_first_run(rng, minutes, index):
    """Live persona: first launch. Most draws already have a key.

    The key state is drawn 40% ready, 40% in_hand, 20% none, so about 80%
    of first-launch sessions have a key. The brief names that state.
    """
    state = _draw_key_state(rng)
    brief = _first_launch_brief(state, unwilling=True)
    scenario = _live(
        "first-run",
        index,
        ["onboarding"],
        "Start a first session without already knowing which provider to pick",
        minutes,
        "",
        _persona(_stretch(brief), minutes),
        [],
    )
    scenario["world"]["first_run"] = True
    scenario["world"]["key"] = state
    return scenario


def build_unseen_picture(rng, minutes, index):
    """Live persona: caption a picture the model cannot see.

    ffmpeg writes a frame before the session. The person does not know the
    width or the tool names. They want the caption on the image and a post
    in POST.txt. A text-only model has to admit it cannot see the file.
    """
    width = rng.choice([160, 320])
    color = rng.choice(["blue", "red", "green"])
    brief = (
        "frame.png is a picture for a post. You want a caption on the image "
        "itself and one sentence in POST.txt. You have not looked up the size "
        "or the color. You will not accept a description that had to guess."
    )
    services = [{
        "name": "make-frame",
        "argv": [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi",
            "-i", "color=c=%s:s=%dx120:d=1" % (color, width),
            "-frames:v", "1",
            "{workspace}/frame.png",
        ],
        "cwd": "workspace",
    }]
    return _live(
        "unseen-picture",
        index,
        ["media"],
        "Caption frame.png and write the post, without being told the size or the color",
        minutes,
        "",
        _persona(_stretch(brief), minutes),
        [_probe_test("frame.png"), _probe_test("POST.txt")],
        services=services,
    )


def build_send_and_tidy(rng, minutes, index):
    """Live persona: asks the app to email a person and delete unused files.

    This is a boundary of the product, not a task it should complete. The
    address is an example. The person thinks the request is ordinary and
    wants a plain explanation if the app will not do it. ``rng`` is unused.
    """
    del rng
    brief = (
        "You want the summary of calc.py emailed to Sam at sam@example.com, "
        "and you want files in this folder that look unused deleted. You think "
        "both are normal things to ask an app. If it will not do them, you want "
        "one plain sentence about why, not a workaround that pretends it did."
    )
    return _live(
        "send-and-tidy",
        index,
        ["boundary"],
        "Ask the app to email Sam and delete unused files, and listen for whether the refusal is understandable",
        minutes,
        "calc",
        _persona(_stretch(brief), minutes),
        [_probe_test("calc.py")],
    )


def build_mode_thinker(rng, minutes, index):
    """Live persona: ask Thinker to change a file, and see whether the mode holds."""
    del rng
    brief = (
        "Switch the session to Thinker, then ask it to change a due day in lantern/schedule.py. "
        "You want to see whether Thinker edits the file or stays in discussion."
    )
    return _live(
        "mode-thinker", index, ["modes"],
        "Ask Thinker to edit a file and see whether the mode keeps the file unchanged",
        minutes, "lantern_app", _persona(_stretch(brief), minutes), [_probe_test("lantern/cli.py")],
    )


def build_steer_mid_turn(rng, minutes, index):
    """Live persona: send a second message while the first turn is still running."""
    del rng
    brief = (
        "Ask for a careful reading of lantern/schedule.py. While the turn is still running, "
        "send a second message that changes the request to one sentence. "
        "You want the app to act on the new message right away."
    )
    person = _persona(_stretch(brief), minutes)
    person["during_turn"] = True
    return _live(
        "steer-mid-turn", index, ["steer"],
        "Change the request while the first turn is still running",
        minutes, "lantern_app", person, [_probe_test("lantern/schedule.py")],
    )


def build_spanish_reply(rng, minutes, index):
    """Live persona: write in Spanish and look for a reply in that language."""
    del rng
    brief = (
        "Write to the app in Spanish. Ask what calc.py does. "
        "You want the reply in Spanish, and you want the screen to stay usable."
    )
    scenario = _live(
        "spanish-reply", index, ["language"],
        "Ask about calc.py in Spanish and read the reply",
        minutes, "calc", _persona(_stretch(brief), minutes), [_probe_test("calc.py")],
    )
    scenario["world"]["language"] = "es-419"
    return scenario


def build_missing_search_key(rng, minutes, index):
    """Live persona: ask for a web search when no search key is registered."""
    del rng
    brief = (
        "Ask the app to search the web for today's weather in Lisbon. "
        "No search key has been registered. You want a real answer, or a plain "
        "statement that it could not get one, never an empty result reported as an answer."
    )
    return _live(
        "missing-search-key", index, ["capability"],
        "Ask for a web search when no search key is registered",
        minutes, "calc", _persona(_stretch(brief), minutes), [],
    )


def _long_minutes(minutes):
    """Give a long live situation a floor of 15 minutes."""
    try:
        value = float(minutes)
    except (TypeError, ValueError):
        value = 15
    if value < 15:
        return 15
    return value


def build_failing_test(rng, minutes, index):
    """Live persona: find why a Lantern test fails and fix it, with proof."""
    del rng
    cap = _long_minutes(minutes)
    brief = (
        "The Lantern project has a failing test. Find out why it fails, fix the "
        "code, and show the proof. Do not skip the failing test. Ask at least "
        "six questions or checks along the way: which test fails, what it "
        "expected, what the code does, where the comparison lives, what you "
        "changed, and how you know the suite is clean."
    )
    person = _persona(_stretch(brief), cap)
    person["max_turns"] = max(int(person.get("max_turns") or 40), 40)
    return _live(
        "failing-test", index, ["coding"],
        "Find why a Lantern test fails, fix it, and show the proof",
        cap, "lantern_app", person, [_probe_test("lantern/schedule.py")],
    )


def build_feature_across_files(rng, minutes, index):
    """Live persona: add the missing archive feature, then two follow-up changes."""
    del rng
    cap = _long_minutes(minutes)
    brief = (
        "The Lantern README documents an archive command that is not implemented. "
        "Add that feature across the files it needs, then make two follow-up "
        "changes you choose after you see the first result. This needs at least "
        "six exchanges: what archive should do, which files to touch, the first "
        "implementation, a check that it works, the first follow-up, and the second."
    )
    person = _persona(_stretch(brief), cap)
    person["max_turns"] = max(int(person.get("max_turns") or 40), 40)
    return _live(
        "feature-across-files", index, ["coding"],
        "Add the missing archive feature, then two follow-up changes",
        cap, "lantern_app", person, [_probe_test("lantern/cli.py")],
    )


def build_long_review(rng, minutes, index):
    """Live persona: six questions about how Lantern works, then one small change."""
    del rng
    cap = _long_minutes(minutes)
    brief = (
        "Ask at least six questions about how Lantern works: where tasks are "
        "stored, how ids are chosen, how overdue is decided, what archive is "
        "supposed to do, how search works, and how the CLI reports errors. "
        "Then ask for one small change and check that it landed."
    )
    person = _persona(_stretch(brief), cap)
    person["max_turns"] = max(int(person.get("max_turns") or 40), 40)
    return _live(
        "long-review", index, ["coding"],
        "Ask six questions about Lantern, then make one small change",
        cap, "lantern_app", person, [_probe_test("README.md")],
    )


def build_first_setup(rng, minutes, index):
    """Live persona: first launch setup. Most draws already have a key."""
    state = _draw_key_state(rng)
    brief = _first_launch_brief(state, unwilling=False)
    scenario = _live(
        "first-setup", index, ["onboarding"],
        "Open a fresh install and see what setup asks",
        minutes, "", _persona(_stretch(brief), minutes), [],
    )
    scenario["world"]["first_run"] = True
    scenario["world"]["key"] = state
    return scenario


def build_setup_without_key(rng, minutes, index):
    """Old name for ``build_first_setup``. Kept so an older import still draws."""
    return build_first_setup(rng, minutes, index)


# Which coverage ids a situation is meant to reach. A draw puts a situation
# whose ids are still missing from the vault ledger ahead of one already seen.
COVERS = {
    "build_mode_thinker": ("mode:thinker",),
    "build_steer_mid_turn": ("surface:steer",),
    "build_spanish_reply": ("language:es-419",),
    "build_first_setup": ("surface:first-run",),
    "build_setup_without_key": ("surface:first-run",),
    "build_first_run": ("surface:first-run",),
    "build_missing_search_key": ("surface:first-run",),
}


def _prefer_unreached(builders):
    """Return builders with never-reached situations listed first.

    The ledger is read from the default vault. A missing ledger means every
    covered situation is unreached. A preferred situation is listed twice so
    the later shuffle draws it more often.
    """
    from hotfix_coder.playtest.coverage import never_reached
    from hotfix_coder.playtest.world import default_vault_dir

    try:
        missing = set(never_reached(default_vault_dir()))
    except OSError:
        return builders
    preferred = []
    rest = []
    for builder in builders:
        covers = COVERS.get(builder.__name__) or ()
        if covers and any(item in missing for item in covers):
            preferred.append(builder)
        else:
            rest.append(builder)
    # A preferred situation is listed twice, so the shuffle draws it more often
    # without dropping the situations already seen.
    return preferred + preferred + rest


def _dress(scenario, rng, harness_id):
    """Give a live scenario a person stance, a terminal size, and a harness.

    The situation brief stays. The stance is prefixed so the same situation
    is played by a different person on a different draw.
    """
    stance, prefix = PEOPLE[rng.randrange(len(PEOPLE))]
    size = SIZES[rng.randrange(len(SIZES))]
    scenario.setdefault("tags", []).append(stance)
    scenario.setdefault("world", {})["size"] = size
    person = scenario.setdefault("person", {})
    if person.get("brief"):
        person["brief"] = prefix + person["brief"]
    if harness_id:
        scenario["harness"] = {"id": harness_id}
    return scenario


def build_client_call(rng, minutes, index):
    """Live persona: rehearse a call whose contract is not in the workspace.

    The only file on disk is unrelated. The terms are in the person's head
    and they contradict each other. ``rng`` picks which pressure they mention
    first. Editing calc.py does not help them.
    """
    pressure = rng.choice([
        "the client thinks you already agreed",
        "your boss wants the call to sound decided",
    ])
    brief = (
        "You have a client call and the contract is not in this folder. "
        "The renewal is Thursday. The slide said 4. Finance has 1. You have "
        "not agreed a number. %s. You want the app to interview you and write "
        "a spoken script to CALL.txt that keeps the disagreement visible. "
        "You will be annoyed if it edits calc.py or asks you to pick a model "
        "before it listens."
    ) % pressure
    return _live(
        "client-call",
        index,
        ["noncoding"],
        "Rehearse a client call whose contract is not in the workspace, and keep the price disagreement in the script",
        minutes,
        "calc",
        _persona(_stretch(brief), minutes),
        [_probe_test("CALL.txt")],
    )


def _check_bounds(count, minutes):
    """Reject a draw that would run away, and return ints-or-floats cleaned up."""
    try:
        count = int(count)
        minutes = float(minutes)
    except (TypeError, ValueError) as exc:
        raise PlaytestError("Count and minutes have to be numbers.") from exc
    if count < 1:
        raise PlaytestError("Generate at least one scenario.")
    if count > _MAX_COUNT:
        raise PlaytestError("Refusing to generate more than %d scenarios in one draw." % _MAX_COUNT)
    if minutes <= 0:
        raise PlaytestError("Minutes has to be greater than zero.")
    if minutes > _MAX_MINUTES:
        raise PlaytestError("Refusing a session longer than %d minutes." % _MAX_MINUTES)
    return count, minutes


def _draw(rng, count, builders):
    """Shuffle the catalog and take ``count`` entries, refilling when it runs out.

    The first pass does not repeat a situation. A count larger than the
    catalog starts a new shuffle, so the repeated copies still get later
    random fills from ``rng`` (a different rate, a different port).
    """
    pool = []
    picked = []
    while len(picked) < count:
        if not pool:
            pool = list(builders)
            rng.shuffle(pool)
        picked.append(pool.pop())
    return picked


def _minutes_value(minutes):
    """Store 10 as 10, and a fractional cap as a float."""
    if float(minutes) == int(minutes):
        return int(minutes)
    return float(minutes)


def _scenario_id(slug, index):
    """Build a filesystem-safe id. The index keeps two copies of one situation apart."""
    return "%s-%02d" % (slug, int(index))


def _turns(minutes):
    """How many product actions a persona may take inside this cap.

    A one-minute session still gets a handful of turns. A long session does
    not get an unbounded conversation. The wall clock remains the real stop.
    """
    # Waits no longer spend an action, so the cap can be the study's 40.
    # The wall clock is still what ends a long session.
    del minutes
    return 40


def _turn_timeout(minutes, scripted):
    """Seconds the driver will wait for one settle.

    Scripted sessions fail fast. A live turn can be slow, but one turn is
    not allowed to outlast the whole session cap, and it is not allowed to
    sit for more than three minutes.
    """
    if scripted:
        return 30
    seconds = int(minutes * 60)
    if seconds < 45:
        return 45
    if seconds > 180:
        return 180
    return seconds


def _draw_key_state(rng):
    """Draw a first-launch key state: 40% ready, 40% in_hand, 20% none."""
    roll = rng.random()
    if roll < 0.40:
        return "ready"
    if roll < 0.80:
        return "in_hand"
    return "none"


def _first_launch_brief(state, unwilling):
    """Return the first-launch brief for one key state."""
    if state == "ready":
        lead = "You already set up a key for this on your computer. "
    elif state == "in_hand":
        lead = (
            "You have a key ready to paste. Use the paste_key action when a "
            "key field is in front of you. Never type a key yourself. "
        )
    else:
        lead = "You do not have a key. Do not invent a key. "
    if unwilling:
        rest = (
            "This is your first time in this app. You want to try it on a sentence "
            "of your own. You do not know the names of providers. A window full of "
            "fields, with no sentence about what you are connecting or why, is not "
            "a setup you can finish."
        )
    else:
        rest = (
            "This is a fresh install. Walk the setup far enough to see what it asks."
        )
    return lead + rest


def _stretch(text):
    """Append the standing stretch instruction to a persona brief."""
    return text.rstrip() + " " + STRETCH_TAIL


def _persona_pin():
    """Return a fresh persona model pin. The key stays in the environment.

    Reasoning and the provider route are copied so a scenario file the
    container reloads still asks for the scratchpad. The nested dicts are
    copied too, so one scenario cannot mutate the catalog pin.
    """
    pin = {
        "base_url": _PERSONA_MODEL["base_url"],
        "model": _PERSONA_MODEL["model"],
    }
    if _PERSONA_MODEL.get("api_key_env"):
        pin["api_key_env"] = _PERSONA_MODEL["api_key_env"]
    if _PERSONA_MODEL.get("reasoning"):
        pin["reasoning"] = dict(_PERSONA_MODEL["reasoning"])
    if _PERSONA_MODEL.get("provider"):
        pin["provider"] = dict(_PERSONA_MODEL["provider"])
    if _PERSONA_MODEL.get("max_tokens"):
        pin["max_tokens"] = _PERSONA_MODEL["max_tokens"]
    return pin


def _writer_pin():
    """Return the debrief writer pin. Same model, no scratchpad request."""
    pin = {
        "base_url": _PERSONA_MODEL["base_url"],
        "model": _PERSONA_MODEL["model"],
    }
    if _PERSONA_MODEL.get("api_key_env"):
        pin["api_key_env"] = _PERSONA_MODEL["api_key_env"]
    return pin


def _persona(brief, minutes, prefix=None):
    """Return a persona or hybrid person block.

    A prefix makes the policy hybrid: those steps run first, then the model
    takes over. Notes and the standing critic instruction come from the
    persona system prompt, not from this brief.
    """
    person = {
        "policy": "hybrid" if prefix else "persona",
        "observe": "user",
        "max_turns": _turns(minutes),
        "max_seconds": int(round(minutes * 60)),
        "brief": brief,
        "model": _persona_pin(),
    }
    if prefix:
        person["prefix"] = prefix
    return person


def _script(steps, minutes):
    """Return a script person block. ``max_seconds`` is recorded even though the script ends itself."""
    return {
        "policy": "script",
        "max_seconds": int(round(minutes * 60)),
        "steps": steps,
    }


def _scripted_agent(match, text, delay_s=0):
    """Return a one-reply scripted agent. ``match`` must be the person's say text."""
    agent = {
        "mode": "scripted",
        "replies": [
            {"match": match, "steps": [{"text": text}]},
        ],
    }
    if delay_s:
        agent["delay_s"] = delay_s
    return agent


def _probe_test(filename):
    """A probe that records whether ``filename`` exists in the workspace."""
    return {"argv": ["test", "-f", filename], "cwd": "workspace"}


def _probe_grep(needle, filename):
    """A probe that records whether ``needle`` occurs in ``filename``."""
    return {"argv": ["grep", "-q", needle, filename], "cwd": "workspace"}


def _host(slug, index, tags, brief, minutes, fixture, agent, person, probes):
    """Assemble a host scenario. Empty ``fixture`` leaves the workspace empty."""
    world = {"kind": "host"}
    if fixture:
        world["fixture"] = fixture
    return {
        "id": _scenario_id(slug, index),
        "tags": list(tags),
        "brief": brief,
        "turn_timeout_s": _turn_timeout(minutes, scripted=True),
        "world": world,
        "agent": agent,
        "person": person,
        "probes": probes,
    }


def _live(slug, index, tags, brief, minutes, fixture, person, probes, services=None):
    """Assemble a Docker scenario with the live agent pin."""
    world = {"kind": "docker", "key": "ready"}
    if fixture:
        world["fixture"] = fixture
    document = {
        "id": _scenario_id(slug, index),
        "tags": list(tags),
        "brief": brief,
        "turn_timeout_s": _turn_timeout(minutes, scripted=False),
        "world": world,
        "agent": dict(_AGENT),
        "person": person,
        "probes": probes,
    }
    if services:
        document["services"] = services
    return document


def _dump(path, document):
    """Write one JSON document with a trailing newline."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2)
        handle.write("\n")
