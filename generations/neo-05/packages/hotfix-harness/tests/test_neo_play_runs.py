"""Scout, review, race, and draft with scripted fakes. No network."""

import os
import tempfile
import unittest

from hotfix_harness.plays.draft import run_draft
from hotfix_harness.plays.race import run_race
from hotfix_harness.plays.review import run_review
from hotfix_harness.plays.scout import run_scout


class PlayRunTests(unittest.TestCase):
    """Each play has a switch, a signature event, and a scripted path."""

    def test_scout_merges_findings_and_emits_the_play_event(self):
        events = []
        result = run_scout(
            "fix the parser",
            ["lexer", "parser"],
            lambda part: "saw %s" % part,
            emit=events.append,
            policy={"play_scout": True},
        )
        self.assertTrue(result["ok"])
        self.assertIn("saw lexer", result["brief"])
        self.assertIn("saw parser", result["brief"])
        self.assertEqual(events[0]["type"], "hotfix_play")
        self.assertEqual(events[0]["play"], "scout")

    def test_scout_refuses_when_the_switch_is_off(self):
        result = run_scout("task", ["a"], lambda part: part, policy={"play_scout": False})
        self.assertFalse(result["ok"])

    def test_review_in_shadow_records_and_changes_nothing(self):
        events = []
        result = run_review(
            "task",
            "diff",
            lambda task, diff: "would reopen",
            emit=events.append,
            policy={"play_review": True, "assurance_authority": "shadow"},
        )
        self.assertEqual(result["authority"], "shadow")
        self.assertFalse(result["changed"])
        self.assertEqual(events[0]["play"], "review")

    def test_race_applies_the_visible_check_winner_only_after_selection(self):
        root = tempfile.mkdtemp()
        path = os.path.join(root, "solution.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("x = 0\n")

        def lose(cwd):
            with open(os.path.join(cwd, "solution.py"), "w", encoding="utf-8") as handle:
                handle.write("x = 1\n")
            return {"visible": False}

        def win(cwd):
            with open(os.path.join(cwd, "solution.py"), "w", encoding="utf-8") as handle:
                handle.write("x = 2\n")
            return {"visible": True}

        events = []
        result = run_race(
            root,
            [{"name": "a", "work": lose}, {"name": "b", "work": win}],
            emit=events.append,
            policy={"play_race": True},
        )
        with open(path, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "x = 2\n")
        self.assertEqual(result["winner"]["name"], "b")
        self.assertEqual(events[0]["play"], "race")

    def test_draft_ranks_strategies(self):
        events = []
        result = run_draft(
            "task",
            2,
            lambda index: "strategy %d" % index,
            lambda strategies: strategies[-1],
            emit=events.append,
            policy={"play_draft": True},
        )
        self.assertEqual(result["winner"], "strategy 1")
        self.assertEqual(events[0]["play"], "draft")


if __name__ == "__main__":
    unittest.main()
