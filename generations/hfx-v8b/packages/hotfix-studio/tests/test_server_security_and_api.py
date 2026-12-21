"""HTTP server CSRF, bootstrap, control room, and CLI self-check tests."""

import json
import shutil
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from hotfix_studio import cli, server, workspace_fs


class ServerSecurityTests(unittest.TestCase):
    def setUp(self):
        self.ws = workspace_fs.create_scratch_sandbox()
        self.httpd, self.state = server.create_server(self.ws, port=0)
        self.port = self.httpd.server_address[1]
        self.base = "http://127.0.0.1:%d" % self.port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.ws, ignore_errors=True)

    def _get(self, path):
        # The control room probes local servers and credential sources. On a
        # loaded machine that snapshot takes longer than a few seconds.
        with urllib.request.urlopen(self.base + path, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path, payload, token):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Hotfix-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_csrf_and_bootstrap(self):
        boot = self._get("/api/bootstrap")
        tok = boot["csrf_token"]
        self.assertTrue(tok.startswith("hfx_"))
        self.assertTrue(boot["ok"])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/api/files/write", {"path": "app.py", "content": "x"}, token="wrong")
        self.assertEqual(ctx.exception.code, 403)
        self._post("/api/workspace/file/create", {"path": "notes.txt", "type": "file"}, tok)
        res = self._post("/api/files/write", {"path": "notes.txt", "content": "hi"}, tok)
        self.assertTrue(res["ok"])

    def test_control_room_no_secret_values(self):
        boot = self._get("/api/bootstrap")
        room = self._get("/api/control-room")
        blob = json.dumps(room)
        self.assertNotIn("sk-", blob)

    def test_cli_self_check(self):
        code = cli.main(["--self-check", "--workspace", self.ws, "--no-browser"])
        self.assertEqual(code, 0)

    def test_doctor_and_diagnostics(self):
        code = cli.main(["--doctor", "--workspace", self.ws])
        self.assertEqual(code, 0)
        diag = self._get("/api/diagnostics")
        self.assertTrue(diag["diagnostics"]["studio_root"])
        themes = self._get("/api/themes")
        self.assertEqual(len(themes["themes"]), 12)
        self.assertIn("agent_text", themes["themes"][0]["colors"])

    def test_search_symbols_hunk_and_checkpoints(self):
        boot = self._get("/api/bootstrap")
        tok = boot["csrf_token"]
        hits = self._get("/api/workspace/search?q=multiply")
        self.assertTrue(any(hit["path"] == "app.py" for hit in hits["hits"]))
        symbols = self._get("/api/workspace/symbols?q=add")
        self.assertTrue(any(row["name"] == "add" for row in symbols["symbols"]))
        hunk = self._post(
            "/api/git/apply_hunk",
            {"path": "app.py", "start_line": 2, "end_line": 2, "replacement": "    return a - b"},
            tok,
        )
        self.assertTrue(hunk["ok"])
        body = self._get("/api/files/read?path=app.py")
        self.assertIn("return a - b", body["content"])
        causal = self._get("/api/git/causal_diff")
        self.assertTrue(any(row["path"] == "app.py" and row["diff"] for row in causal["files"]))
        created = self._post("/api/checkpoints/create", {"label": "manual"}, tok)
        self.assertTrue(created["checkpoint_id"])
        listed = self._get("/api/checkpoints/list")
        self.assertTrue(any(row["id"] == created["checkpoint_id"] for row in listed["checkpoints"]))
        self.state.event_bus.publish("session_text", {"delta": "hello-marker"})
        events = self._get("/api/sessions/events?q=hello-marker")
        self.assertTrue(events["events"])

    def test_verify_does_not_echo_the_key(self):
        boot = self._get("/api/bootstrap")
        secret = "sk-or-not-a-real-key-zz"
        with mock.patch(
            "hotfix_studio.server.verify_provider_connection",
            return_value={"ok": True, "message": "ready", "models": ["demo"]},
        ):
            res = self._post(
                "/api/onboarding/verify",
                {"provider_id": "openrouter", "api_key": secret, "model_id": "demo", "save": False},
                boot["csrf_token"],
            )
        self.assertTrue(res["verification"]["ok"])
        self.assertNotIn(secret, json.dumps(res))


if __name__ == "__main__":
    unittest.main()