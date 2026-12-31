"""Play foundations: isolated copies, branch budgets, and the quorum runner."""

import os
import tempfile
import time
import unittest

from hotfix_harness.plays.budget import PlayBudget
from hotfix_harness.plays.isolate import IsolatedCopy, apply_winner
from hotfix_harness.plays.runner import PlayRunner


def _write(root, name, text):
    """Write ``text`` to ``name`` under ``root``."""
    path = os.path.join(root, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _read(root, name):
    """Return the text of ``name`` under ``root``."""
    with open(os.path.join(root, name), "r", encoding="utf-8") as handle:
        return handle.read()


class PlayFoundationTests(unittest.TestCase):
    """The shared play machinery isolates, accounts, and closes on the quorum."""

    def test_two_branches_edit_the_same_file_in_isolation(self):
        """Neither branch sees the other's change, and the real workspace stays put."""
        root = tempfile.mkdtemp()
        _write(root, "app.py", "value = 0\n")
        first = IsolatedCopy(root, "one")
        second = IsolatedCopy(root, "two")
        try:
            _write(first.cwd, "app.py", "value = 1\n")
            _write(second.cwd, "app.py", "value = 2\n")
            self.assertEqual(_read(first.cwd, "app.py"), "value = 1\n")
            self.assertEqual(_read(second.cwd, "app.py"), "value = 2\n")
            self.assertEqual(_read(root, "app.py"), "value = 0\n")
            changed = first.finish()
            self.assertEqual(changed[0]["path"], "app.py")
            self.assertEqual(_read(root, "app.py"), "value = 0\n")
            apply_winner(root, changed)
            self.assertEqual(_read(root, "app.py"), "value = 1\n")
        finally:
            first.close()
            second.close()

    def test_a_branch_that_exceeds_its_share_is_stopped(self):
        """A branch that spends its whole share is stopped and recorded."""
        ledger = PlayBudget(100, 10, 2, share=1.0, min_share=0.15)
        branch = ledger.open_branch("slow")
        branch.note_tokens(branch.tokens)
        self.assertTrue(ledger.stop_if_exceeded("slow"))
        record = branch.record()
        self.assertTrue(record["stopped"])
        self.assertEqual(record["stop_reason"], "share_exhausted")

    def test_the_quorum_stops_the_slowest_branch(self):
        """Two of three branches finishing is enough; the slowest is stopped."""
        started = []

        def fast(name):
            def _run():
                started.append(name)
                return {"ok": True, "cost": 1}
            return _run

        def slow():
            time.sleep(0.4)
            return {"ok": True, "cost": 9}

        stopped = {"flag": False}

        def stop_slow():
            stopped["flag"] = True

        events = []
        runner = PlayRunner(
            "race",
            [
                {"name": "a", "run": fast("a")},
                {"name": "b", "run": fast("b")},
                {"name": "c", "run": slow, "stop": stop_slow},
            ],
            quorum=2,
            emit=events.append,
            selector="visible_check",
        )
        result = runner.run()
        self.assertIn("c", result["stopped"])
        self.assertTrue(stopped["flag"])
        self.assertEqual(events[0]["type"], "hotfix_play")
        self.assertEqual(events[0]["play"], "race")
        self.assertEqual(events[0]["quorum"], 2)


if __name__ == "__main__":
    unittest.main()
