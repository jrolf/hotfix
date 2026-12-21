"""WP-18: service_request attaches the saved key, honors hosts, and redacts results."""

import http.server
import json
import tempfile
import threading
import unittest

from hotfix_harness.conversation import INTERACTIVE_CONFIG
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.sovereignty import vault
from hotfix_harness.sovereignty.credentials import save_credential
from hotfix_harness.tools.service_request import make_service_request_tool

KEY = "Fake0Key" * 4
SEEN = {}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        SEEN["auth"] = self.headers.get("Authorization")
        SEEN["path"] = self.path
        if self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", "http://localhost:%d/landed" % self.server.server_port)
            self.end_headers()
            return
        payload = json.dumps({"echo": self.headers.get("Authorization")}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class ServiceRequestTests(unittest.TestCase):
    def setUp(self):
        vault.clear_vault()
        SEEN.clear()
        self.server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_port
        self.tmp = tempfile.mkdtemp()
        cfg = dict(INTERACTIVE_CONFIG)
        cfg["services"] = [
            {
                "id": "demo",
                "secrets": ["DEMO_TOKEN"],
                "hosts": ["127.0.0.1"],
                "verify": {"header": "Authorization", "scheme": "Bearer"},
            }
        ]
        self.sess = StrategistSession(
            cwd=self.tmp,
            llm_builder=lambda role=None: (None, {"provider": "openrouter", "model": "scripted", "name": "S", "cost": {}}),
            config=cfg,
            cancel_event=threading.Event(),
            stream_events=False,
            home_dir=self.tmp,
        )
        save_credential("DEMO_TOKEN", KEY, home_dir=self.tmp)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        vault.clear_vault()

    def test_attaches_key_and_redacts_echo(self):
        tool = make_service_request_tool(self.sess)
        out = tool.fn("demo", "GET", self.base + "/x", query={"a": "1"})
        self.assertEqual(SEEN["auth"], "Bearer " + KEY)
        self.assertEqual(SEEN["path"], "/x?a=1")
        self.assertNotIn(KEY, out)
        self.assertTrue(json.loads(out)["ok"])

    def test_unlisted_host_refused_without_request(self):
        tool = make_service_request_tool(self.sess)
        out = json.loads(tool.fn("demo", "GET", "http://localhost:%d/x" % self.server.server_port))
        self.assertFalse(out["ok"])
        self.assertNotIn("auth", SEEN)
        self.assertNotIn(KEY, json.dumps(out))

    def test_redirect_to_other_host_not_followed(self):
        tool = make_service_request_tool(self.sess)
        out = json.loads(tool.fn("demo", "GET", self.base + "/redirect"))
        self.assertEqual(out["status"], 302)
        self.assertNotEqual(SEEN["path"], "/landed")

    def test_missing_key(self):
        self.sess.config["services"][0]["secrets"] = ["OTHER_TOKEN"]
        tool = make_service_request_tool(self.sess)
        self.assertFalse(json.loads(tool.fn("demo", "GET", self.base + "/x"))["ok"])

    def test_unknown_service_suspends_for_host_approval(self):
        calls = []
        tool = make_service_request_tool(self.sess, suspend_fn=lambda q, c, e: calls.append((q, c, e)))
        out = tool.fn("other", "GET", self.base + "/x")
        self.assertIn("suspended", out)
        self.assertEqual(calls[0][2]["kind"], "host_approval")
        self.assertNotIn("auth", SEEN)


if __name__ == "__main__":
    unittest.main()
