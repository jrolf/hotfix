"""Telegram Bot API client on ``http.client``.

A new connection is opened per call. The bot token never appears in an
exception message or a log line. Tests pass ``transport`` to replace the
network.
"""

import http.client
import json
from urllib.parse import urlparse


class TelegramError(Exception):
    """A Telegram call failed. ``code`` is 0 for a network failure."""

    def __init__(self, code, description, retry_after=0):
        """Store the Telegram error code, a safe description, and retry delay."""
        Exception.__init__(self, description)
        self.code = code
        self.description = description
        self.retry_after = retry_after


def _redact(text, token):
    """Return ``text`` with the token replaced, so a log cannot leak it."""
    body = "" if text is None else str(text)
    secret = "" if token is None else str(token)
    if secret:
        body = body.replace(secret, "[token]")
    return body


def call(api, token, method, params=None, timeout=35, transport=None):
    """POST JSON to ``<api>/bot<token>/<method>`` and return the ``result`` value.

    Raises ``TelegramError`` when ``ok`` is false, the status is not 200, or
    the network fails. The token is stripped from every error string.
    """
    params = params or {}
    if transport is not None:
        try:
            status, text = transport(method, params, timeout)
        except Exception as exc:
            raise TelegramError(0, _redact(str(exc), token), 0)
        return _parse_result(status, text, token)

    parsed = urlparse(api or "https://api.telegram.org")
    host = parsed.hostname or "api.telegram.org"
    port = parsed.port
    path = "/bot%s/%s" % (token, method)
    payload = json.dumps(params).encode("utf-8")
    headers = {"Content-Type": "application/json", "Content-Length": str(len(payload))}
    conn = None
    try:
        if parsed.scheme == "http":
            conn = http.client.HTTPConnection(host, port or 80, timeout=timeout)
        else:
            conn = http.client.HTTPSConnection(host, port or 443, timeout=timeout)
        conn.request("POST", path, body=payload, headers=headers)
        response = conn.getresponse()
        status = response.status
        text = response.read().decode("utf-8", errors="replace")
    except Exception as exc:
        raise TelegramError(0, _redact(str(exc), token), 0)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return _parse_result(status, text, token)


def _parse_result(status, text, token):
    """Return ``result`` or raise ``TelegramError`` from a Bot API response."""
    safe = _redact(text, token)
    data = {}
    try:
        loaded = json.loads(text) if text else {}
        if isinstance(loaded, dict):
            data = loaded
    except ValueError:
        data = {}
    if status != 200 or not data.get("ok"):
        code = data.get("error_code") or status or 0
        description = data.get("description") or safe or "telegram call failed"
        description = _redact(description, token)
        retry_after = 0
        params = data.get("parameters") or {}
        if isinstance(params, dict):
            retry_after = params.get("retry_after") or 0
        raise TelegramError(code, description, retry_after)
    return data.get("result")


def get_me(api, token, transport=None):
    """Return the bot identity from ``getMe``."""
    return call(api, token, "getMe", {}, timeout=20, transport=transport)


def get_updates(api, token, offset, poll_seconds, transport=None):
    """Return new ``message`` updates. The read timeout is ``poll_seconds + 10``."""
    params = {
        "offset": offset,
        "timeout": poll_seconds,
        "allowed_updates": ["message"],
    }
    timeout = int(poll_seconds) + 10
    result = call(api, token, "getUpdates", params, timeout=timeout, transport=transport)
    if not isinstance(result, list):
        return []
    return result


def send_message(api, token, chat_id, text, transport=None):
    """Send one text message."""
    params = {"chat_id": chat_id, "text": text}
    return call(api, token, "sendMessage", params, timeout=20, transport=transport)


def send_typing(api, token, chat_id, transport=None):
    """Show the typing indicator in the chat."""
    params = {"chat_id": chat_id, "action": "typing"}
    return call(api, token, "sendChatAction", params, timeout=20, transport=transport)


def get_webhook_info(api, token, transport=None):
    """Return the current webhook info dict."""
    result = call(api, token, "getWebhookInfo", {}, timeout=20, transport=transport)
    if not isinstance(result, dict):
        return {}
    return result


def classify(error):
    """Return ``unauthorized``, ``conflict``, ``rate``, or ``network``."""
    code = 0
    if isinstance(error, TelegramError):
        code = error.code
    elif isinstance(error, int):
        code = error
    if code == 401:
        return "unauthorized"
    if code == 409:
        return "conflict"
    if code == 429:
        return "rate"
    return "network"


def read_update(update):
    """Return a plain message dict, or ``None`` when the update has no message."""
    if not isinstance(update, dict):
        return None
    message = update.get("message")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    text = message.get("text")
    kind = "other"
    if isinstance(text, str):
        if text.startswith("/"):
            kind = "command"
        else:
            kind = "text"
    user_name = sender.get("first_name") or sender.get("username") or ""
    return {
        "update_id": update.get("update_id") or 0,
        "chat_id": chat.get("id"),
        "chat_type": chat.get("type") or "",
        "user_id": sender.get("id"),
        "user_name": user_name,
        "is_bot": bool(sender.get("is_bot")),
        "date": message.get("date") or 0,
        "kind": kind,
        "text": text if isinstance(text, str) else "",
    }
