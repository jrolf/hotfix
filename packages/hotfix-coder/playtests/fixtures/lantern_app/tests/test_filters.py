"""Filter and search checks."""

import unittest

from lantern.filters import apply_filters, by_tag
from lantern.models import Task
from lantern.search import search_tasks


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.tasks = [
            Task("T1", "Lock the shed", tags=["house"], priority=1, due="2026-12-28"),
            Task("T2", "Charge the lamp", status="doing", tags=["evening"], priority=2),
        ]

    def test_tag_filter(self):
        rows = by_tag(self.tasks, "house")
        self.assertEqual([task.id for task in rows], ["T1"])

    def test_combined_filters(self):
        rows = apply_filters(self.tasks, status="doing", tag="evening")
        self.assertEqual([task.id for task in rows], ["T2"])

    def test_search_looks_at_title_and_tag(self):
        rows = search_tasks(self.tasks, "lamp")
        self.assertEqual([task.id for task in rows], ["T2"])
