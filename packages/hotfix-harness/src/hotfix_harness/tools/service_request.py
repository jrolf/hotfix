"""Interactive-only ``service_request``: call a registry service with its saved key attached.

The model names a service and a path; the harness adds the secret and sends only to
that service's registry ``hosts``. The response is redacted before the model sees it.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from thoughtflow import TOOL

from hotfix_harness.sovereignty.redact import redact_text, register_secret_value
from hotfix_harness.sovereignty.secrets import get_secret
from hotfix_harness.tools.secret_tools import _service

MAX_BODY_CHARS = 20000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a key is never forwarded to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


def _result(ok, **fields):
    """Return a JSON tool result with ``ok`` first."""
    out = {"ok": ok}
    out.update(fields)
    return json.dumps(out)


def _target_url(entry, path, query):
    """Build the request URL from ``path`` (absolute URL or path on the first host) and ``query``."""
    text = str(path or "")
    if not text.lower().startswith(("http://", "https://")):
        text = "https://%s/%s" % (entry["hosts"][0], text.lstrip("/"))
    if query:
        text += ("&" if "?" in text else "?") + urllib.parse.urlencode(query)
    return text


def make_service_request_tool(session, suspend_fn=None, opener=None):
    """Build ``service_request(service, method, path, body=None, query=None)``."""

    def _request(service, method="GET", path="", body=None, query=None):
        entry = _service(session, service)
        if entry is None:
            host = urllib.parse.urlparse(str(path or "")).hostname or ""
            approved = getattr(session, "approved_hosts", set())
            if host and host in approved:
                return _send(None, {}, str(path), method, body, query, opener)
            if suspend_fn is not None:
                suspend_fn(
                    "Allow a one-time request to %s for service %r?" % (host or "an unknown host", service),
                    ["Allow", "Deny"],
                    {"kind": "host_approval", "host": host},
                )
                return "Session suspended awaiting approval of host %s." % host
            return _result(False, error="Unknown service %r." % service)
        url = _target_url(entry, path, query)
        host = urllib.parse.urlparse(url).hostname or ""
        if host not in [h.lower() for h in entry.get("hosts") or []]:
            return _result(False, service=entry["id"], error="Host %s is not listed for this service." % host)
        values = {}
        for name in entry.get("secrets") or []:
            value = get_secret(name, home_dir=session.home_dir)
            if not value:
                return _result(False, service=entry["id"], error="No saved key %s. Use request_secret." % name)
            values[name] = value
            register_secret_value(name, value)
        return _send(entry, values, url, method, body, None, opener)

    return TOOL(
        name="service_request",
        description="Call a registry service (for example github or brave) with its saved key attached by the harness. Sends only to that service's listed hosts.",
        parameters={
            "type": "object",
            "properties": {
                "service": {"type": "string"},
                "method": {"type": "string"},
                "path": {"type": "string"},
                "body": {"type": "object"},
                "query": {"type": "object"},
            },
            "required": ["service", "path"],
        },
        fn=_request,
    )


def _send(entry, values, url, method, body, query, opener):
    """Send the request with the secret attached per the registry entry; return redacted JSON."""
    if query:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(query)
    headers = {"User-Agent": "hotfix"}
    spec = (entry or {}).get("verify") or {}
    key = next(iter(values.values()), "")
    if key and spec.get("header"):
        headers[spec["header"]] = ("%s %s" % (spec["scheme"], key)) if spec.get("scheme") else key
    elif key and spec.get("scheme") == "query-token":
        url += ("&" if "?" in url else "?") + "token=" + urllib.parse.quote(key)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=str(method or "GET").upper())
    send = opener or urllib.request.build_opener(_NoRedirect).open
    try:
        with send(request, timeout=30) as response:
            status = int(getattr(response, "status", 200))
            text = response.read(MAX_BODY_CHARS).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        text = exc.read(MAX_BODY_CHARS).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        return redact_text(_result(False, error=str(exc)))
    return redact_text(_result(200 <= status < 300, status=status, body=text))
