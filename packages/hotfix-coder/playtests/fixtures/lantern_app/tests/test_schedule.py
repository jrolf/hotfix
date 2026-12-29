"""Due-day checks. One of these is the planted failure."""

import unittest

from lantern.models import Task
from lantern.schedule import due_today, overdue, overdue_tasks, upcoming


class ScheduleTests(unittest.TestCase):
    def test_a_task_due_today_is_not_overdue(self):
        """A task due today is still due today. It is not overdue."""
        task = Task("T1", "Lock", due="2026-12-28")
        self.assertTrue(due_today(task, "2026-12-28"))
        self.assertFalse(overdue(task, "2026-12-28"))

    def test_a_task_due_yesterday_is_overdue(self):
        task = Task("T1", "Lock", due="2026-12-27")
        self.assertTrue(overdue(task, "2026-12-28"))

    def test_done_tasks_are_not_overdue(self):
        task = Task("T1", "Lock", status="done", due="2026-12-20")
        self.assertFalse(overdue(task, "2026-12-28"))

    def test_upcoming_skips_today_and_done(self):
        tasks = [
            Task("T1", "today", due="2026-12-28"),
            Task("T2", "later", due="2026-12-30"),
            Task("T3", "done", status="done", due="2026-12-31"),
        ]
        ids = [task.id for task in upcoming(tasks, "2026-12-28")]
        self.assertEqual(ids, ["T2"])
        flagged = [task.id for task in overdue_tasks(tasks, "2026-12-28")]
        self.assertEqual(flagged, ["T1"])
