"""Memory ladder, admission reasons, and worker picks."""

import unittest

from hotfix_server import admit
from hotfix_server import settings


class AdmitTests(unittest.TestCase):
    """Admission reasons are checked in the order the plan names."""

    def setUp(self):
        self.values = dict(settings.DEFAULTS)
        self.chat = {"paused": False}
        self.world = {
            "lease": "server",
            "busy": False,
            "spent_today": 0,
            "turns_last_hour": 0,
            "has_worker": False,
            "running_turns": 0,
            "total_mb": 100,
        }

    def test_ladder_steps_at_each_line(self):
        self.assertEqual(admit.ladder(100, self.values), "normal")
        self.assertEqual(admit.ladder(3584, self.values), "hold")
        self.assertEqual(admit.ladder(4096, self.values), "trim")
        self.assertEqual(admit.ladder(4608, self.values), "kill")

    def test_admit_returns_each_reason_in_order(self):
        paused = {"paused": True}
        self.assertEqual(admit.admit(paused, self.world, self.values), "paused")
        world = dict(self.world)
        world["lease"] = "coder:win"
        self.assertEqual(admit.admit(self.chat, world, self.values), "held-by-coder")
        world = dict(self.world)
        world["busy"] = True
        self.assertEqual(admit.admit(self.chat, world, self.values), "busy")
        world = dict(self.world)
        world["spent_today"] = 5.0
        self.assertEqual(admit.admit(self.chat, world, self.values), "spend-limit")
        world = dict(self.world)
        world["turns_last_hour"] = 30
        self.assertEqual(admit.admit(self.chat, world, self.values), "rate-limit")
        world = dict(self.world)
        world["has_worker"] = True
        self.assertEqual(admit.admit(self.chat, world, self.values), "send-to-worker")
        world = dict(self.world)
        world["running_turns"] = 2
        self.assertEqual(admit.admit(self.chat, world, self.values), "turn-limit")
        world = dict(self.world)
        world["total_mb"] = 2100
        self.assertEqual(admit.admit(self.chat, world, self.values), "memory-wait")
        self.assertEqual(admit.admit(self.chat, self.world, self.values), "start-worker")

    def test_pick_idle_and_pick_largest(self):
        workers = {
            "a": {"rss_mb": 10, "busy": False, "last_used": 50},
            "b": {"rss_mb": 40, "busy": True, "last_used": 10},
            "c": {"rss_mb": 20, "busy": False, "last_used": 20},
        }
        self.assertEqual(admit.pick_idle(workers), "c")
        self.assertEqual(admit.pick_largest(workers), "b")
        self.assertEqual(admit.pick_idle({}), "")
        self.assertEqual(admit.pick_largest({}), "")
