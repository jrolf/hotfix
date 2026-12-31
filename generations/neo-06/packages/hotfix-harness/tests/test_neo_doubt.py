"""The doubt meter scores observable friction and stays quiet on a clean turn."""

import os
import unittest

from hotfix_harness.neo.profile import DEFAULT_DOUBT_WEIGHTS
from hotfix_harness.plays.doubt import doubt_now, new_doubt_state, note_close, note_step


def _step(tools=None, wrote_paths=None, notices=None):
    """Return one step facts dict."""
    return {
        "tools": list(tools or []),
        "wrote_paths": list(wrote_paths or []),
        "notices": list(notices or []),
    }


class NeoDoubtTests(unittest.TestCase):
    """A question stays at 0. Trouble raises doubt. Reasons stay plain."""

    def test_a_question_with_no_write_stays_at_zero(self):
        """A turn that never writes never becomes real work."""
        state = new_doubt_state()
        note_step(state, _step(tools=[{"name": "file_read", "ok": True, "path": "README.md"}]))
        value, reasons = doubt_now(state, DEFAULT_DOUBT_WEIGHTS)
        self.assertEqual(value, 0.0)
        self.assertEqual(reasons, [])

    def test_one_write_with_a_clean_existing_test_stays_under_spark(self):
        """A one-line edit that an existing test confirms stays under 0.15."""
        state = new_doubt_state()
        note_step(state, _step(
            tools=[{"name": "file_edit", "ok": True, "path": "app.py"}],
            wrote_paths=["app.py"],
        ))
        note_step(state, _step(tools=[{"name": "shell", "ok": True, "exit_code": 0}]))
        note_close(state, {
            "ran_after_last_write": True,
            "last_run_ok": True,
            "files_changed": 1,
            "existing_test_ran_clean": True,
        })
        value, _reasons = doubt_now(state, DEFAULT_DOUBT_WEIGHTS)
        self.assertLess(value, 0.15)

    def test_three_rewrites_and_a_failed_run_cross_flame(self):
        """Three rewrites and a failed run cross 0.50."""
        state = new_doubt_state()
        note_step(state, _step(wrote_paths=["solution.py"], tools=[{"name": "file_write", "ok": True, "path": "solution.py"}]))
        for _ in range(3):
            note_step(state, _step(wrote_paths=["solution.py"], tools=[{"name": "file_edit", "ok": True, "path": "solution.py"}]))
        note_step(state, _step(tools=[{"name": "shell", "ok": False, "exit_code": 1}]))
        value, reasons = doubt_now(state, DEFAULT_DOUBT_WEIGHTS)
        self.assertGreaterEqual(value, 0.50)
        self.assertTrue(any("rewrites of solution.py" in phrase for phrase in reasons))

    def test_every_weight_name_is_used(self):
        """The meter reads every weight the surface names."""
        path = os.path.join(os.path.dirname(__file__), "..", "src", "hotfix_harness", "plays", "doubt.py")
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        for name in DEFAULT_DOUBT_WEIGHTS:
            self.assertIn('"%s"' % name, text)

    def test_reasons_are_plain_phrases(self):
        """Reasons are short plain phrases, not codes."""
        state = new_doubt_state()
        note_step(state, _step(wrote_paths=["solution.py"]))
        note_step(state, _step(wrote_paths=["solution.py"]))
        _value, reasons = doubt_now(state, DEFAULT_DOUBT_WEIGHTS)
        self.assertTrue(reasons)
        for phrase in reasons:
            self.assertNotIn("_", phrase)
            self.assertTrue(phrase[0].islower() or phrase[0].isdigit())


if __name__ == "__main__":
    unittest.main()
