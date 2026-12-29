"""Task model checks."""

import unittest

from lantern.errors import InvalidTask
from lantern.models import Task, next_id, task_from_dict


class ModelTests(unittest.TestCase):
    def test_a_task_keeps_its_fields(self):
        task = Task("T9", "Sweep", tags=["house", "house"])
        self.assertEqual(task.tags, ["house"])
        self.assertTrue(task.is_open())
        self.assertTrue(task.has_tag("HOUSE"))

    def test_a_blank_title_is_refused(self):
        with self.assertRaises(InvalidTask):
            Task("T1", "  ")

    def test_next_id_follows_the_highest_number(self):
        tasks = [Task("T2", "a"), Task("T8", "b")]
        self.assertEqual(next_id(tasks), "T9")

    def test_round_trip_dict(self):
        task = Task("T1", "Lock", due="2026-12-28", tags=["evening"])
        again = task_from_dict(task.to_dict())
        self.assertEqual(again.title, "Lock")
        self.assertEqual(again.due, "2026-12-28")
