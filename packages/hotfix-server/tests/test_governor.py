"""Process table parsing, tree math, decide rules, and one live kill."""

import os
import subprocess
import sys
import time
import unittest

from hotfix_server import governor
from hotfix_server import settings


TABLE_TEXT = """\
  10     1  1000
  11    10  2000
  12    10  3000
  13    11  4000
  20     1  5000
"""


class GovernorTests(unittest.TestCase):
    """The tree functions run on a hand-written table. One test starts a child."""

    def test_parse_ps_and_tree(self):
        table = governor.parse_ps(TABLE_TEXT)
        self.assertEqual(len(table), 5)
        kids = governor.descendants(table, 10)
        pids = [row["pid"] for row in kids]
        self.assertEqual(pids[0], 13)
        self.assertEqual(set(pids), {11, 12, 13})
        rss = governor.tree_rss_mb(table, 10)
        self.assertAlmostEqual(rss, (1000 + 2000 + 3000 + 4000) / 1024.0)

    def test_decide_covers_each_rule(self):
        values = dict(settings.DEFAULTS)
        sample = {
            "total_mb": 100,
            "core_mb": 20,
            "running_turns": 0,
            "workers": {
                "big": {"rss_mb": 2000, "busy": True, "last_used": 1},
                "idle": {"rss_mb": 10, "busy": False, "last_used": 2},
            },
        }
        actions = governor.decide(sample, values)
        names = [item["action"] for item in actions]
        self.assertIn("kill-worker", names)
        self.assertEqual(actions[0]["reason"], "worker-cap")

        sample["workers"] = {"a": {"rss_mb": 10, "busy": True, "last_used": 1}}
        sample["total_mb"] = 3584
        names = [item["action"] for item in governor.decide(sample, values)]
        self.assertEqual(names, ["hold"])

        sample["total_mb"] = 4096
        sample["workers"] = {
            "old": {"rss_mb": 10, "busy": False, "last_used": 1},
            "new": {"rss_mb": 10, "busy": False, "last_used": 9},
            "busy": {"rss_mb": 10, "busy": True, "last_used": 3},
        }
        actions = governor.decide(sample, values)
        end_keys = [item["key"] for item in actions if item["action"] == "end-idle"]
        self.assertEqual(end_keys, ["old", "new"])
        self.assertIn("hold", [item["action"] for item in actions])

        sample["total_mb"] = 4608
        sample["workers"] = {
            "small": {"rss_mb": 10, "busy": True, "last_used": 1},
            "large": {"rss_mb": 80, "busy": True, "last_used": 2},
        }
        actions = governor.decide(sample, values)
        kill_keys = [item["key"] for item in actions if item["action"] == "kill-worker"]
        self.assertIn("large", kill_keys)

        sample = {"total_mb": 100, "core_mb": 401, "running_turns": 0, "workers": {}}
        actions = governor.decide(sample, values)
        self.assertEqual(actions[-1]["action"], "recycle-core")

        sample["running_turns"] = 1
        actions = governor.decide(sample, values)
        self.assertEqual(actions, [])

    def test_kill_tree_ends_a_child_that_allocated_memory(self):
        script = (
            "blob = bytearray(60 * 1024 * 1024)\n"
            "import time\n"
            "time.sleep(30)\n"
        )
        proc = subprocess.Popen([sys.executable, "-c", script])
        try:
            deadline = time.time() + 5
            seen = 0
            while time.time() < deadline:
                table = governor.process_table()
                seen = governor.tree_rss_mb(table, proc.pid)
                if seen >= 40:
                    break
                time.sleep(0.1)
            self.assertGreaterEqual(seen, 40, "the child never showed its allocation")
            table = governor.process_table()
            governor.kill_tree(table, proc.pid, grace=1.0)
            gone_deadline = time.time() + 5
            while time.time() < gone_deadline:
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(proc.poll())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
