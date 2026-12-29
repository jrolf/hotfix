"""History helper checks."""

import unittest

from lantern.history import History, format_history


class HistoryTests(unittest.TestCase):
    def test_history_keeps_order_and_filters_by_task(self):
        history = History()
        history.add("T1", "add", "Lock")
        history.add("T2", "add", "Lamp")
        history.add("T1", "done", "")
        self.assertEqual(len(history.for_task("T1")), 2)
        self.assertEqual(history.last()["action"], "done")
        text = format_history(history.rows)
        self.assertIn("T1 add Lock", text)
        history.clear()
        self.assertIsNone(history.last())
