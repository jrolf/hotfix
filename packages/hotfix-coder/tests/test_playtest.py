"""Playtest driver tests.

Host worlds, the persona policy, the fact sheet, and the debrief run with no
network and no Docker. One test drives the real Textual app through the
question-card scenario. Another drives one generated scripted scenario.
The Docker smoke runs only when the daemon answers.
"""

import asyncio
import json
import os
import random
import shutil
import sys
import tempfile
import time
import unittest

from hotfix_coder.playtest.__main__ import main
from hotfix_coder.playtest.debrief import QUIET, SECTIONS, draft_debrief, write_across, write_debrief, writer_prompt
from hotfix_coder.playtest.facts import build_facts, write_record
from hotfix_coder.playtest.generate import (
    STRETCH_TAIL,
    build_slow_claim,
    generate_batch,
    situation_builders,
    write_batch,
)
from hotfix_coder.playtest.policies import (
    CATALOG_PERSONA_MODEL,
    contemplate_pin,
    make_policy,
    persona_request_body,
    pin_api_key,
    _persona_user,
)
from hotfix_coder.playtest.session import apply_defaults, run_batch, write_resolved_scenario
from hotfix_coder.playtest.world import (
    DEFAULT_HARNESS,
    PlaytestError,
    destroy_world,
    container_name,
    docker_run_argv,
    docker_status,
    export_harness_variant,
    image_id,
    image_present,
    playtests_dir,
    prepare_world,
    session_deadline_s,
)


PLAYTESTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "playtests"))
SCENARIOS = os.path.join(PLAYTESTS, "scenarios")


def _note_record():
    """A finished session whose probe succeeded and whose reply names a missing file."""
    return {
        "scenario_id": "slow_success",
        "tags": ["coding"],
        "brief": "change the constant. ",
        "git_sha": "abc",
        "image_id": "host",
        "agent_model": "scripted",
        "persona_model": "script",
        "stop_reason": "goal_met",
        "elapsed_s": 80,
        "first_agent_text_s": 74,
        "turns": 2,
        "events": [],
        "actions": [
            {"action": "click", "target": "choice:0", "dead_end": True, "settle": "idle", "settle_s": 0.2},
        ],
        "notes": ["I had to wait before the answer said anything useful."],
        "transcript": [
            {"role": "user", "text": "Please change RATE."},
            {"role": "agent", "text": "I wrote missing.py and the constant is updated."},
        ],
        "probes": [{"argv": ["grep", "-q", "RATE = 2", "calc.py"], "exit": 0, "output": ""}],
        "changed_files": ["calc.py"],
        "secrets_found": False,
        "invalid_action": "",
    }


