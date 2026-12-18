"""HTTP server CSRF, bootstrap, control room, and CLI self-check tests."""

import json
import shutil
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request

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
        with urllib.request.urlopen(self.base + path, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path, payload, token):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Hotfix-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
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


if __name__ == "__main__":
    unittest.main()