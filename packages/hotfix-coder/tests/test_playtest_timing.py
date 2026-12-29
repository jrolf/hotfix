"""Stop caps, stop detail, and reply timings.

These tests use hand-built records and a persona policy with a canned
complete function. They do not mount the app, start Docker, or call a model.
"""

import unittest

from hotfix_coder.playtest.driver import _stop_detail
from hotfix_coder.playtest.facts import reply_times
from hotfix_coder.playtest.policies import PersonaPolicy


class CapReasonTests(unittest.TestCase):
    def test_turn_cap_and_time_cap_are_separate_reasons(self):
        """A used-up turn budget is turn_cap. A used-up clock is time_cap."""
        policy = PersonaPolicy(lambda messages: '{"action": "wait"}', brief="x", max_turns=0, max_seconds=30)
        action = policy.next({"surface": "composer", "viewport": ""})
        self.assertEqual(action["reason"], "turn_cap")
        policy = PersonaPolicy(lambda messages: '{"action": "wait"}', brief="x", max_turns=4, max_seconds=0)
        action = policy.next({"surface": "composer", "viewport": ""})
        self.assertEqual(action["reason"], "time_cap")

    def test_stop_detail_is_progressing_or_stalled(self):
        """A recent screen change is progressing. Three dead ends are stalled."""
        progressing = [
            {"action": "click", "match": "Send", "dead_end": True},
            {"action": "say", "text": "hello", "dead_end": False},
        ]
        self.assertEqual(_stop_detail(progressing), "progressing")
        stalled = [
            {"action": "click", "match": "Send", "dead_end": True},
            {"action": "click", "match": "Send", "dead_end": True},
            {"action": "click", "match": "Send", "dead_end": True},
        ]
        self.assertEqual(_stop_detail(stalled), "stalled")


class ReplyTimeTests(unittest.TestCase):
    def test_reply_times_measure_from_the_person_message(self):
        """First text and turn end are seconds after the matching Send."""
        events = [
            {"type": "hotfix_user_message", "elapsed_s": 2.0, "text": "hello"},
            {"type": "message_update", "channel": "thinking", "elapsed_s": 2.4},
            {"type": "message_update", "channel": "text", "elapsed_s": 5.1},
            {"type": "hotfix_turn_result", "elapsed_s": 16.0},
            {"type": "hotfix_user_message", "elapsed_s": 20.0, "text": "again"},
            {"type": "message_update", "channel": "text", "elapsed_s": 21.5},
            {"type": "hotfix_turn_result", "elapsed_s": 24.0},
        ]
        rows = reply_times(events)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["first_text_s"], 3.1)
        self.assertEqual(rows[0]["finished_s"], 14.0)
        self.assertEqual(rows[1]["first_text_s"], 1.5)
        self.assertEqual(rows[1]["finished_s"], 4.0)
