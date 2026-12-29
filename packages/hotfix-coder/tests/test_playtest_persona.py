"""Persona memory, clip markers, interview role, and animation-proof screens.

These tests call pure helpers. They do not mount the app, start Docker, or
call a model.
"""

import json
import unittest

from hotfix_coder.playtest.driver import _clip_marked, reduce_actions, repeat_warning
from hotfix_coder.playtest.findings import _false_cutoff
from hotfix_coder.playtest.policies import PERSONA_SYSTEM, PersonaPolicy
from hotfix_coder.playtest.screen import comparable_text, stable_text


class RecentActionTests(unittest.TestCase):
    def test_reduce_actions_keeps_the_short_memory_fields(self):
        """A click that changed nothing is remembered as nothing changed."""
        rows = [
            {"action": "click", "match": "Send", "dead_end": True},
            {"action": "click", "match": "Missing", "invalid": True},
            {"action": "note", "text": "x" * 90},
            {"action": "say", "text": "hello", "dead_end": False},
        ]
        reduced = reduce_actions(rows, limit=12)
        self.assertEqual(reduced[0]["result"], "nothing changed")
        self.assertEqual(reduced[1]["result"], "not on screen")
        self.assertEqual(reduced[2]["action"], "note")
        self.assertEqual(len(reduced[2]["what"]), 80)
        self.assertEqual(reduced[3]["what"], "hello")

    def test_repeat_warning_fires_after_three_dead_ends(self):
        """Three identical product actions that changed nothing produce the warning."""
        rows = [
            {"action": "click", "match": "Send", "dead_end": True},
            {"action": "click", "match": "Send", "dead_end": True},
            {"action": "click", "match": "Send", "dead_end": True},
        ]
        warning = repeat_warning(rows)
        self.assertIn("three times", warning)
        rows[-1]["dead_end"] = False
        self.assertEqual(repeat_warning(rows), "")


class ClipAndInterviewTests(unittest.TestCase):
    def test_clip_marker_names_the_missing_characters(self):
        """A clipped reply ends with the playtest marker, not an ellipsis."""
        text = "a" * 20
        clipped = _clip_marked(text, 10)
        self.assertTrue(clipped.startswith("a" * 10))
        self.assertIn("[clipped by the playtest: 10 more characters]", clipped)
        self.assertEqual(_clip_marked("short", 10), "short")

    def test_interview_prompt_says_the_model_was_the_person(self):
        """The interview system line names the user role, and the payload carries your_actions."""
        seen = []

        def complete(messages):
            seen.append(messages)
            return '{"got_it": "yes", "hesitated": "", "expected": "", "better": ""}'

        policy = PersonaPolicy(complete, brief="try the app", max_turns=2, max_seconds=30)
        observation = {
            "surface": "composer",
            "viewport": "hello",
            "your_actions": [{"action": "say", "what": "hello", "result": "screen changed"}],
            "recent_actions": [],
        }
        policy.interview(observation)
        system = seen[0][0]["content"]
        user = seen[0][1]["content"]
        self.assertIn("You were the person using the Hotfix Coder app.", system)
        self.assertIn("you, the person", user)
        self.assertIn("your_actions", user)
        self.assertIn("recent_actions", PERSONA_SYSTEM)

    def test_false_cutoff_drops_a_claim_made_on_a_clipped_observation(self):
        """A cut-off claim is ignored when that step's observation carried the clip marker."""
        record = {
            "persona_turns": [{
                "observation": {
                    "transcript_tail": [{
                        "role": "agent",
                        "text": "hello[clipped by the playtest: 12 more characters]",
                    }],
                },
            }],
        }
        self.assertTrue(_false_cutoff("The reply was cut off.", record))


class StableTextTests(unittest.TestCase):
    def test_waiting_lines_that_differ_only_in_animation_match(self):
        """Scramble glyphs, dots, and seconds do not make two waiting lines different."""
        early = "   \u2502  3f         Thinking.    4s        \u25a0 Stop  esc"
        late = "   \u2502  0a1b\u280b\u2819\u2592c4d Thinking...  12s       \u25a0 Stop  esc"
        self.assertEqual(stable_text(early), stable_text(late))
        # Motion off paints no cells, and its counter still ticks.
        self.assertEqual(stable_text("  \u2502  Thinking...  9s"), stable_text("  \u2502  Thinking...  10s"))

    def test_a_named_step_ignores_its_counter_but_not_its_name(self):
        """The live row names the step. Its seconds are noise and its name is not."""
        first = "  \u2502  0a1b2c3d4e Running: pytest -q  2s"
        later = "  \u2502  ffffffffff Running: pytest -q  42s"
        other = "  \u2502  0a1b2c3d4e Editing cafe.py  2s"
        self.assertEqual(stable_text(first), stable_text(later))
        self.assertNotEqual(stable_text(first), stable_text(other))
        self.assertIn("cafe.py", stable_text(other))

    def test_ordinary_lines_are_left_alone(self):
        """A sentence that mentions seconds, or Thinking, is not the live row."""
        for line in ("  \u2502  The run took 12s in total.", "Thinking about calc", "  \u2570\u2500 \u2713 Done 12s \u00b7"):
            self.assertEqual(stable_text(line), line)

    def test_comparable_text_folds_the_header_clock(self):
        """Two screens that differ only in painted clocks compare equal."""
        left = "Hotfix Coder  21:13:35  NEO-04B\nYOU 2026-12-28 21:13:34"
        right = "Hotfix Coder  21:13:38  NEO-04B\nYOU 2026-12-28 21:13:37"
        self.assertEqual(comparable_text(left), comparable_text(right))
        self.assertNotEqual(comparable_text(left), comparable_text("Hotfix Coder  21:13:35  NEO-04A\nYOU 2026-12-28 21:13:34"))
