"""NEO-03A convergence clock: deadline, idle, cap, and what must not trigger them."""

import os
import subprocess
import sys
import unittest

from hotfix_harness.neo.clock import clock_check, clock_note_step, new_clock_state

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply


class ClockTests(unittest.TestCase):
    """Drive the clock with plain dicts; ``step`` and ``fraction`` are given, never measured."""

    def setUp(self):
        self.root = make_workspace({"a.py": "x = 1\n"})
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], cwd=self.root, check=True)
        self.agent = {"id": "owner", "depth": 0, "inbox": []}
        self.rt = {"tool_ctx": {"cwd": self.root, "changed": set()}, "git_baseline": ""}
        self.rt["clock"] = new_clock_state({"convergence_clock": True})

    def tearDown(self):
        remove_workspace(self.root)

    def _write(self, text, label="a.py", by_tool=True):
        with open(os.path.join(self.root, label), "w", encoding="utf-8") as handle:
            handle.write(text)
        if by_tool:
            self.rt["tool_ctx"]["changed"].add(label)

    def _check(self, fraction, step=0):
        return clock_check(self.agent, self.rt, fraction, step)

    def test_quiet_below_the_deadline(self):
        self.assertEqual(self._check(0.34), "")
        self.assertEqual(self.agent["inbox"], [])

    def test_deadline_gives_six_steps_then_stops(self):
        self.assertEqual(self._check(0.36, step=10), "")
        self.assertIn("Write deadline: 36%", self.agent["inbox"][0])
        for step in range(11, 16):
            self.assertEqual(self._check(0.40, step=step), "")
        self.assertEqual(self._check(0.42, step=16), "clock_no_write")
        self.assertEqual(len(self.agent["inbox"]), 1)

    def test_change_during_grace_clears_the_deadline(self):
        self._check(0.36, step=10)
        self._write("x = 2\n")
        clock_note_step(self.agent, self.rt, 0.38)
        self.assertEqual(self._check(0.40, step=30), "")

    def test_shell_edit_counts_as_a_change(self):
        self._write("x = 3\n", by_tool=False)
        self.assertEqual(self._check(0.36), "")
        self.assertEqual(self.agent["inbox"], [])
        self.assertEqual(self.rt["clock"]["first_change"], 0.36)

    def test_idle_notice_then_stop(self):
        self._write("x = 2\n")
        clock_note_step(self.agent, self.rt, 0.10)
        self.assertEqual(self._check(0.19), "")
        self.assertEqual(self._check(0.21), "")
        self.assertIn("No file has changed", self.agent["inbox"][0])
        self.assertEqual(self._check(0.26), "clock_idle")

    def test_new_change_reopens_the_idle_window(self):
        self._write("x = 2\n")
        clock_note_step(self.agent, self.rt, 0.10)
        self._check(0.21)
        self._write("x = 22222\n")
        clock_note_step(self.agent, self.rt, 0.22)
        self.assertEqual(self._check(0.30), "")
        self.assertEqual(self._check(0.33), "")
        self.assertEqual(len(self.agent["inbox"]), 2)

    def test_shell_edit_reopens_the_idle_window(self):
        self._write("x = 2\n")
        clock_note_step(self.agent, self.rt, 0.10)
        self._write("x = 33333\n", by_tool=False)
        self.assertEqual(self._check(0.27), "")
        self.assertEqual(self.agent["inbox"], [])

    def test_cap_notice_and_stop(self):
        self._write("x = 2\n")
        clock_note_step(self.agent, self.rt, 0.49)
        self.assertEqual(self._check(0.51), "")
        self.assertIn("ends at 60%", self.agent["inbox"][0])
        self.assertEqual(self._check(0.60), "clock_cap")

    def test_contained_workspace_keeps_only_the_cap(self):
        self.rt["clock"] = new_clock_state({"convergence_clock": True}, contained=True)
        for step in range(20):
            self.assertEqual(self._check(0.45, step=step), "")
        self.assertEqual(self.agent["inbox"], [])
        self.assertEqual(self._check(0.61), "clock_cap")

    def test_switch_off_and_clones_are_never_checked(self):
        self.rt["clock"] = new_clock_state({"convergence_clock": False})
        self.assertEqual(self._check(0.99), "")
        self.rt["clock"] = new_clock_state({"convergence_clock": True})
        self.agent["depth"] = 1
        self.assertEqual(self._check(0.99), "")


class ClockSessionTests(unittest.TestCase):
    """The clock is wired into a real turn and reported on the close event."""

    def test_cap_stops_a_turn_and_keeps_its_diff(self):
        root = make_workspace({"TASK.md": "t\n", "solution.py": "pass\n"})
        usage = {"prompt_tokens": 650, "completion_tokens": 0, "cost": 0.0}
        try:
            session, chat, events = make_session(root, [
                reply(calls=[("file_write", {"path": "solution.py", "content": "x = 1\n"})], usage=usage),
                reply(calls=[("file_read", {"path": "TASK.md"})], usage=usage),
            ], profile="eval", trial_token_budget=1000, neo_profile="neo-05")
            result = session.run_turn("go")
            with open(os.path.join(root, "solution.py"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "x = 1\n")
        finally:
            remove_workspace(root)
        self.assertEqual(result["metrics"]["stop_reason"], "clock_cap")
        self.assertEqual(len(chat.requests), 1)
        record = events_of(events, "hotfix_neo_clock")
        self.assertEqual(len(record), 1)
        self.assertEqual(record[0]["stop"], "clock_cap")
        self.assertEqual(events_of(events, "hotfix_neo_close")[0]["clock_stop"], "clock_cap")


if __name__ == "__main__":
    unittest.main()
