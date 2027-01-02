"""Control routes with a fake ``do`` and files in a temporary home."""

import os
import tempfile
import unittest

from hotfix_server import routes
from hotfix_server import settings
from hotfix_server import store


class RouteTests(unittest.TestCase):
    """Routes read files and call ``do`` for process actions."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(store.server_home(self.home), exist_ok=True)
        store.write_json(
            os.path.join(store.server_home(self.home), "runtime.json"),
            {"state": "on", "pid": 1, "port": 8791, "started_at": 1},
        )
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def _do(self, name, **args):
        self.calls.append((name, args))
        if name == "sample":
            return {"core_mb": 12, "total_mb": 12, "running_turns": 0, "queue_depth": 0}
        if name == "config_put":
            return settings.save(args.get("updates") or {}, self.home)
        if name == "boom":
            raise ValueError("nope")
        return {"ok": True, "name": name}

    def _handle(self, method, path, body=None, query=None):
        return routes.handle(
            {"method": method, "path": path, "query": query or {}, "body": body or {}},
            self.home,
            self._do,
        )

    def test_health_and_unknown_path(self):
        result = self._handle("GET", "/v1/health")
        self.assertEqual(result["status"], 200)
        self.assertTrue(result["body"]["ok"])
        missing = self._handle("GET", "/v1/nope")
        self.assertEqual(missing["status"], 404)

    def test_status_includes_runtime_and_sample(self):
        result = self._handle("GET", "/v1/status")
        self.assertEqual(result["status"], 200)
        self.assertEqual(result["body"]["runtime"]["state"], "on")
        self.assertEqual(result["body"]["budget"]["core_mb"], 12)
        self.assertEqual(result["body"]["bots"], [])

    def test_shutdown_and_restart_call_do(self):
        self.assertEqual(self._handle("POST", "/v1/shutdown")["status"], 200)
        self.assertEqual(self._handle("POST", "/v1/restart")["status"], 200)
        names = [item[0] for item in self.calls]
        self.assertIn("shutdown", names)
        self.assertIn("restart", names)

    def test_config_put_rejects_bad_settings(self):
        result = self._handle("PUT", "/v1/config", {"total_cap_mb": 9000})
        self.assertEqual(result["status"], 400)
        self.assertTrue(result["body"]["problems"])

    def test_config_put_saves_a_valid_change(self):
        result = self._handle("PUT", "/v1/config", {"control_port": 8801})
        self.assertEqual(result["status"], 200)
        self.assertEqual(settings.load(self.home)["control_port"], 8801)

    def test_events_return_at_once_when_timeout_is_zero(self):
        store.log_event("started", {"port": 8791}, self.home)
        result = self._handle("GET", "/v1/events", query={"after": ["0"], "timeout": ["0"]})
        self.assertEqual(result["status"], 200)
        self.assertEqual(len(result["body"]["events"]), 1)
        self.assertEqual(result["body"]["events"][0]["kind"], "started")
        self.assertEqual(result["body"]["cursor"], 1)
        again = self._handle("GET", "/v1/events", query={"after": ["1"], "timeout": ["0"]})
        self.assertEqual(again["body"]["events"], [])

    def test_status_queue_depth_falls_back_to_disk_when_sample_omits_it(self):
        from hotfix_server import bots
        from hotfix_server import chats

        bots.save_bot({"id": "1"}, self.home)
        chats.save_chat({"bot_id": "1", "chat_id": "9"}, self.home)
        chats.enqueue("1", "9", {"text": "wait"}, 5, self.home)

        def sample_without_depth(name, **args):
            if name == "sample":
                return {"core_mb": 12, "total_mb": 12, "running_turns": 0}
            return self._do(name, **args)

        result = routes.handle(
            {"method": "GET", "path": "/v1/status", "query": {}, "body": {}},
            self.home,
            sample_without_depth,
        )
        self.assertEqual(result["body"]["queue_depth"], 1)

    def test_lease_release_and_reply_call_do(self):
        leased = self._handle("POST", "/v1/chats/1/9/lease", {"holder": "coder:win"})
        self.assertEqual(leased["status"], 200)
        released = self._handle("POST", "/v1/chats/1/9/release")
        self.assertEqual(released["status"], 200)
        replied = self._handle("POST", "/v1/chats/1/9/reply", {"text": "hello"})
        self.assertEqual(replied["status"], 200)
        names = [item[0] for item in self.calls]
        self.assertIn("chat_lease", names)
        self.assertIn("chat_release", names)
        self.assertIn("chat_reply", names)

    def test_logs_return_the_tail(self):
        log_dir = os.path.join(store.server_home(self.home), "logs")
        os.makedirs(log_dir, exist_ok=True)
        path = os.path.join(log_dir, "core.log")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("one\ntwo\nthree\n")
        result = self._handle("GET", "/v1/logs", query={"name": ["core"], "lines": ["2"]})
        self.assertEqual(result["body"]["lines"], ["two", "three"])
