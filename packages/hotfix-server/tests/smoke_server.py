"""Loopback smoke for the Hotfix server. Not collected by unittest discover.

Starts a fake Bot API, points the core at it, feeds one paired text message,
and prints PASS when the fixed reply is sent.
"""

from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
import json
import os
import sys
import tempfile
import threading
import time

HERE = os.path.abspath(os.path.dirname(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "src"))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from hotfix_server import bots
from hotfix_server import core
from hotfix_server import settings
from hotfix_server import store
import server_fixtures


class FakeBotApi(BaseHTTPRequestHandler):
    """A tiny Bot API that delivers one update and records sendMessage."""

    updates = []
    sent = []

    def log_message(self, format, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            params = json.loads(raw.decode("utf-8"))
        except ValueError:
            params = {}
        method = self.path.rsplit("/", 1)[-1]
        result = True
        if method == "getMe":
            result = {"id": int(server_fixtures.BOT_ID), "username": "hotfix_bot", "first_name": "Hotfix"}
        elif method == "getWebhookInfo":
            result = {"url": ""}
        elif method == "getUpdates":
            result = list(FakeBotApi.updates)
            FakeBotApi.updates = []
        elif method == "sendMessage":
            FakeBotApi.sent.append(params)
            result = {"message_id": 1}
        elif method == "sendChatAction":
            result = True
        payload = json.dumps({"ok": True, "result": result}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main():
    """Run the smoke and print PASS or FAIL."""
    FakeBotApi.updates = []
    FakeBotApi.sent = []
    api = ThreadingHTTPServer(("127.0.0.1", 0), FakeBotApi)
    api_thread = threading.Thread(target=api.serve_forever)
    api_thread.daemon = True
    api_thread.start()
    api_port = api.server_address[1]

    tmp = tempfile.TemporaryDirectory()
    home = tmp.name
    os.environ["HOTFIX_HOME"] = home
    settings.save({"telegram_api": "http://127.0.0.1:%s" % api_port, "control_port": 18791, "cold_check_seconds": 5}, home)
    server_fixtures.save_bot(home, paired=True)
    stub = os.path.join(HERE, "stub_worker.py")
    os.environ["HOTFIX_SERVER_WORKER"] = json.dumps([sys.executable, stub])
    FakeBotApi.updates = [server_fixtures.message_update(1, "hello from smoke", date=time.time())]

    passed = {"ok": False}

    def wait_and_stop():
        """Watch for the echo reply, then ask the core to stop."""
        deadline = time.time() + 15
        while time.time() < deadline:
            for item in FakeBotApi.sent:
                text = item.get("text") or ""
                if text.startswith("echo:") and "hello from smoke" in text:
                    passed["ok"] = True
                    break
            if passed["ok"]:
                break
            time.sleep(0.2)
        try:
            from hotfix_server import client

            if client.is_running(home):
                client.call("POST", "/v1/shutdown", home_dir=home, timeout=5)
        except Exception:
            pass

    waiter = threading.Thread(target=wait_and_stop)
    waiter.daemon = True
    waiter.start()
    core.main()
    waiter.join(timeout=5)
    api.shutdown()
    api.server_close()
    tmp.cleanup()
    if passed["ok"]:
        sys.stdout.write("PASS\n")
        return 0
    sys.stdout.write("FAIL\n")
    sys.stdout.write("sent=%s\n" % FakeBotApi.sent)
    return 1


if __name__ == "__main__":
    sys.exit(main())
