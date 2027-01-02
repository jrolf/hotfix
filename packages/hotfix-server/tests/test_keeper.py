"""Keeper backoff and the next-step decision."""

import unittest

from hotfix_server import keeper


class KeeperDecisionTests(unittest.TestCase):
    """The two pure functions decide every restart."""

    def test_backoff_doubles_and_caps_at_sixty(self):
        self.assertEqual(keeper.backoff_seconds(1), 1)
        self.assertEqual(keeper.backoff_seconds(2), 2)
        self.assertEqual(keeper.backoff_seconds(3), 4)
        self.assertEqual(keeper.backoff_seconds(4), 8)
        self.assertEqual(keeper.backoff_seconds(7), 60)
        self.assertEqual(keeper.backoff_seconds(20), 60)

    def test_next_step_covers_stop_restart_give_up_and_backoff(self):
        now = 1000
        self.assertEqual(keeper.next_step(0, [], now), "exit")
        self.assertEqual(keeper.next_step(75, [], now), "restart-now")
        self.assertEqual(keeper.next_step(1, [], now), "restart-after-backoff")
        crashes = [now - 10, now - 20, now - 30, now - 40, now - 50]
        self.assertEqual(keeper.next_step(1, crashes, now), "give-up")
        old = [now - 700, now - 800, now - 900, now - 1000, now - 1100]
        self.assertEqual(keeper.next_step(1, old, now), "restart-after-backoff")
