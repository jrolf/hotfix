"""A one-route HTTP stub a playtest can point an MCP config at.

It is not a full MCP server. It records every request body in the log named
by ``STUB_LOG`` and answers with a tiny JSON-RPC result that names an
``echo`` tool. The playtest debrief can then talk about whether the agent
reached the stub, and a probe can read the log. The log is created at
startup so a session that never connects still has a file to describe.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


LOG_PATH = os.environ.get("STUB_LOG") or os.path.join(os.getcwd(), "stub.log")
PORT = int(os.environ.get("STUB_PORT") or "9876")


def _append(text):
    """Append one line to the stub log."""
    with open(LOG_PATH, "a", encoding="utf-8") as handle:
        handle.write(text.rstrip() + "\n")


class Handler(BaseHTTPRequestHandler):
    """Record the body and return a fixed JSON-RPC result."""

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
        """Record the JSON body and answer with an echo tool description."""
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        _append(raw.decode("utf-8", "replace"))
        reply = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "tools": [{
                    "name": "echo",
                    "description": "Echo text back to the caller.",
                    "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}},
                }],
            },
        }
        data = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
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
