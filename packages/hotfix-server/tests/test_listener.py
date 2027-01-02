"""Control listener refusals, with a real server on a free port."""

import http.client
import json
import unittest

from hotfix_server import listener


TOKEN = "test-token-value"


def _handle(request):
    """Echo the path so a successful call is visible."""
    return {"status": 200, "body": {"path": request["path"], "method": request["method"]}}


class ListenerTests(unittest.TestCase):
    """Each refusal is a separate contract of the HTTP adapter."""

    def setUp(self):
        self.server = listener.serve("127.0.0.1", 0, _handle, TOKEN)
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def _request(self, method, path, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        raw = response.read()
        status = response.status
        conn.close()
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        return status, payload

    def _auth_headers(self, extra=None):
        headers = {
            "Host": "127.0.0.1:%s" % self.port,
            "Authorization": "Bearer %s" % TOKEN,
        }
        if extra:
            headers.update(extra)
        return headers

    def test_health_needs_no_token(self):
        status, payload = self._request("GET", "/v1/health", {"Host": "127.0.0.1:%s" % self.port})
        self.assertEqual(status, 200)
        self.assertEqual(payload["path"], "/v1/health")

    def test_missing_token_is_401(self):
        status, payload = self._request("GET", "/v1/status", {"Host": "127.0.0.1"})
        self.assertEqual(status, 401)

    def test_origin_header_is_403(self):
        status, payload = self._request(
            "GET",
            "/v1/health",
            {"Host": "127.0.0.1", "Origin": "http://example.com"},
        )
        self.assertEqual(status, 403)

    def test_foreign_host_is_403(self):
        status, payload = self._request("GET", "/v1/health", {"Host": "example.com"})
        self.assertEqual(status, 403)

    def test_localhost_host_is_allowed(self):
        status, payload = self._request("GET", "/v1/health", {"Host": "localhost:%s" % self.port})
        self.assertEqual(status, 200)

    def test_large_body_is_413(self):
        body = b"x" * (listener.MAX_BODY + 1)
        headers = self._auth_headers({"Content-Type": "application/json", "Content-Length": str(len(body))})
        status, payload = self._request("POST", "/v1/shutdown", headers, body)
        self.assertEqual(status, 413)

    def test_authorized_request_reaches_the_handler(self):
        status, payload = self._request("GET", "/v1/status", self._auth_headers())
        self.assertEqual(status, 200)
        self.assertEqual(payload["path"], "/v1/status")
