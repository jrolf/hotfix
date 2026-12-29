"""Evidence search and replay scenario rebuilding.

These tests use a temporary record folder. They do not mount the app,
start Docker, or call a model.
"""

import json
import os
import tempfile
import unittest

from hotfix_coder.playtest.evidence import search_record
from hotfix_coder.playtest.replay import scenario_from_record


def _write(path, text):
    """Write one text file, creating the parent folder."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class EvidenceSearchTests(unittest.TestCase):
    def test_search_finds_on_screen_transcript_only_neither_and_regex(self):
        """The four search cases stay distinct."""
        root = tempfile.mkdtemp(prefix="playtest-evidence-")
        try:
            on_screen = os.path.join(root, "on-screen")
            _write(os.path.join(on_screen, "steps", "001.txt"), "Can't pop screen\n")
            _write(os.path.join(on_screen, "transcript.md"), "nothing here\n")
            found = search_record(on_screen, "pop screen")
            self.assertEqual(found["on_screen"], [1])
            self.assertFalse(found["in_transcript"])

            transcript_only = os.path.join(root, "transcript-only")
            _write(os.path.join(transcript_only, "screen.txt"), "composer\n")
            _write(os.path.join(transcript_only, "transcript.md"), "Stopped before finishing\n")
            found = search_record(transcript_only, "Stopped before finishing")
            self.assertEqual(found["on_screen"], [])
            self.assertTrue(found["in_transcript"])

            neither = os.path.join(root, "neither")
            _write(os.path.join(neither, "screen.txt"), "composer\n")
            _write(os.path.join(neither, "transcript.md"), "hello\n")
            found = search_record(neither, "missing words here")
            self.assertEqual(found["on_screen"], [])
            self.assertFalse(found["in_transcript"])

            regexed = os.path.join(root, "regex")
            _write(os.path.join(regexed, "opening.txt"), "ScreenStackError: Can't pop\n")
            found = search_record(regexed, "/ScreenStackError/")
            self.assertEqual(found["on_screen"], [0])
        finally:
            for dirpath, dirnames, filenames in os.walk(root, topdown=False):
                for name in filenames:
                    os.remove(os.path.join(dirpath, name))
                for name in dirnames:
                    os.rmdir(os.path.join(dirpath, name))
            os.rmdir(root)


class ReplayBuildTests(unittest.TestCase):
    def test_scenario_from_record_builds_both_forms(self):
        """A live rebuild keeps the agent. A scripted rebuild uses the transcript."""
        root = tempfile.mkdtemp(prefix="playtest-replay-")
        try:
            scenario = {
                "id": "sample",
                "world": {"kind": "docker", "fixture": "calc"},
                "agent": {"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash-1017"},
                "person": {"policy": "persona", "brief": "ask"},
            }
            _write(os.path.join(root, "scenario.json"), json.dumps(scenario))
            rows = [
                {"action": "say", "text": "hello there friend"},
                {"action": "note", "text": "slow"},
                {"action": "click", "match": "Send", "cell": "1,2"},
                {"action": "paste_key"},
                {"action": "stop", "reason": "goal_met"},
            ]
            with open(os.path.join(root, "actions.jsonl"), "w", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(json.dumps(row) + "\n")
            _write(
                os.path.join(root, "transcript.md"),
                "# Transcript\n\n**Person.** hello there friend\n\n**Hotfix.** Hello back.\n",
            )
            live = scenario_from_record(root, scripted=False)
            self.assertEqual(live["person"]["policy"], "script")
            actions = [step["action"] for step in live["person"]["steps"]]
            self.assertEqual(actions, ["say", "click", "paste_key", "stop"])
            self.assertEqual(live["person"]["steps"][1]["match"], "Send")
            self.assertNotIn("cell", live["person"]["steps"][1])
            self.assertEqual(live["agent"]["provider"], "openrouter")

            scripted = scenario_from_record(root, scripted=True)
            self.assertEqual(scripted["world"]["kind"], "host")
            self.assertEqual(scripted["agent"]["mode"], "scripted")
            self.assertEqual(scripted["agent"]["replies"][0]["match"], "hello there friend")
            self.assertEqual(scripted["agent"]["replies"][0]["steps"][0]["text"], "Hello back.")
        finally:
            for dirpath, dirnames, filenames in os.walk(root, topdown=False):
                for name in filenames:
                    os.remove(os.path.join(dirpath, name))
                for name in dirnames:
                    os.rmdir(os.path.join(dirpath, name))
            os.rmdir(root)
