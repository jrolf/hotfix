"""Store read and write checks."""

import os
import tempfile
import unittest

from lantern.errors import TaskNotFound
from lantern.models import Task
from lantern.storage import find_task, load_tasks, remove_task, save_tasks


class StorageTests(unittest.TestCase):
    def test_missing_file_is_empty(self):
        self.assertEqual(load_tasks("/no/such/lantern-store.json"), [])

    def test_save_and_load_round_trip(self):
        folder = tempfile.mkdtemp(prefix="lantern-store-")
        path = os.path.join(folder, "tasks.json")
        try:
            save_tasks(path, [Task("T1", "Lock")])
            rows = load_tasks(path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].title, "Lock")
        finally:
            if os.path.isfile(path):
                os.remove(path)
            os.rmdir(folder)

    def test_find_and_remove(self):
        tasks = [Task("T1", "Lock"), Task("T2", "Lamp")]
        self.assertEqual(find_task(tasks, "T2").title, "Lamp")
        left = remove_task(tasks, "T1")
        self.assertEqual([task.id for task in left], ["T2"])
        with self.assertRaises(TaskNotFound):
            find_task(tasks, "T9")
