"""Report text checks."""

import unittest

from lantern.models import Task
from lantern.reports import status_counts, summary_report


class ReportTests(unittest.TestCase):
    def test_status_counts(self):
        tasks = [
            Task("T1", "a", status="open"),
            Task("T2", "b", status="doing"),
            Task("T3", "c", status="done"),
        ]
        counts = status_counts(tasks)
        self.assertEqual(counts["open"], 1)
        self.assertEqual(counts["doing"], 1)
        self.assertEqual(counts["done"], 1)

    def test_summary_names_the_counts(self):
        text = summary_report([Task("T1", "a")])
        self.assertIn("open: 1", text)
        self.assertIn("Lantern summary", text)
