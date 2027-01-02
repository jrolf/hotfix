"""Loopback HTTP adapter over the route functions.

The listener binds ``127.0.0.1`` only. It refuses a browser Origin, a Host that
is not loopback, a body over 256 KiB, and more than 16 requests at once. Every
path except ``/v1/health`` needs the control token. Nothing is logged per
request, so an idle server stays quiet.
"""

from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
import hmac
import json
from urllib.parse import parse_qs
from urllib.parse import urlparse
import threading


MAX_IN_FLIGHT = 16
MAX_BODY = 262144
SOCKET_TIMEOUT = 10


def _host_ok(host_header):
    """Return True when ``Host`` is loopback, with an optional port."""
    host = (host_header or "").strip().lower()
    if not host:
        return False
    name = host
    if host.startswith("["):
        return False
    if ":" in host:
        name, _sep, port = host.rpartition(":")
        if not port.isdigit():
            return False
    return name in ("127.0.0.1", "localhost")


def serve(host, port, handle, token):
    """Start a threading HTTP server and return it.

    ``handle`` is called with ``{"method", "path", "query", "body"}`` and must
    return ``{"status", "body"}``. The caller is responsible for
    ``shutdown`` and ``server_close``.
    """
    in_flight = {"count": 0}
    lock = threading.Lock()
    expected = "" if token is None else str(token)

    class Handler(BaseHTTPRequestHandler):
        """One request. Checks run in the order the plan names."""

        timeout = SOCKET_TIMEOUT

        def log_message(self, format, *args):
            """Stay quiet. Per-request logs would fill the disk and wake the disk."""
            return

        def _write(self, status, body):
            """Write one JSON response."""
            payload = json.dumps(body if body is not None else {}).encode("utf-8")
            self.send_response(int(status))
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _refuse_or_dispatch(self):
            """Apply the admission checks, then call ``handle``."""
            with lock:
                if in_flight["count"] >= MAX_IN_FLIGHT:
                    self._write(503, {"error": "too many requests"})
                    return
                in_flight["count"] += 1
            try:
                if self.headers.get("Origin"):
                    self._write(403, {"error": "origin refused"})
                    return
                if not _host_ok(self.headers.get("Host")):
                    self._write(403, {"error": "host refused"})
                    return
                length_text = self.headers.get("Content-Length") or "0"
                try:
                    length = int(length_text)
                except ValueError:
                    self._write(400, {"error": "bad content length"})
                    return
                if length > MAX_BODY:
                    self._write(413, {"error": "body too large"})
                    return
                raw = b""
                if length > 0:
                    raw = self.rfile.read(length)
                parsed = urlparse(self.path)
                path = parsed.path
                if path != "/v1/health":
                    header = self.headers.get("Authorization") or ""
                    prefix = "Bearer "
                    given = header[len(prefix):] if header.startswith(prefix) else ""
                    if not hmac.compare_digest(given, expected):
                        self._write(401, {"error": "unauthorized"})
                        return
                body = {}
                if raw:
                    try:
                        loaded = json.loads(raw.decode("utf-8"))
                    except ValueError:
                        self._write(400, {"error": "body must be JSON"})
                        return
                    if isinstance(loaded, dict):
                        body = loaded
                    else:
                        self._write(400, {"error": "body must be a JSON object"})
                        return
                query = parse_qs(parsed.query)
                request = {
                    "method": self.command,
                    "path": path,
                    "query": query,
                    "body": body,
                }
                try:
                    result = handle(request)
                except Exception as exc:
                    self._write(500, {"error": str(exc)})
                    return
                status = 500
                payload = {"error": "bad handler result"}
                if isinstance(result, dict):
                    status = result.get("status") or 500
                    payload = result.get("body")
                    if payload is None:
                        payload = {}
                self._write(status, payload)
            finally:
                with lock:
                    in_flight["count"] -= 1

        def do_GET(self):
            """Handle GET."""
            self._refuse_or_dispatch()

        def do_POST(self):
            """Handle POST."""
            self._refuse_or_dispatch()

        def do_PUT(self):
            """Handle PUT."""
            self._refuse_or_dispatch()

        def do_DELETE(self):
            """Handle DELETE."""
            self._refuse_or_dispatch()

    server = ThreadingHTTPServer((host, int(port)), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="hotfix-server-http")
    thread.daemon = True
    thread.start()
    server._hotfix_thread = thread
    return server


def serve_ingress(host, port, handle):
    """Start the ingress listener. Auth is an API key, not the control token.

    Control routes are not served here. The body cap is 256 KiB. A non-object
    JSON body is kept as parsed data so a webhook can send a list or a string.
    """
    in_flight = {"count": 0}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        """One ingress request."""

        timeout = SOCKET_TIMEOUT

        def log_message(self, format, *args):
            """Stay quiet."""
            return

        def _write(self, status, body):
            """Write one JSON response."""
            payload = json.dumps(body if body is not None else {}).encode("utf-8")
            self.send_response(int(status))
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _refuse_or_dispatch(self):
            """Apply ingress admission, then call ``handle``."""
            with lock:
                if in_flight["count"] >= MAX_IN_FLIGHT:
                    self._write(503, {"error": "too many requests"})
                    return
                in_flight["count"] += 1
            try:
                if self.headers.get("Origin"):
                    self._write(403, {"error": "origin refused"})
                    return
                length_text = self.headers.get("Content-Length") or "0"
                try:
                    length = int(length_text)
                except ValueError:
                    self._write(400, {"error": "bad content length"})
                    return
                if length > MAX_BODY:
                    self._write(413, {"error": "body too large"})
                    return
                raw = b""
                if length > 0:
                    raw = self.rfile.read(length)
                parsed = urlparse(self.path)
                body = {}
                if raw:
                    try:
                        body = json.loads(raw.decode("utf-8"))
                    except ValueError:
                        body = raw.decode("utf-8", errors="replace")
                query = parse_qs(parsed.query)
                headers = {}
                for name in self.headers:
                    headers[name] = self.headers.get(name)
                request = {
                    "method": self.command,
                    "path": parsed.path,
                    "query": query,
                    "body": body,
                    "headers": headers,
                    "address": self.client_address[0] if self.client_address else "",
                }
                try:
                    result = handle(request)
                except Exception as exc:
                    self._write(500, {"error": str(exc)})
                    return
                status = 500
                payload = {"error": "bad handler result"}
                if isinstance(result, dict):
                    status = result.get("status") or 500
                    payload = result.get("body")
                    if payload is None:
                        payload = {}
                self._write(status, payload)
            finally:
                with lock:
                    in_flight["count"] -= 1

        def do_GET(self):
            """Handle GET."""
            self._refuse_or_dispatch()

        def do_POST(self):
            """Handle POST."""
            self._refuse_or_dispatch()

        def do_DELETE(self):
            """Handle DELETE."""
            self._refuse_or_dispatch()

    server = ThreadingHTTPServer((host, int(port)), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="hotfix-server-ingress")
    thread.daemon = True
    thread.start()
    server._hotfix_thread = thread
    return server
