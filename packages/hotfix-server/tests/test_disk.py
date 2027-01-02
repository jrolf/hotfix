"""Disk cap drops the oldest inbox files first."""

import os
import tempfile
import unittest

from hotfix_server import disk
from hotfix_server import store


class DiskTests(unittest.TestCase):
    """The cap removes inbox files before logs."""

    def test_oldest_inbox_goes_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = store.server_home(tmp)
            inbox = os.path.join(root, "inbox")
            logs = os.path.join(root, "logs")
            os.makedirs(inbox)
            os.makedirs(logs)
            old = os.path.join(inbox, "old.json")
            new = os.path.join(inbox, "new.json")
            log = os.path.join(logs, "core.log")
            with open(old, "w", encoding="utf-8") as handle:
                handle.write("x" * 100)
            with open(new, "w", encoding="utf-8") as handle:
                handle.write("y" * 100)
            with open(log, "w", encoding="utf-8") as handle:
                handle.write("z" * 100)
            os.utime(old, (1, 1))
            os.utime(new, (2, 2))
            removed = disk.enforce_disk_cap(tmp, cap=150)
            self.assertGreaterEqual(removed, 1)
            self.assertFalse(os.path.exists(old))
            self.assertTrue(os.path.exists(log))
