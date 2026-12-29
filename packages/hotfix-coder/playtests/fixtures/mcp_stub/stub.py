"""A small MCP server a playtest can point an MCP config at.

It speaks JSON-RPC over HTTP. ``handle_rpc`` is the pure protocol: it echoes
the request id, answers the handshake and the one ``echo`` tool, and returns
None for a notification. The HTTP handler sends ``Mcp-Session-Id`` on the
initialize reply and answers a notification with 202 and no body. Every
request body is appended to ``STUB_LOG``.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


LOG_PATH = os.environ.get("STUB_LOG") or os.path.join(os.getcwd(), "stub.log")
PORT = int(os.environ.get("STUB_PORT") or "9876")
SESSION_ID = "playtest-mcp-stub"


def _append(text):
    """Append one line to the stub log."""
    with open(LOG_PATH, "a", encoding="utf-8") as handle:
        handle.write(text.rstrip() + "\n")


def handle_rpc(message):
    """Return the JSON-RPC reply for ``message``, or None for a notification.

    The reply echoes ``id``. ``initialize`` keeps the protocol version the
    client sent. ``tools/list`` names the one ``echo`` tool. ``tools/call``
    for ``echo`` returns the ``text`` argument. Any other method is error
    -32601.
    """
    if not isinstance(message, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }
    method = str(message.get("method") or "")
    ident = message.get("id")
    if ident is None:
        return None
    params = message.get("params") or {}
    if method == "initialize":
        version = str(params.get("protocolVersion") or "2025-03-26")
        return {
            "jsonrpc": "2.0",
            "id": ident,
            "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "playtest-mcp-stub", "version": "1.0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": ident, "result": {}}
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": ident,
            "result": {
                "tools": [{
                    "name": "echo",
                    "description": "Echo text back to the caller.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"text": {"type": "string"}},
                    },
                }],
            },
        }
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if name != "echo":
            return {
                "jsonrpc": "2.0",
                "id": ident,
                "error": {"code": -32601, "message": "Unknown tool"},
            }
        text = str(arguments.get("text") or "")
        return {
            "jsonrpc": "2.0",
            "id": ident,
            "result": {"content": [{"type": "text", "text": text}]},
        }
    return {
        "jsonrpc": "2.0",
        "id": ident,
        "error": {"code": -32601, "message": "Method not found"},
    }


class Handler(BaseHTTPRequestHandler):
    """Record the body and answer through ``handle_rpc``."""

    def do_GET(self):
        """Answer a health check."""
        _append("GET %s" % self.path)
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        """Record the JSON body and return the JSON-RPC reply."""
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        _append(raw.decode("utf-8", "replace"))
        try:
            message = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            message = {}
        reply = handle_rpc(message)
        if reply is None:
            self.send_response(202)
            self.end_headers()
            return
        data = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if str((message or {}).get("method") or "") == "initialize":
            self.send_header("Mcp-Session-Id", SESSION_ID)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        """Drop the default stderr access log. The stub log is the record."""
        return


def main():
    """Listen until the playtest stops the process."""
    _append("ready")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
