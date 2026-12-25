"""NEO-03 surface repairs: patternless search, bad regex, and the stray-file finish."""

import os
import sys
import unittest

from hotfix_harness.neo.tools import run_tool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply, tool_ctx

STUB = "def task_func(x):\n    pass\n"
FIXED = "def task_func(x):\n    return x\n"


class SearchRepairTests(unittest.TestCase):
    """Search does what the call meant instead of explaining how to call it."""

    def setUp(self):
        self.root = make_workspace({
            "pkg/core.py": "def integrate(self):\n    return 1\n",
            "pkg/util.py": "x = 1\n",
            "pkg/notes.txt": "hello\n",
        })
        self.ctx = tool_ctx(self.root)

    def tearDown(self):
        self.ctx["jobs"].close()
        remove_workspace(self.root)

    def test_path_without_pattern_lists_the_directory(self):
        outcome = run_tool(self.ctx, "search", {"path": "pkg"})
        self.assertFalse(outcome["is_error"])
        self.assertIn("core.py", outcome["text"])
        self.assertEqual(outcome["repair"], "search_listed")

    def test_glob_without_pattern_lists_matching_files(self):
        for glob in ("*.py", "**/*.py", "pkg/*.py"):
            outcome = run_tool(self.ctx, "search", {"path": ".", "glob": glob})
            self.assertEqual(outcome["text"].splitlines(), ["pkg/core.py", "pkg/util.py"], glob)

    def test_file_without_pattern_points_to_read(self):
        outcome = run_tool(self.ctx, "search", {"path": "pkg/core.py"})
        self.assertFalse(outcome["is_error"])
        self.assertIn("Use read", outcome["text"])

    def test_invalid_regex_is_matched_as_plain_text(self):
        outcome = run_tool(self.ctx, "search", {"pattern": "integrate("})
        self.assertFalse(outcome["is_error"])
        self.assertTrue(outcome["text"].startswith("[pattern was not a valid regular expression"))
        self.assertIn("pkg/core.py:1", outcome["text"])

    def test_valid_regex_is_untouched(self):
        outcome = run_tool(self.ctx, "search", {"pattern": "integr.te"})
        self.assertNotIn("repair", outcome)
        self.assertIn("pkg/core.py:1", outcome["text"])


class ArtifactFinishTests(unittest.TestCase):
    """On a single-file eval task only a changed ``solution.py`` counts as a change."""

    def setUp(self):
        self.root = make_workspace({"TASK.md": "Implement task_func in solution.py\n", "solution.py": STUB})

    def tearDown(self):
        remove_workspace(self.root)

    def test_stray_file_does_not_satisfy_the_change_rule(self):
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "scratch.txt", "content": "notes\n"})]),
            reply("Done."),
            reply(calls=[("write", {"path": "solution.py", "content": FIXED})]),
            reply("Done."),
        ], profile="eval")
        result = session.run_turn("Implement task_func")
        repairs = [event["kind"] for event in events_of(events, "hotfix_neo_surface_repair")]
        self.assertEqual(repairs, ["artifact_done_refused"])
        self.assertTrue(result["metrics"]["empty_done_refused"])
        self.assertIn("solution.py", result["changed_files"])
        # Four owner calls, then the cold reader after the real solution.py change.
        self.assertEqual(len(chat.requests), 5)

    def test_changed_solution_finishes_at_once(self):
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "solution.py", "content": FIXED})]),
            reply("Done."),
        ], profile="eval")
        session.run_turn("Implement task_func")
        self.assertEqual(events_of(events, "hotfix_neo_surface_repair"), [])
        # Write, finish, then the cold reader.
        self.assertEqual(len(chat.requests), 3)


if __name__ == "__main__":
    unittest.main()
