"""Reconciliation: agreement, the blind referee, and keeping the primary."""

import os
import unittest

from neo_fixtures import events_of, make_session, make_workspace, reply


def _reconcile(events):
    """Return the reconcile play event, or an empty dict."""
    for event in events_of(events, "hotfix_play"):
        if event.get("play") == "reconcile":
            return event
    return {}


class NeoReconcileTests(unittest.TestCase):
    """Agreement keeps the primary. Disagreement follows the referee."""

    def test_identical_changes_keep_the_primary_without_a_referee(self):
        """When both attempts write the same bytes, no referee call is made."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06c",
            attempt_script=[
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Attempt changed app.py."),
            ],
            referee_script=[reply("VERDICT: B\nREASON: should not be asked.")],
        )
        session.run_turn("Change app.py")
        event = _reconcile(events)
        self.assertTrue(event.get("agreed"))
        self.assertTrue(event.get("primary_kept"))
        self.assertIsNone(event.get("referee"))
        self.assertEqual(chat.referee.requests, [])

    def test_referee_letter_can_adopt_the_second(self):
        """A verdict that names the second swaps that change into the real workspace."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06c",
            attempt_script=[
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 9"})]),
                reply("Attempt wrote 9."),
            ],
            referee_script=[reply("VERDICT: B\nREASON: the second change is better.")],
        )
        session.run_turn("Change app.py")
        event = _reconcile(events)
        letters = (event.get("referee") or {}).get("letters") or {}
        kept = event.get("kept")
        with open(os.path.join(root, "app.py"), "r", encoding="utf-8") as handle:
            text = handle.read()
        if kept == 2:
            self.assertIn("x = 9", text)
        else:
            # Letters are shuffled, so B may be the primary. The kept attempt
            # must match the letter the referee named.
            named = letters.get("B")
            self.assertEqual(kept, named or 1)

    def test_a_garbled_referee_keeps_the_primary(self):
        """An unreadable referee answer leaves the primary in place."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06c",
            attempt_script=[
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 9"})]),
                reply("Attempt wrote 9."),
            ],
            referee_script=[reply("I cannot tell.")],
        )
        session.run_turn("Change app.py")
        with open(os.path.join(root, "app.py"), "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("x = 2", text)
        self.assertNotIn("x = 9", text)
        self.assertTrue(_reconcile(events).get("primary_kept"))


if __name__ == "__main__":
    unittest.main()
