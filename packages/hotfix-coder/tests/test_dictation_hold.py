"""Hold detection: heartbeat timing and probe selection by platform and SSH."""

import unittest

from hotfix_coder.dictation import hold


class DictationHoldTests(unittest.TestCase):
    def test_heartbeat_waits_longer_before_the_second_event(self):
        """Before the second event, 0.7 s of silence is release. After it, 0.25 s."""
        started = 10.0
        last_seen = 10.0
        self.assertFalse(hold.heartbeat_released(10.69, started, last_seen, 1))
        self.assertTrue(hold.heartbeat_released(10.71, started, last_seen, 1))
        self.assertFalse(hold.heartbeat_released(10.24, started, last_seen, 2))
        self.assertTrue(hold.heartbeat_released(10.26, started, last_seen, 2))

    def test_heartbeat_uses_last_seen_not_started(self):
        """A later repeat refreshes the clock, so an old start does not release."""
        self.assertFalse(hold.heartbeat_released(12.10, 10.0, 12.00, 4))
        self.assertTrue(hold.heartbeat_released(12.30, 10.0, 12.00, 4))

    def test_ssh_returns_no_probe(self):
        """Over SSH there is no physical probe, on any platform."""
        environ = {"SSH_CONNECTION": "1 2 3 4"}
        self.assertIsNone(hold.make_hold_probe("darwin", environ))
        self.assertIsNone(hold.make_hold_probe("linux", environ))
        self.assertIsNone(hold.make_hold_probe("win32", environ))

    def test_linux_uses_the_heartbeat(self):
        """Linux has no physical probe, so make_hold_probe returns None."""
        self.assertIsNone(hold.make_hold_probe("linux", {}))

    def test_macos_probe_is_callable_on_this_machine(self):
        """A local macOS session gets a callable probe. Other hosts skip this check."""
        import sys

        if sys.platform != "darwin":
            self.skipTest("macOS probe")
        probe = hold.make_hold_probe("darwin", {})
        self.assertTrue(callable(probe))
        self.assertIn(probe(), (True, False))
