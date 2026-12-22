"""Pure helpers for the full-screen session: draft chips, prose, and tool summaries.

These checks do not boot Textual. The former ``SessionPilotTests`` drove
``InterfaceApp`` through scripted turns and were removed from the unit battery.
"""

import unittest

from hotfix_coder.surface import parse_you_said, present_as_prose, trace_group_summary


class SurfaceTests(unittest.TestCase):
    def test_you_said_keeps_the_file_and_the_two_numbers(self):
        chips = parse_you_said("the slide said 4, Finance has 1, write CALL.txt")
        self.assertIn("CALL.txt", chips)
        self.assertIn("4 and 1", chips)
        self.assertLessEqual(len(chips), 4)

    def test_port_and_prose_and_a_tool_summary(self):
        self.assertIn("port 9801", parse_you_said("the note says port 9801"))
        self.assertTrue(present_as_prose("EMAIL.txt", ""))
        self.assertTrue(present_as_prose("POST.txt", "write a caption"))
        self.assertFalse(present_as_prose("calc.py", "fix the rate"))
        rows = [{"kind": "tool", "error": ""} for _ in range(8)]
        rows[0]["error"] = "Path '/' escapes workspace root"
        summary = trace_group_summary(rows, seconds=41)
        self.assertIn("8 tool calls", summary)
        self.assertIn("1 error", summary)
        self.assertIn("41s", summary)
        self.assertIn("escapes workspace root", summary)
        thoughts = trace_group_summary([{"kind": "thought"}, {"kind": "thought"}, {"kind": "thought"}])
        self.assertEqual(thoughts, "3 thoughts")


if __name__ == "__main__":
    unittest.main()
