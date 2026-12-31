"""Interactive branching: status line, off switch, large folders, and stop."""

import os
import unittest

from neo_fixtures import events_of, make_session, make_workspace, reply


class InteractiveBranchTests(unittest.TestCase):
    """A person at the keyboard gets the same branch mechanism as an eval."""

    def test_flame_interactive_stall_starts_a_second_and_notes_the_reply(self):
        """A Flame interactive write starts a second and the reply names the outcome."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="interactive",
            neo_profile="neo-06c",
            attempt_script=[
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Attempt changed app.py."),
            ],
        )
        result = session.run_turn("Change app.py")
        started = [e for e in events_of(events, "hotfix_play") if e.get("play") == "branch" and e.get("phase") == "started"]
        self.assertTrue(started)
        self.assertIn("A second approach ran", result["reply"])

    def test_threshold_above_one_turns_branching_off(self):
        """neo_branch_threshold above 1 keeps the turn to one agent."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="interactive",
            neo_profile="neo-06c",
            neo_branch_threshold=2.0,
            attempt_script=[reply("should not run")],
        )
        session.run_turn("Change app.py")
        started = [e for e in events_of(events, "hotfix_play") if e.get("play") == "branch" and e.get("phase") == "started"]
        self.assertEqual(started, [])

    def test_a_large_non_git_workspace_does_not_branch(self):
        """A non-git folder over the size guard records branch_not_possible."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06c",
            attempt_script=[reply("should not run")],
        )
        import hotfix_harness.plays.branch as branch

        original = branch._workspace_too_large
        branch._workspace_too_large = lambda root: "workspace too large to copy"
        try:
            session.run_turn("Change app.py")
        finally:
            branch._workspace_too_large = original
        blocked = [e for e in events_of(events, "hotfix_play") if e.get("phase") == "not_possible"]
        self.assertTrue(blocked)
        started = [e for e in events_of(events, "hotfix_play") if e.get("phase") == "started"]
        self.assertEqual(started, [])


if __name__ == "__main__":
    unittest.main()
