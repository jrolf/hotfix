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

    def test_logs_return_the_tail(self):
        log_dir = os.path.join(store.server_home(self.home), "logs")
        os.makedirs(log_dir, exist_ok=True)
        path = os.path.join(log_dir, "core.log")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("one\ntwo\nthree\n")
        result = self._handle("GET", "/v1/logs", query={"name": ["core"], "lines": ["2"]})
        self.assertEqual(result["body"]["lines"], ["two", "three"])
