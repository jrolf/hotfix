"""CLI checks that do not need a long run."""

import os
import tempfile
import unittest

from lantern.cli import run
from lantern.storage import load_tasks, save_tasks
from lantern.models import Task


class CliTests(unittest.TestCase):
    def test_add_and_done(self):
        folder = tempfile.mkdtemp(prefix="lantern-cli-")
        path = os.path.join(folder, "tasks.json")
        try:
            save_tasks(path, [Task("T1", "Lock")])
            code = run(["--store", path, "add", "Sweep", "--due", "2026-12-30"])
            self.assertEqual(code, 0)
            rows = load_tasks(path)
            self.assertEqual(len(rows), 2)
            code = run(["--store", path, "done", "T1"])
            self.assertEqual(code, 0)
            rows = load_tasks(path)
            self.assertEqual(rows[0].status, "done")
        finally:
            if os.path.isfile(path):
                os.remove(path)
            os.rmdir(folder)

    def test_archive_is_not_implemented(self):
        code = run(["archive"])
        self.assertEqual(code, 1)
