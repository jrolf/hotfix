"""Gateway, EventBus, budget guard, and redaction tests."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import unittest
import urllib.error
import urllib.request

from hotfix_studio import gateway
from hotfix_harness.sovereignty import redact_object
from hotfix_harness.sovereignty.redact import register_secret_value


class _FakeUpstreamHandler(BaseHTTPRequestHandler):
    captured = []

    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8"))
        self.__class__.captured.append({"path": self.path, "body": payload})
        if "openrouter.ai" in self.headers.get("Host", ""):
            pass
        resp_obj = {
            "id": "chatcmpl-test",
            "model": payload.get("model", "test-model"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 12, "total_tokens": 62, "cost": 0.02},
        }
        body = json.dumps(resp_obj).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class GatewayTests(unittest.TestCase):
    def test_openrouter_provider_pin_and_telemetry(self):
        _FakeUpstreamHandler.captured = []
        upstream = ThreadingHTTPServer(("127.0.0.1", 0), _FakeUpstreamHandler)
        port = upstream.server_address[1]
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        bus = gateway.EventBus()
        register_secret_value("OPENROUTER_API_KEY", "sk-or-test-secret-value")
        gw = gateway.LoopbackTelemetryGateway(
            upstream_base_url="http://127.0.0.1:%d/v1" % port,
            upstream_api_key="sk-or-test-secret-value",
            default_model="vendor/model",
            openrouter_routing={"order": ["Together"]},
            max_cost_usd=0.05,
            event_bus=bus,
        )
        gw.start()
        try:
            req = urllib.request.Request(
                gw.base_url + "/chat/completions",
                data=json.dumps({"model": "vendor/model", "messages": [{"role": "user", "content": "ping"}]}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": "Bearer " + gw.proxy_token},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(data["choices"][0]["message"]["content"], "ok")
            self.assertIn("provider", _FakeUpstreamHandler.captured[0]["body"])
            events = bus.recent()
            tel = [e for e in events if e["type"] == "llm_telemetry"]
            self.assertTrue(tel)
            leaked = json.dumps(redact_object(tel[0]))
            self.assertNotIn("sk-or-test-secret-value", leaked)
            gw.max_cost_usd = 0.03
            urllib.request.urlopen(req, timeout=5)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 429)
        finally:
            gw.stop()
            upstream.shutdown()
            upstream.server_close()

    def test_custom_endpoint_no_provider_field(self):
        _FakeUpstreamHandler.captured = []
        upstream = ThreadingHTTPServer(("127.0.0.1", 0), _FakeUpstreamHandler)
        port = upstream.server_address[1]
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        gw = gateway.LoopbackTelemetryGateway(
            upstream_base_url="http://127.0.0.1:%d/v1" % port,
            upstream_api_key="local-key",
            default_model="local/model",
            openrouter_routing=None,
        )
        gw.start()
        try:
            req = urllib.request.Request(
                gw.base_url + "/chat/completions",
                data=json.dumps({"model": "local/model", "messages": [{"role": "user", "content": "ping"}]}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": "Bearer " + gw.proxy_token},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=5)
            self.assertNotIn("provider", _FakeUpstreamHandler.captured[0]["body"])
        finally:
            gw.stop()
            upstream.shutdown()
            upstream.server_close()


if __name__ == "__main__":
    unittest.main()