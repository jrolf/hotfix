"""Client runtime checks. A stale heartbeat reads as not running."""

import os
import tempfile
import time
import unittest

from hotfix_server import client
from hotfix_server import store


class ClientTests(unittest.TestCase):
    """``is_running`` needs state on, a live pid, and a fresh heartbeat."""

    def test_stale_heartbeat_reads_as_not_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = store.server_home(tmp)
            os.makedirs(home, exist_ok=True)
            store.write_json(
                os.path.join(home, "runtime.json"),
                {"state": "on", "pid": os.getpid(), "port": 8791},
            )
            beat = os.path.join(home, "heartbeat")
            with open(beat, "w", encoding="utf-8") as handle:
                handle.write("beat\n")
            old = time.time() - 30
            os.utime(beat, (old, old))
            self.assertFalse(client.is_running(tmp))

    def test_fresh_heartbeat_and_live_pid_read_as_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = store.server_home(tmp)
            os.makedirs(home, exist_ok=True)
            store.write_json(
                os.path.join(home, "runtime.json"),
                {"state": "on", "pid": os.getpid(), "port": 8791},
            )
            beat = os.path.join(home, "heartbeat")
            with open(beat, "w", encoding="utf-8") as handle:
                handle.write("beat\n")
            self.assertTrue(client.is_running(tmp))

    def test_off_state_is_not_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            store.write_json(
                os.path.join(store.server_home(tmp), "runtime.json"),
                {"state": "off", "pid": os.getpid()},
            )
            self.assertFalse(client.is_running(tmp))
