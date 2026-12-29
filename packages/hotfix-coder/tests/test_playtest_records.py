"""Playtest record helpers: error text, control names, and the manifest field.

These tests use fake objects and a temporary folder. They do not mount the
app, start Docker, or call a model.
"""

import json
import os
import tempfile
import unittest
from types import SimpleNamespace

from hotfix_coder.playtest.facts import append_jsonl_row, build_facts, write_record
from hotfix_coder.playtest.screen import control_name, ui_error_texts


class ErrorTextTests(unittest.TestCase):
    def test_ui_error_texts_keeps_the_last_line_and_scrubs_a_secret(self):
        """A fake app log yields the exception line, and an sk- token is gone."""
        trace = (
            "Traceback (most recent call last):\n"
            "  File \"app.py\", line 1, in boom\n"
            "RuntimeError: picker failed with sk-or-v1-abcdefghijk\n"
        )
        app = SimpleNamespace(_logs=[
            {"kind": "info", "message": "opened"},
            {"kind": "ui_error", "message": trace},
        ])
        rows = ui_error_texts(app)
        self.assertEqual(len(rows), 1)
        self.assertIn("RuntimeError: picker failed", rows[0])
        self.assertNotIn("sk-or-v1-abcdefghijk", rows[0])
        self.assertIn("[redacted]", rows[0])

    def test_control_name_adds_the_id_when_the_widget_has_one(self):
        """A named button is Class#id. A widget with no id is just the class."""
        class Button:
            def __init__(self, ident):
                self.id = ident

        class Static:
            id = None

        self.assertEqual(control_name(Button("neo-save-btn")), "Button#neo-save-btn")
        self.assertEqual(control_name(Static()), "Static")
        self.assertEqual(control_name(None), "")


class ManifestRecordTests(unittest.TestCase):
    def test_manifest_stores_ui_error_texts_and_facts_name_the_last_line(self):
        """The written manifest carries the excerpts, and the fact sheet quotes the last line."""
        record = {
            "scenario_id": "broken",
            "stop_reason": "goal_met",
            "elapsed_s": 1,
            "turns": 0,
            "events": [],
            "actions": [],
            "notes": [],
            "transcript": [],
            "probes": [],
            "changed_files": [],
            "ui_errors": 1,
            "ui_error_texts": ["Traceback\nScreenStackError: Can't pop screen"],
        }
        facts = build_facts(record)
        sentences = [item["text"] for item in facts["statements"]]
        self.assertTrue(any(text.startswith("The interface error was:") for text in sentences))
        self.assertTrue(any("ScreenStackError: Can't pop screen" in text for text in sentences))
        folder = tempfile.mkdtemp(prefix="playtest-manifest-")
        try:
            write_record(record, facts, folder)
            with open(os.path.join(folder, "manifest.json"), "r", encoding="utf-8") as handle:
                manifest = json.load(handle)
        finally:
            for name in os.listdir(folder):
                os.remove(os.path.join(folder, name))
            os.rmdir(folder)
        self.assertEqual(manifest["ui_errors"], 1)
        self.assertEqual(manifest["ui_error_texts"], record["ui_error_texts"])

    def test_append_jsonl_row_writes_one_line_at_a_time(self):
        """A crash can still read the rows that were appended before the rewrite."""
        folder = tempfile.mkdtemp(prefix="playtest-append-")
        path = os.path.join(folder, "actions.jsonl")
        try:
            append_jsonl_row(path, {"action": "say", "text": "hello"})
            append_jsonl_row(path, {"action": "stop", "reason": "goal_met"})
            with open(path, "r", encoding="utf-8") as handle:
                lines = [json.loads(line) for line in handle if line.strip()]
        finally:
            if os.path.isfile(path):
                os.remove(path)
            os.rmdir(folder)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["text"], "hello")
        self.assertEqual(lines[1]["action"], "stop")
