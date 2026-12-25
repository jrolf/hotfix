"""A tiny OpenAI-compatible stub for first-run playtests.

It lists one model and answers the wake check: a reply contains ``12`` when
the prompt asks for ``5 + 7``. No real key is required. The playtest points
a local connection at this stub so a setup screen can be walked without
typing a secret.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


PORT = int(os.environ.get("STUB_PORT") or "8765")


class Handler(BaseHTTPRequestHandler):
    """Answer model listing and chat completions."""

    def do_GET(self):
        """List the one stub model."""
        if self.path.rstrip("/").endswith("/models"):
            self._json({"data": [{"id": "stub-model", "object": "model"}]})
            return
        self._json({"ok": True})

    def do_POST(self):
        """Answer a chat completion. The wake check looks for 12."""
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            body = {}
        prompt = json.dumps(body)
        text = "12" if "5 + 7" in prompt or "5+7" in prompt else "stub"
        self._json({
            "choices": [{"message": {"role": "assistant", "content": text}}],
        })

    def log_message(self, fmt, *args):
        """Stay quiet. The playtest does not need the stub's access log."""
        return

    def _json(self, payload):
        """Write one JSON response."""
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    """Serve until the playtest stops the process."""
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.serve_forever()


if __name__ == "__main__":
    main()
