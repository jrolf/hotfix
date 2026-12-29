"""Click scoring and the playtest harness opener.

These tests use class names and function signatures. They do not mount the
app, start Docker, or call a model.
"""

import inspect
import unittest

from hotfix_coder.playtest.driver import _opener
from hotfix_coder.playtest.screen import click_score, find_all_text, find_text


class ClickScoreTests(unittest.TestCase):
    def test_a_button_beats_chat_text_with_the_same_words(self):
        """A control scores higher than plain text, so the click prefers the button."""
        self.assertGreater(click_score(["Button"]), click_score(["Static"]))
        self.assertEqual(click_score(["Static", "Button"]), 2)
        self.assertEqual(click_score(["Static"], own_click_handler=True), 1)
        self.assertEqual(click_score(["Static"]), 0)

    def test_a_tie_keeps_the_first_match(self):
        """Equal scores keep the earlier cell, which is what find_text already returns."""
        viewport = "Model deepseek\nclick Model here\n"
        cells = find_all_text(viewport, "Model")
        self.assertEqual(len(cells), 2)
        self.assertEqual(find_text(viewport, "Model"), cells[0])
        scores = [click_score(["Static"]), click_score(["Static"])]
        best = cells[0]
        best_score = -1
        for cell, score in zip(cells, scores):
            if score > best_score:
                best_score = score
                best = cell
        self.assertEqual(best, cells[0])


class OpenerTests(unittest.TestCase):
    def test_the_opener_accepts_workspace_as_a_keyword(self):
        """The app calls open_engine(..., workspace=...). The playtest opener must accept that name."""
        live = _opener({"agent": {"provider": "openrouter"}}, "/tmp/work")
        scripted = _opener({"agent": {"mode": "scripted"}}, "/tmp/work")
        for opener in (live, scripted):
            names = inspect.signature(opener).parameters
            self.assertIn("workspace", names)
            self.assertIn("resume", names)
            self.assertIn("carry", names)
            self.assertIn("session_id", names)
