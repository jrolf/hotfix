"""A small caller of the control API.

The command line, Hotfix Coder, and any later client use this module. It reads
the port from ``runtime.json`` and the token from ``control.token``. It never
starts the server.
"""

import http.client
import json
import os
import time

from hotfix_server import store


class ServerDown(Exception):
    """The server is not running, or the control API did not answer."""


class ServerError(Exception):
    """The server answered with an error status."""

    def __init__(self, status, message):
        """Store the HTTP status and the error sentence."""
        Exception.__init__(self, message)
        self.status = status
        self.message = message


def process_alive(pid):
    """Return True while process ``pid`` is running."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def runtime(home_dir=None):
    """Return the saved ``runtime.json`` dict, or an empty dict."""
    path = os.path.join(store.server_home(home_dir), "runtime.json")
    data = store.read_json(path, default={})
    if not isinstance(data, dict):
        return {}
    return data


def heartbeat_age(home_dir=None):
    """Return the age of the heartbeat file in seconds, or ``None`` when missing."""
    path = os.path.join(store.server_home(home_dir), "heartbeat")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    return time.time() - mtime


def is_running(home_dir=None):
    """Return True when runtime says on, the pid is alive, and the heartbeat is fresh."""
    info = runtime(home_dir)
    if info.get("state") != "on":
        return False
    if not process_alive(info.get("pid")):
        return False
    age = heartbeat_age(home_dir)
    if age is None or age >= 20:
        return False
    return True


def _token(home_dir=None):
    """Return the control token, or ``""``."""
    path = os.path.join(store.server_home(home_dir), "control.token")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def call(method, path, body=None, home_dir=None, timeout=5):
    """Call the control API and return the body dict.

    Raises ``ServerDown`` when the server cannot be reached, and
    ``ServerError`` when it answers with a status other than 200.
    """
    info = runtime(home_dir)
    port = info.get("port")
    if not port:
        raise ServerDown("The Hotfix server is not running.")
    token = _token(home_dir)
    payload = None
    headers = {"Host": "127.0.0.1:%s" % port}
    if path != "/v1/health":
        headers["Authorization"] = "Bearer %s" % token
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(payload))
    try:
        conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        status = response.status
        conn.close()
    except OSError as exc:
        raise ServerDown(str(exc))
    text = raw.decode("utf-8") if raw else "{}"
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        data = {"error": text}
    if not isinstance(data, dict):
        data = {"value": data}
    if status != 200:
        message = data.get("error") or text or "request failed"
        raise ServerError(status, message)
    return data