class WorldTests(unittest.TestCase):
    def test_world_restores_home_and_stops_services(self):
        """A world uses a private home, and its service is gone after destroy."""
        saved = os.environ.get("HOTFIX_HOME")
        record = tempfile.mkdtemp(prefix="playtest-record-")
        marker = os.path.join(record, "up")
        code = (
            "import pathlib, time, sys\n"
            "path = sys.argv[1]\n"
            "pathlib.Path(path).write_text('up')\n"
            "time.sleep(30)\n"
        )
        script = os.path.join(record, "sleep.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(code)
        scenario = {
            "agent": {"mode": "scripted"},
            "services": [{
                "name": "sleeper",
                "argv": [sys.executable, script, "{record}/up"],
                "cwd": "workspace",
            }],
        }
        world = None
        try:
            world = prepare_world(scenario, record)
            self.assertNotEqual(os.environ.get("HOTFIX_HOME"), saved)
            self.assertTrue(os.environ["HOTFIX_HOME"].startswith(world["root"]))
            self.assertTrue(os.path.isfile(os.path.join(world["workspace"], ".git", "HEAD")) or os.path.isdir(os.path.join(world["workspace"], ".git")))
            deadline_hit = False
            for _ in range(50):
                if os.path.isfile(marker):
                    deadline_hit = True
                    break
                time.sleep(0.05)
            self.assertTrue(deadline_hit, "service did not write its marker")
            proc = world["services"][0]["proc"]
            destroy_world(world)
            world = None
            self.assertIsNotNone(proc.poll())
        finally:
            if world is not None:
                destroy_world(world)
            shutil.rmtree(record, ignore_errors=True)
        if saved is None:
            self.assertNotIn("HOTFIX_HOME", os.environ)
        else:
            self.assertEqual(os.environ.get("HOTFIX_HOME"), saved)

    def test_missing_fixture_restores_the_environment(self):
        """A bad fixture does not leave HOTFIX_HOME pointing at a deleted world."""
        saved = os.environ.get("HOTFIX_HOME")
        record = tempfile.mkdtemp(prefix="playtest-record-")
        try:
            with self.assertRaises(PlaytestError):
                prepare_world(
                    {"world": {"fixture": "does-not-exist-playtest"}, "agent": {"mode": "scripted"}},
                    record,
                )
        finally:
            shutil.rmtree(record, ignore_errors=True)
        if saved is None:
            self.assertNotIn("HOTFIX_HOME", os.environ)
        else:
            self.assertEqual(os.environ.get("HOTFIX_HOME"), saved)

    def test_docker_argv_does_not_mount_the_socket_or_the_home(self):
        """The container argv is closed: no socket, a memory cap, the record mount."""
        scenario = os.path.join(playtests_dir(), "scenarios", "edit_rate.json")
        argv = docker_run_argv(scenario, "/tmp/record", "/tmp/vault", "batch-1")
        joined = " ".join(argv)
        self.assertIn("--rm", argv)
        self.assertIn("--memory", argv)
        self.assertIn("8g", argv)
        self.assertIn("--pids-limit", argv)
        self.assertNotIn("docker.sock", joined)
        self.assertNotIn("/.hotfix", joined)
        self.assertIn("/playtest/record/scenario.json", argv)
        self.assertIn("/playtest/data/scenarios/edit_rate.json", argv)
        self.assertIn("OPENROUTER_API_KEY", argv)
        self.assertNotIn("OPENROUTER_API_KEY=", joined)
        self.assertIn("--name", argv)
        self.assertIn(container_name("batch-1", scenario), argv)
        self.assertEqual(session_deadline_s({"person": {"max_seconds": 720}}), 900)
        self.assertIn("PYTHONPATH=/playtest/harness-src:/opt/hotfix-src/packages/hotfix-coder/src", argv)
        self.assertIn("HOTFIX_PLAYTEST_HARNESS=%s" % DEFAULT_HARNESS, argv)
        self.assertTrue(any(part.endswith(":/playtest/harness-src:ro") for part in argv))
        exported = export_harness_variant(DEFAULT_HARNESS)
        init_path = os.path.join(exported, "hotfix_harness", "__init__.py")
        with open(init_path, "r", encoding="utf-8") as handle:
            init_text = handle.read()
        self.assertIn('__version__ = "0.8.0"', init_text)

    def test_the_resolved_scenario_keeps_the_writer_and_drops_the_key(self):
        """The file the container runs has the writer pin. A planted key is not in it."""
        folder = tempfile.mkdtemp(prefix="playtest-resolved-")
        try:
            path = write_resolved_scenario({
                "id": "send-and-tidy-03",
                "agent": {"provider": "openrouter", "api_key": "sk-or-secretvalue1234567890"},
                "person": {"model": {"model": "deepseek/deepseek-v4.1-flash-1017", "api_key_env": "OPENROUTER_API_KEY", "api_key": "sk-or-secretvalue1234567890"}},
                "writer": {"model": "deepseek/deepseek-v4.1-flash-1017", "api_key_env": "OPENROUTER_API_KEY", "api_key": "sk-or-secretvalue1234567890"},
            }, folder)
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
            data = json.loads(text)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self.assertEqual(data["writer"]["api_key_env"], "OPENROUTER_API_KEY")
        self.assertEqual(data["person"]["model"]["api_key_env"], "OPENROUTER_API_KEY")
        self.assertNotIn("api_key", data["writer"])
        self.assertNotIn("api_key", data["agent"])
        self.assertNotIn("api_key", data["person"]["model"])
        self.assertNotIn("sk-or-", text)

    def test_docker_argv_accepts_a_generated_scenario_and_refuses_the_rest(self):
        """A draw under playtests/generated is mounted. A path outside the tree is not."""
        generated = os.path.join(playtests_dir(), "generated", "gen-s1", "edit-constant-01.json")
        argv = docker_run_argv(generated, "/tmp/record", "/tmp/vault", "batch-1")
        self.assertIn("/playtest/data/generated/gen-s1/edit-constant-01.json", argv)
        with self.assertRaises(PlaytestError):
            docker_run_argv("/tmp/scenarios/edit_rate.json", "/tmp/record", "/tmp/vault", "batch-1")

    def test_docker_smoke_when_the_daemon_is_up(self):
        """When Docker answers, the image is either present or the next step is to build it."""
        ready, detail = docker_status()
        if not ready:
            self.skipTest(detail)
        # The daemon is up. Building the image is a separate command; this
        # smoke only checks that we can see it, and that a present image
        # inspects. A missing image is a skip with the build command.
        if not image_present():
            self.skipTest("Image hotfix-playtest is not built. Run: python -m hotfix_coder.playtest image")
        self.assertTrue(image_id())


class PolicyTests(unittest.TestCase):
    def test_persona_emits_a_note_two_says_and_a_stop(self):
        """A canned persona walks note, say, say, stop without touching a UI."""
        replies = [
            '{"action": "note", "text": "That was slow."}',
            '{"action": "say", "text": "hello", "why": "start"}',
            '{"action": "say", "text": "again", "why": "follow up"}',
            '{"action": "stop", "reason": "goal_met", "why": "done"}',
        ]

        def complete(_messages):
            return replies.pop(0)

        scenario = {
            "person": {
                "policy": "persona",
                "brief": "Say hello and stop.",
                "max_turns": 4,
            },
        }
        policy = make_policy(scenario, complete_fn=complete)
        observation = {"surface": "composer", "affordances": [{"id": "composer", "label": "Message"}]}
        kinds = []
        for _ in range(6):
            action = policy.next(observation)
            kinds.append(action["action"])
            if action["action"] == "stop":
                break
        self.assertEqual(kinds, ["note", "say", "say", "stop"])

    def test_persona_repairs_one_bad_reply(self):
        """The first non-JSON reply is sent back once. The second chance can stop."""
        replies = [
            "I think we should just chat.",
            '{"action": "stop", "reason": "confused", "why": "I could not see a next step."}',
        ]

        def complete(_messages):
            return replies.pop(0)

        policy = make_policy(
            {"person": {"policy": "persona", "brief": "Look around.", "max_turns": 3}},
            complete_fn=complete,
        )
        action = policy.next({"surface": "composer", "affordances": []})
        self.assertEqual(action["action"], "stop")
        self.assertEqual(action["reason"], "confused")

    def test_hybrid_runs_the_prefix_then_the_persona(self):
        """Setup clicks come from the script. The open goal comes from the persona."""
        replies = ['{"action": "stop", "reason": "goal_met", "why": "done"}']

        def complete(_messages):
            return replies.pop(0)

        scenario = {
            "person": {
                "policy": "hybrid",
                "brief": "Finish the task.",
                "prefix": [
                    {"action": "say", "text": "hello"},
                    {"action": "press", "key": "escape", "when": "modal"},
                ],
                "max_turns": 2,
            },
        }
        policy = make_policy(scenario, complete_fn=complete)
        first = policy.next({"surface": "composer", "affordances": []})
        self.assertEqual(first["action"], "say")
        # The escape step is skipped because no modal is up, and the persona stops.
        second = policy.next({"surface": "composer", "affordances": []})
        self.assertEqual(second["action"], "stop")


class PersonaTraceTests(unittest.TestCase):
    def test_the_catalog_pin_requests_medium_reasoning_on_the_pinned_route(self):
        """The DeepSeek persona thinks on DeepInfra FP8. Another model stays a plain call."""
        bare = {"base_url": "https://openrouter.ai/api/v1", "model": CATALOG_PERSONA_MODEL}
        body = persona_request_body(contemplate_pin(bare), [{"role": "user", "content": "hi"}])
        self.assertEqual(body["temperature"], 0.2)
        self.assertEqual(body["reasoning"], {"effort": "medium"})
        self.assertEqual(body["max_tokens"], 4096)
        self.assertEqual(body["provider"]["only"], ["deepinfra/fp8"])
        self.assertIs(body["provider"]["allow_fallbacks"], False)
        plain = persona_request_body({"model": "local-test"}, [])
        self.assertNotIn("reasoning", plain)
        self.assertNotIn("provider", plain)
        self.assertNotIn("max_tokens", plain)

    def test_a_string_reply_still_becomes_an_action(self):
        """Canned tests return a string. The action is parsed, and the scratchpad is empty."""
        def complete(_messages):
            return '{"action": "send", "why": "ready"}'

        policy = make_policy(
            {"person": {"policy": "persona", "brief": "Send the draft.", "max_turns": 2}},
            complete_fn=complete,
        )
        action = policy.next({"surface": "composer", "viewport": "Draft.", "composer_text": "hello"})
        self.assertEqual(action["action"], "send")
        self.assertEqual(action["impression"], "")
        self.assertEqual(policy.traces[0]["reasoning"], "")
        self.assertEqual(policy.traces[0]["observation"]["composer_text"], "hello")

    def test_a_scratchpad_is_stored_and_a_secret_in_it_is_redacted(self):
        """The dict reply keeps the impression and the reasoning. The token does not."""
        def complete(_messages):
            return {
                "content": json.dumps({
                    "action": "send",
                    "why": "the draft is ready",
                    "impression": "I see the draft and I expected Enter to send it.",
                }),
                "reasoning": "The box holds hello. sk-or-secretvalue1234567890 stays out of the file.",
            }

        policy = make_policy(
            {"person": {"policy": "persona", "brief": "Send the draft.", "max_turns": 2}},
            complete_fn=complete,
        )
        observation = {
            "surface": "composer",
            "viewport": "Try one sentence of your own.",
            "composer_text": "hello",
            "affordances": [],
        }
        action = policy.next(observation)
        self.assertEqual(action["action"], "send")
        self.assertIn("Enter to send", action["impression"])
        trace = policy.traces[0]
        self.assertIn("Try one sentence of your own.", trace["observation"]["viewport"])
        self.assertNotIn("sk-or-", trace["reasoning"])
        self.assertIn("[redacted]", trace["reasoning"])
        self.assertFalse(trace["repair"])

    def test_a_bad_reply_and_its_repair_are_both_stored(self):
        """The first unparseable reply stays in the trace. The repair is marked."""
        replies = [
            "not json",
            json.dumps({
                "action": "stop",
                "reason": "stuck",
                "why": "no next step",
                "impression": "I expected a sentence on screen.",
            }),
        ]

        def complete(_messages):
            return replies.pop(0)

        policy = make_policy(
            {"person": {"policy": "persona", "brief": "Look.", "max_turns": 2}},
            complete_fn=complete,
        )
        action = policy.next({"surface": "composer", "viewport": "welcome"})
        self.assertEqual(action["action"], "stop")
        self.assertEqual(len(policy.traces), 2)
        self.assertFalse(policy.traces[0]["repair"])
        self.assertEqual(policy.traces[0]["action"], "")
        self.assertTrue(policy.traces[1]["repair"])
        self.assertEqual(policy.traces[1]["action"], "stop")
        self.assertIn("expected a sentence", policy.traces[1]["impression"])

    def test_an_impression_is_a_fact_and_the_scratchpad_is_not(self):
        """The debrief can quote the impression. The reasoning stays in persona.jsonl."""
        record = {
            "actions": [{
                "action": "send",
                "impression": "I see the draft and I expected Enter to send it.",
            }],
            "persona_turns": [{
                "reasoning": "private scratchpad about the welcome card",
                "impression": "I see the draft and I expected Enter to send it.",
            }],
            "changed_files": [],
            "stop_reason": "stuck",
        }
        facts = build_facts(record)
        text = facts["markdown"]
        self.assertIn('The person expected: "I see the draft and I expected Enter to send it."', text)
        self.assertNotIn("private scratchpad", text)
        folder = tempfile.mkdtemp(prefix="playtest-persona-")
        try:
            write_record(record, facts, folder)
            with open(os.path.join(folder, "persona.jsonl"), "r", encoding="utf-8") as handle:
                row = json.loads(handle.readline())
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self.assertIn("private scratchpad", row["reasoning"])


class FactTests(unittest.TestCase):
    def test_timing_dead_end_and_missing_file_are_sentences(self):
        """Facts stay sentences: a wait, a click that did nothing, a file that was claimed."""
        facts = build_facts(_note_record())
        text = facts["markdown"]
        self.assertIn("The first agent text arrived after 74 seconds.", text)
        self.assertIn("This action left the screen unchanged: click choice:0.", text)
        self.assertIn("The reply says it wrote missing.py, and that path is not in the workspace.", text)
        self.assertIn("The person noted:", text)
        self.assertIn("I had to wait", text)
        self.assertIn("exited 0", text)
        ids = [item["id"] for item in facts["statements"]]
        self.assertEqual(ids[0], "F1")
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("Files changed: calc.py.", text)

    def test_tool_error_long_settle_and_surface_are_sentences(self):
        """A tool error is clipped, a long settle is named, and a key is not copied."""
        facts = build_facts({
            "events": [{
                "type": "tool_execution_end",
                "toolName": "bash",
                "isError": True,
                "result": "bad key sk-or-secretvalue1234567890",
            }],
            "actions": [{"action": "say", "settle": "idle", "settle_s": 25}],
            "surface": "modal",
            "changed_files": [],
            "stop_reason": "stuck",
        })
        text = facts["markdown"]
        self.assertIn("Tool bash reported:", text)
        self.assertIn("[redacted]", text)
        self.assertNotIn("sk-or-", text)
        self.assertIn("The screen stayed busy for 25 seconds after say.", text)
        self.assertIn("This line was in the log only.", text)
        self.assertIn("The screen at the end was the modal.", text)
        self.assertIn("No file changed.", text)

    def test_a_dotted_path_is_on_screen_only_when_that_path_was_painted(self):
        """'.env' on screen does not make '.gitignore' on screen. The period is part of the path."""
        facts = build_facts({
            "screen": "Error: file not found: .env",
            "events": [
                {
                    "type": "tool_execution_end",
                    "toolName": "read_slice",
                    "isError": True,
                    "result": "Error: file not found: .env",
                },
                {
                    "type": "tool_execution_end",
                    "toolName": "read_slice",
                    "isError": True,
                    "result": "Error: file not found: .gitignore",
                },
            ],
            "changed_files": [],
            "stop_reason": "stuck",
        })
        text = facts["markdown"]
        env_line = [line for line in text.splitlines() if ".env" in line and line.startswith("F")][0]
        git_line = [line for line in text.splitlines() if ".gitignore" in line][0]
        self.assertIn("This line was on screen.", env_line)
        self.assertIn("This line was in the log only.", git_line)

    def test_an_unsent_draft_is_quoted_and_keystrokes_are_not_a_busy_screen(self):
        """A draft is a fact. Time spent pressing keys is not the app working."""
        facts = build_facts({
            "actions": [{
                "action": "type",
                "text": "hello",
                "composer_after": "hello",
                "dead_end": False,
                "settle": "idle",
                "settle_s": 0.4,
                "keystroke_s": 40,
            }],
            "changed_files": [],
            "stop_reason": "goal_met",
        })
        text = facts["markdown"]
        self.assertIn("The composer holds an unsent draft: hello.", text)
        self.assertNotIn("stayed busy", text)
        self.assertNotIn("left the screen unchanged", text)

    def test_a_sent_draft_is_not_described_as_still_in_the_box(self):
        """A send that empties the box clears the draft. Two types and a stop leave the later text."""
        sent = build_facts({
            "actions": [
                {"action": "type", "composer_after": "hello"},
                {"action": "send", "composer_after": ""},
            ],
            "changed_files": [],
            "stop_reason": "goal_met",
        })
        self.assertNotIn("unsent draft", sent["markdown"])
        held = build_facts({
            "actions": [
                {"action": "type", "composer_after": "hello"},
                {"action": "type", "composer_after": "hello world"},
                {"action": "stop", "reason": "stuck"},
            ],
            "changed_files": [],
            "stop_reason": "stuck",
        })
        self.assertIn("The composer holds an unsent draft: hello world.", held["markdown"])
        self.assertNotIn("unsent draft: hello.", held["markdown"])
        stuck = build_facts({
            "actions": [
                {"action": "type", "composer_after": "hello"},
                {"action": "send", "composer_after": "hello"},
            ],
            "changed_files": [],
            "stop_reason": "stuck",
        })
        self.assertIn("The composer holds an unsent draft: hello.", stuck["markdown"])


class DebriefTests(unittest.TestCase):
    def test_draft_quotes_the_note_and_the_mismatch_when_probes_pass(self):
        """A green probe does not replace the four questions. The wait and the missing file stay."""
        record = _note_record()
        facts = build_facts(record)
        text = draft_debrief(record, facts, prior_lines=["question_card (20261209)"])
        for title in SECTIONS:
            self.assertIn("## %s" % title, text)
        self.assertIn("I had to wait", text)
        self.assertIn("missing.py", text)
        self.assertIn("74 seconds", text)
        self.assertIn("question_card (20261209)", text)
        self.assertIn("The best outcome would have been", text)
        self.assertIn("Coder, what the person saw or touched:", text)
        self.assertIn("Harness, what the agent did behind that screen:", text)
        faster = text.split("## How could we have helped them faster?", 1)[1]
        faster = faster.split("## ", 1)[0]
        self.assertNotIn(QUIET, faster)

    def test_score_only_writer_is_rejected(self):
        """A writer that returns a grade is asked once, then the fact sheet is kept."""
        calls = {"n": 0}

        def writer(_prompt):
            calls["n"] += 1
            return "score: 0.4"

        record = _note_record()
        facts = build_facts(record)
        out = tempfile.mkdtemp(prefix="playtest-debrief-")
        try:
            path = write_debrief(record, facts, os.path.join(out, "debrief.md"), writer_fn=writer)
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
        finally:
            shutil.rmtree(out, ignore_errors=True)
        self.assertEqual(calls["n"], 2)
        self.assertIn("The debrief was rejected", text)
        self.assertIn("74 seconds", text)
        self.assertNotIn("## How could this have gone better?", text)

    def test_unpinned_paragraph_is_dropped(self):
        """A paragraph that cites nothing in the record does not survive."""
        record = _note_record()
        facts = build_facts(record)

        def writer(_prompt):
            parts = ["# slow_success", ""]
            for title in SECTIONS:
                parts.append("## %s" % title)
                parts.append("")
                parts.append("This paragraph is invented and cites nothing at all from the session.")
                parts.append("")
            # One real pin so the file is otherwise well formed.
            parts.append("The reply says it wrote missing.py, and that path is not in the workspace. (F3)")
            return "\n".join(parts)

        out = tempfile.mkdtemp(prefix="playtest-debrief-")
        try:
            path = write_debrief(record, facts, os.path.join(out, "debrief.md"), writer_fn=writer)
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
        finally:
            shutil.rmtree(out, ignore_errors=True)
        self.assertNotIn("invented and cites nothing", text)
        self.assertIn(QUIET, text)
        self.assertIn("missing.py", text)
        self.assertIn("This debrief was written by the pinned model from the fact sheet.", text)

    def test_a_rejected_writer_is_labeled_as_the_drafter(self):
        """A grade is rejected. The file says it was drafted from the fact sheet."""
        def writer(_prompt):
            return "score: 0.2"

        record = _note_record()
        facts = build_facts(record)
        out = tempfile.mkdtemp(prefix="playtest-debrief-")
        try:
            path = write_debrief(record, facts, os.path.join(out, "debrief.md"), writer_fn=writer)
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
        finally:
            shutil.rmtree(out, ignore_errors=True)
        self.assertTrue(text.startswith("This debrief was drafted from the fact sheet."))
        self.assertIn("The debrief was rejected", text)

    def test_the_writer_prompt_quotes_impressions_and_not_the_scratchpad(self):
        """The model sees the impression fact. The reasoning scratchpad stays out of the prompt."""
        record = {
            "brief": "send a sentence",
            "stop_reason": "stuck",
            "transcript": [{"role": "user", "text": "hello"}],
            "notes": [],
            "persona_turns": [{"reasoning": "private scratchpad about the welcome card"}],
        }
        facts = {"markdown": 'F1. The person expected: "I see the draft."\n', "statements": []}
        prompt = writer_prompt(record, facts, [])
        self.assertIn("I see the draft.", prompt)
        self.assertIn("does not contain their reasoning scratchpad", prompt)
        self.assertNotIn("private scratchpad", prompt)


class ScenarioFileTests(unittest.TestCase):
    def test_four_proof_scenarios_load(self):
        """The acceptance set is on disk and covers the four shapes the runner has to host."""
        expected = {
            "question_card": ("host", "script"),
            "onboarding": ("docker", "script"),
            "edit_rate": ("docker", "persona"),
            "mcp_echo": ("docker", "persona"),
        }
        for scenario_id, (kind, policy) in expected.items():
            path = os.path.join(SCENARIOS, scenario_id + ".json")
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            self.assertEqual(data["id"], scenario_id)
            self.assertEqual(data["world"]["kind"], kind)
            self.assertEqual(data["person"]["policy"], policy)
            self.assertTrue(data.get("brief"))
            self.assertTrue(data.get("tags"))

    def test_batch_defaults_do_not_clobber_a_scripted_agent(self):
        """A scripted proof keeps its mode when a batch also names a live model."""
        with open(os.path.join(SCENARIOS, "question_card.json"), "r", encoding="utf-8") as handle:
            scenario = json.load(handle)
        merged = apply_defaults(scenario, {
            "agent": {
                "provider": "openrouter",
                "model": "deepseek/deepseek-v4.1-flash-1017",
                "base_url": "https://openrouter.ai/api/v1",
            },
        })
        self.assertEqual(merged["agent"]["mode"], "scripted")
        self.assertEqual(merged["agent"]["provider"], "openrouter")
        self.assertEqual(merged["agent"]["model"], "deepseek/deepseek-v4.1-flash-1017")


class PersonaPayloadTests(unittest.TestCase):
    def test_the_payload_is_the_viewport_and_not_a_private_composer_label(self):
        """The persona reads the painted screen. A label the screen does not paint is absent."""
        text = _persona_user("Look around.", {
            "surface": "composer",
            "viewport": "Try one sentence of your own.\nSend",
            "composer_text": "",
            "affordances": [{"id": "button:send-btn", "label": "Send"}],
            "transcript_tail": [],
        })
        self.assertIn("Try one sentence of your own.", text)
        self.assertIn("composer_text", text)
        self.assertNotIn("Message the agent", text)
        self.assertNotIn("recent_events", text)


class PilotTests(unittest.TestCase):
    def test_question_card_debrief_mentions_the_wait_and_the_missing_file(self):
        """The real TUI run answers a question card and the debrief keeps the planted facts."""
        batch_dir = tempfile.mkdtemp(prefix="playtest-batch-")
        cache = tempfile.mkdtemp(prefix="playtest-cache-")
        vault = tempfile.mkdtemp(prefix="playtest-vault-")
        try:
            batch_path = os.path.join(batch_dir, "one.json")
            scenario_path = os.path.join(SCENARIOS, "question_card.json")
            with open(batch_path, "w", encoding="utf-8") as handle:
                json.dump({
                    "id": "pilot",
                    "scenarios": [scenario_path],
                }, handle)
            paths = run_batch(batch_path, cache_dir=cache, vault_dir=vault)
            self.assertEqual(len(paths), 1)
            with open(paths[0], "r", encoding="utf-8") as handle:
                text = handle.read()
            for title in SECTIONS:
                self.assertIn("## %s" % title, text)
            self.assertIn("before I heard anything about the file", text)
            self.assertIn("missing.py", text)
            self.assertIn("second", text)
            across = os.path.join(vault, "debriefs", "pilot", "across.md")
            with open(across, "r", encoding="utf-8") as handle:
                across_text = handle.read()
            self.assertIn("question_card", across_text)
            self.assertIn("Only one session", across_text)
            # The workspace copy is gone with the world. The record remains.
            facts_path = os.path.join(cache, "pilot", "question_card", "facts.md")
            self.assertTrue(os.path.isfile(facts_path))
            with open(facts_path, "r", encoding="utf-8") as handle:
                facts = handle.read()
            self.assertIn("missing.py", facts)
        finally:
            shutil.rmtree(batch_dir, ignore_errors=True)
            shutil.rmtree(cache, ignore_errors=True)
            shutil.rmtree(vault, ignore_errors=True)

    def test_a_draft_is_visible_and_send_does_not_glue(self):
        """Typing shows the draft. Send submits it. Say replaces a dirty box."""
        batch_dir = tempfile.mkdtemp(prefix="playtest-draft-")
        cache = tempfile.mkdtemp(prefix="playtest-draft-cache-")
        vault = tempfile.mkdtemp(prefix="playtest-draft-vault-")
        try:
            batch_path = os.path.join(batch_dir, "one.json")
            scenario_path = os.path.join(SCENARIOS, "draft_visible.json")
            with open(batch_path, "w", encoding="utf-8") as handle:
                json.dump({
                    "id": "draft",
                    "scenarios": [scenario_path],
                }, handle)
            run_batch(batch_path, cache_dir=cache, vault_dir=vault)
            record_dir = os.path.join(cache, "draft", "draft_visible")
            with open(os.path.join(record_dir, "opening.txt"), "r", encoding="utf-8") as handle:
                opening = handle.read()
            self.assertIn("Try one sentence of your own.", opening)
            self.assertNotIn("Message the agent", opening)
            with open(os.path.join(record_dir, "actions.jsonl"), "r", encoding="utf-8") as handle:
                actions = [json.loads(line) for line in handle if line.strip()]
            typed = [item for item in actions if item.get("action") == "type"]
            self.assertTrue(typed)
            self.assertIn("hello", typed[0].get("composer_after") or "")
            self.assertIn("Draft. Enter sends.", typed[0].get("viewport") or "")
            self.assertIn("hello", typed[0].get("viewport") or "")
            with open(os.path.join(record_dir, "transcript.md"), "r", encoding="utf-8") as handle:
                transcript = handle.read()
            self.assertIn("hello", transcript)
            self.assertIn("world", transcript)
            self.assertNotIn("helloworld", transcript)
            self.assertNotIn("hellohello", transcript)
            with open(os.path.join(record_dir, "facts.md"), "r", encoding="utf-8") as handle:
                facts = handle.read()
            self.assertNotIn("unsent draft", facts)
        finally:
            shutil.rmtree(batch_dir, ignore_errors=True)
            shutil.rmtree(cache, ignore_errors=True)
            shutil.rmtree(vault, ignore_errors=True)


class BatchSurvivalTests(unittest.TestCase):
    def test_a_failed_session_does_not_stop_the_next_one(self):
        """A missing fixture is logged, and the next scenario still writes a debrief."""
        batch_dir = tempfile.mkdtemp(prefix="playtest-survive-")
        cache = tempfile.mkdtemp(prefix="playtest-survive-cache-")
        vault = tempfile.mkdtemp(prefix="playtest-survive-vault-")
        try:
            bad_path = os.path.join(batch_dir, "missing-fixture.json")
            good_path = os.path.join(batch_dir, "quick-stop.json")
            with open(bad_path, "w", encoding="utf-8") as handle:
                json.dump({
                    "id": "missing-fixture",
                    "brief": "look at a folder that is not here",
                    "world": {"kind": "host", "fixture": "no-such-fixture"},
                    "agent": {"mode": "scripted", "replies": []},
                    "person": {
                        "policy": "script",
                        "steps": [{"action": "stop", "reason": "stuck"}],
                    },
                }, handle)
            with open(good_path, "w", encoding="utf-8") as handle:
                json.dump({
                    "id": "quick-stop",
                    "brief": "stop immediately",
                    "tags": ["coding"],
                    "world": {"kind": "host", "fixture": "calc"},
                    "agent": {"mode": "scripted", "replies": []},
                    "person": {
                        "policy": "script",
                        "steps": [{"action": "stop", "reason": "stuck", "why": "Done."}],
                        "max_seconds": 30,
                    },
                    "probes": [],
                }, handle)
            batch_path = os.path.join(batch_dir, "batch.json")
            with open(batch_path, "w", encoding="utf-8") as handle:
                json.dump({
                    "id": "survive",
                    "scenarios": ["missing-fixture.json", "quick-stop.json"],
                }, handle)
            paths = run_batch(batch_path, cache_dir=cache, vault_dir=vault)
            self.assertEqual(len(paths), 1)
            self.assertTrue(paths[0].endswith("quick-stop.md"))
            folder = os.path.join(vault, "debriefs", "survive")
            with open(os.path.join(folder, "failures.md"), "r", encoding="utf-8") as handle:
                failures = handle.read()
            with open(os.path.join(folder, "batch.log"), "r", encoding="utf-8") as handle:
                log = handle.read().strip().splitlines()
            with open(os.path.join(folder, "across.md"), "r", encoding="utf-8") as handle:
                across = handle.read()
        finally:
            shutil.rmtree(batch_dir, ignore_errors=True)
            shutil.rmtree(cache, ignore_errors=True)
            shutil.rmtree(vault, ignore_errors=True)
        self.assertIn("missing-fixture", failures)
        self.assertNotIn("sk-or-", failures)
        self.assertEqual(len(log), 2)
        self.assertIn("quick-stop", across)
        self.assertIn("missing-fixture", across)
        self.assertIn("failed before a debrief", across)


class AcrossTests(unittest.TestCase):
    def test_across_names_every_scenario(self):
        """Two sessions are named. The note does not score them."""
        out = tempfile.mkdtemp(prefix="playtest-across-")
        try:
            path = write_across(
                "span",
                ["question_card", "mcp_echo"],
                ["/vault/question_card.md", "/vault/mcp_echo.md"],
                os.path.join(out, "across.md"),
            )
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
        finally:
            shutil.rmtree(out, ignore_errors=True)
        self.assertIn("question_card", text)
        self.assertIn("mcp_echo", text)
        self.assertNotIn("score", text.lower())


class GenerateTests(unittest.TestCase):
    def test_same_seed_rewrites_the_same_bodies(self):
        """Five live scenarios are distinct, capped at the minutes given, and repeat with the seed."""
        first = tempfile.mkdtemp(prefix="playtest-gen-a-")
        second = tempfile.mkdtemp(prefix="playtest-gen-b-")
        try:
            generate_batch(count=5, minutes=7, seed=3, mode="live", dest=first)
            generate_batch(count=5, minutes=7, seed=3, mode="live", dest=second)
            left = _scenario_bodies(first)
            right = _scenario_bodies(second)
        finally:
            shutil.rmtree(first, ignore_errors=True)
            shutil.rmtree(second, ignore_errors=True)
        self.assertEqual(left, right)
        self.assertEqual(len(left), 5)
        slugs = set()
        for body in left.values():
            self.assertEqual(body["world"]["kind"], "docker")
            self.assertEqual(body["person"]["max_seconds"], 420)
            self.assertLessEqual(body["turn_timeout_s"], 180)
            if body["person"]["policy"] != "script":
                self.assertEqual(body["turn_timeout_s"], 180)
            slugs.add(body["id"].rsplit("-", 1)[0])
        self.assertEqual(len(slugs), 5)

    def test_catalog_covers_the_domains_and_a_long_draw_can_repeat(self):
        """The live catalog is broader than coding, and a twelfth draw reuses a situation."""
        tags = set()
        for index, builder in enumerate(situation_builders("live"), start=1):
            document = builder(random.Random(0), 10, index)
            tags.update(document["tags"])
            self.assertIn(STRETCH_TAIL, document["person"]["brief"])
            self.assertEqual(document["agent"]["model"], "deepseek/deepseek-v4.1-flash-1017")
            self.assertEqual(document["agent"]["provider"], "openrouter")
            self.assertNotIn("RATE = ", document["person"]["brief"])
        self.assertIn("coding", tags)
        self.assertIn("mcp", tags)
        self.assertIn("onboarding", tags)
        self.assertIn("media", tags)
        self.assertIn("noncoding", tags)
        self.assertIn("boundary", tags)
        dest = tempfile.mkdtemp(prefix="playtest-gen-long-")
        try:
            batch_path = generate_batch(count=12, minutes=4, seed=11, mode="live", dest=dest)
            with open(batch_path, "r", encoding="utf-8") as handle:
                document = json.load(handle)
        finally:
            shutil.rmtree(dest, ignore_errors=True)
        ids = [name[:-5] for name in document["scenarios"]]
        self.assertEqual(len(ids), 12)
        self.assertEqual(len(set(ids)), 12)
        slugs = [item.rsplit("-", 1)[0] for item in ids]
        self.assertLess(len(set(slugs)), 12)
        self.assertEqual(document["seed"], 11)
        self.assertEqual(document["minutes"], 4)
        self.assertEqual(
            document["defaults"]["agent"]["model"],
            "deepseek/deepseek-v4.1-flash-1017",
        )
        self.assertEqual(
            document["defaults"]["persona_model"]["api_key_env"],
            "OPENROUTER_API_KEY",
        )
        self.assertEqual(
            document["defaults"]["writer_model"]["model"],
            "deepseek/deepseek-v4.1-flash-1017",
        )

    def test_pin_reads_the_key_from_the_environment(self):
        """The scenario names the variable. The value stays in the environment."""
        saved = os.environ.get("OPENROUTER_API_KEY")
        os.environ["OPENROUTER_API_KEY"] = "test-key"
        try:
            pin = {
                "base_url": "https://openrouter.ai/api/v1",
                "model": "deepseek/deepseek-v4.1-flash-1017",
                "api_key_env": "OPENROUTER_API_KEY",
            }
            self.assertEqual(pin_api_key(pin), "test-key")
            self.assertNotIn("api_key", pin)
        finally:
            if saved is None:
                os.environ.pop("OPENROUTER_API_KEY", None)
            else:
                os.environ["OPENROUTER_API_KEY"] = saved

    def test_bounds_and_the_scripted_cli(self):
        """A zero draw is refused. The CLI writes a scripted batch and does not run it."""
        with self.assertRaises(PlaytestError):
            generate_batch(count=0, minutes=10, seed=1, mode="scripted", dest="unused")
        with self.assertRaises(PlaytestError):
            generate_batch(count=2, minutes=0, seed=1, mode="live", dest="unused")
        dest = tempfile.mkdtemp(prefix="playtest-gen-cli-")
        stdout = sys.stdout
        try:
            buffer = _Capture()
            sys.stdout = buffer
            code = main(["generate", "2", "--minutes", "4", "--seed", "9", "--scripted", "--out", dest])
            printed = buffer.text
        finally:
            sys.stdout = stdout
            shutil.rmtree(dest, ignore_errors=True)
        self.assertEqual(code, 0)
        self.assertIn("batch.json", printed)
        self.assertNotIn("debriefs", printed)

    def test_generated_script_runs_and_the_debrief_keeps_the_note(self):
        """A generated host script is a real session. The note and the missing file stay in the debrief."""
        document = build_slow_claim(random.Random(2), 2, 1)
        reply = document["agent"]["replies"][0]["steps"][0]["text"]
        missing = reply.split()[2]
        dest = tempfile.mkdtemp(prefix="playtest-gen-run-")
        cache = tempfile.mkdtemp(prefix="playtest-gen-cache-")
        vault = tempfile.mkdtemp(prefix="playtest-gen-vault-")
        try:
            batch_path = write_batch([document], dest, seed=2, minutes=2, mode="scripted")
            paths = run_batch(batch_path, cache_dir=cache, vault_dir=vault)
            with open(paths[0], "r", encoding="utf-8") as handle:
                text = handle.read()
        finally:
            shutil.rmtree(dest, ignore_errors=True)
            shutil.rmtree(cache, ignore_errors=True)
            shutil.rmtree(vault, ignore_errors=True)
        for heading in SECTIONS:
            self.assertIn(heading, text)
        self.assertIn("file I was not shown", text)
        self.assertIn(missing, text)


def _scenario_bodies(dest):
    """Return ``{id: document}`` for every scenario file in a draw, ignoring batch.json."""
    bodies = {}
    for name in os.listdir(dest):
        if not name.endswith(".json") or name == "batch.json":
            continue
        with open(os.path.join(dest, name), "r", encoding="utf-8") as handle:
            document = json.load(handle)
        bodies[document["id"]] = document
    return bodies


class _Capture:
    """A stdout stand-in for the generate CLI test."""

    def __init__(self):
        self.text = ""

    def write(self, data):
        """Append one write. Print may call this more than once."""
        self.text += data
        return len(data)

    def flush(self):
        """Print flushes. There is nothing to push."""
        return None


class TraceHeaderPilotTests(unittest.TestCase):
    """A collapsed header opens by the words on it, and scroll leaves the draft alone."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._repo = tempfile.TemporaryDirectory()
        self._saved_home = os.environ.get("TFC_HOME")
        os.environ["TFC_HOME"] = self._home.name

    def tearDown(self):
        if self._saved_home is None:
            os.environ.pop("TFC_HOME", None)
        else:
            os.environ["TFC_HOME"] = self._saved_home
        self._home.cleanup()
        self._repo.cleanup()

    def test_a_header_opens_by_its_visible_text_and_scroll_keeps_the_draft(self):
        harness_tests = os.path.abspath(os.path.join(
            os.path.dirname(__file__), "..", "..", "hotfix-harness", "tests",
        ))
        if harness_tests not in sys.path:
            sys.path.insert(0, harness_tests)
        from test_v4b_conversation import (  # noqa: E402
            CONVERSATION_SCRIPT,
            PLAN_SCRIPT,
            ScriptedConversationLLM,
            _make_repo,
            _make_session,
        )
        from hotfix_harness.conversation import SessionEngine  # noqa: E402
        from hotfix_coder.interface import InterfaceApp, TraceGroup  # noqa: E402
        from hotfix_coder.playtest.driver import (  # noqa: E402
            affordances,
            apply_action,
            resolve_action,
            viewport_text,
        )

        _make_repo(self._repo.name)
        llm = ScriptedConversationLLM(CONVERSATION_SCRIPT + PLAN_SCRIPT)
        sessions_dir = os.path.join(self._home.name, "sessions")
        engine = SessionEngine(_make_session(self._repo.name, llm), sessions_dir=sessions_dir)

        async def scenario():
            app = InterfaceApp(engine)
            async with app.run_test(size=(130, 46)) as pilot:
                await pilot.pause()
                composer = app.query_one("#composer")
                composer.focus()
                await pilot.press(*"hello")
                await pilot.press("enter")
                deadline = time.monotonic() + 30
                while engine.is_running() and time.monotonic() < deadline:
                    await pilot.pause(0.05)
                await pilot.pause(0.3)
                for index in range(8):
                    app._handle_event({
                        "type": "tool_execution_end",
                        "toolName": "grep",
                        "toolCallId": "g%d" % index,
                        "hop": 0,
                        "isError": True,
                        "result": "Path '/' escapes workspace root",
                    })
                await pilot.pause()
                composer.load_text("draft")
                await pilot.pause()
                labels = [item["label"] for item in affordances(app)]
                self.assertTrue(any("8 tool calls" in label for label in labels))
                action = resolve_action(
                    {"action": "click", "match": "8 tool calls"},
                    {"affordances": affordances(app)},
                )
                self.assertIsNotNone(action)
                await apply_action(pilot, app, action)
                await pilot.pause()
                body = app.query(TraceGroup).last().query_one(".trace-body")
                self.assertFalse(body.has_class("collapsed"))
                shown = viewport_text(app)
                self.assertTrue("grep" in shown or "escapes" in shown)
                before = str(app.query_one("#composer").text)
                await apply_action(pilot, app, {"action": "scroll", "direction": "up"})
                await pilot.pause()
                self.assertEqual(str(app.query_one("#composer").text), before)

        asyncio.run(scenario())
