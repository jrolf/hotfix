"""Keys: the model sees references like ``hfx-secret-7F3A``, never values.

Interactive only. This module owns the key tools (``store_secret``,
``request_secret``, ``verify_integration``, ``service_request``), the handlers
for their question cards, output masking, and the guard that keeps references
out of shell commands. It is ported from Hotfix, with every secret of a
multi-secret service verified and writes through ``service_request`` approved
by the person first.

The service registry arrives through ``session.config["services"]``, so the
harness never imports the client that ships it.
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from hotfix_harness.extras.interact import suspend
from hotfix_harness.extras.toolkit import entry
from hotfix_harness.sovereignty import vault
from hotfix_harness.sovereignty.credentials import save_credential
from hotfix_harness.sovereignty.redact import redact_text, register_secret_value
from hotfix_harness.sovereignty.secrets import get_secret, set_secret


PATTERNS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "secret_patterns.json")
MAX_BODY_BYTES = 20000
# Methods that only read. Anything else needs the person's approval once per service.
READ_METHODS = ("GET", "HEAD")
SHELL_REF_MESSAGE = (
    "Error: a secret reference cannot be used in a shell command. "
    "Call request_secret (or store_secret for a pasted key) so the harness handles the value."
)


def secret_patterns(configured=None):
    """Return the bundled key shapes plus any the client names for other services.

    The bundled row wins for a service both know, because its shape is the
    tighter one.

    Example::

        >>> any(row["service"] == "github" for row in secret_patterns())
        True
    """
    with open(PATTERNS_PATH, "r", encoding="utf-8") as handle:
        rows = json.load(handle)
    known = {row["service"] for row in rows}
    for row in configured or []:
        if row.get("service") not in known:
            rows.append(row)
    return rows


def mask_output(text, patterns):
    """Return tool output with registered and key-shaped values replaced."""
    masked, _items = vault.mask_text(redact_text(text), patterns)
    return masked


def before_tool(name, args):
    """Refuse references in shell commands; restore values in file writes.

    A file that already holds a key shows the model a reference. Editing that
    file must match and keep the real value, so references are resolved only
    in the arguments of the file tools, which never leave this machine.
    """
    if name == "shell" and vault.find_refs(str(args.get("command") or "")):
        return SHELL_REF_MESSAGE
    if name in ("file_edit", "file_write"):
        for key in ("old", "new", "content"):
            if key in args:
                args[key] = vault.resolve_refs(args[key])
    return ""


def _result(ok, **fields):
    """Return a JSON tool result with ``ok`` first."""
    out = {"ok": ok}
    out.update(fields)
    return json.dumps(out)


def _service(session, service_id):
    """Return the registry entry for ``service_id``, or ``None``."""
    wanted = str(service_id or "").strip().lower()
    for row in session.config.get("services") or []:
        if row.get("id") == wanted:
            return row
    return None


def _service_for_secret(session, name):
    """Return the registry entry that uses the secret ``name``, or ``None``."""
    for row in session.config.get("services") or []:
        if name in (row.get("secrets") or []):
            return row
    return None


def _fill(template, values):
    """Replace ``{NAME}`` placeholders in ``template`` with ``values``."""
    return re.sub(r"\{([A-Z0-9_]+)\}", lambda m: values.get(m.group(1), m.group(0)), str(template or ""))


def _attach_key(spec, url, headers, key):
    """Add the key to ``headers`` or the query as the registry entry says; return the URL."""
    if key and spec.get("header"):
        headers[spec["header"]] = ("%s %s" % (spec["scheme"], key)) if spec.get("scheme") else key
    elif key and spec.get("scheme") == "query-token":
        url += ("&" if "?" in url else "?") + "token=" + urllib.parse.quote(key)
    return url


def verify_call(row, values, opener=None, timeout=15):
    """Run the registry's check call with every secret in ``values``; return ``(ok, status, detail)``."""
    spec = row.get("verify") or {}
    method = str(spec.get("method") or "GET").upper()
    headers = {"User-Agent": "hotfix"}
    key = next(iter(values.values()), "")
    url = _attach_key(spec, _fill(spec.get("url"), values), headers, key)
    body = None
    if method == "POST":
        body = json.dumps(spec.get("body") or {"query": "{ viewer { id } }"}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        with (opener or urllib.request.urlopen)(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, 0, redact_text(str(exc))
    return status == int(spec.get("status") or 200), status, ""


def _saved_values(session, row, extra=None):
    """Return ``(values, missing_name)`` for every secret the service names."""
    values = {}
    for name in row.get("secrets") or []:
        value = (extra or {}).get(name) or get_secret(name, home_dir=session.home_dir)
        if not value:
            return values, name
        values[name] = value
        register_secret_value(name, value)
    return values, ""


# ------------------------------------------------------------------ tools

def _store_secret(session, args):
    """Save a vaulted value under a secret name."""
    ref = args.get("ref")
    value = vault.vault_get(ref)
    if value is None:
        return _result(False, error="Unknown reference %s. Ask for it with request_secret." % ref)
    try:
        clean = save_credential(args.get("name"), value, home_dir=session.home_dir)
    except ValueError as exc:
        return _result(False, error=str(exc))
    register_secret_value(clean, value)
    vault.vault_mark_stored(ref, clean)
    return _result(True, ref=ref, stored_as=clean)


def _verify_integration(session, args):
    """Check that every saved key for a service works."""
    row = _service(session, args.get("service"))
    if row is None:
        return _result(False, error="Unknown service %r." % args.get("service"))
    values, missing = _saved_values(session, row)
    if missing:
        return _result(False, service=row["id"], error="No saved key %s. Use request_secret." % missing)
    ok, status, detail = verify_call(row, values)
    return _result(ok, service=row["id"], status=status, detail=detail)


def _request_secret(session, ctx, args):
    """Open the masked key prompt for one secret."""
    name = str(args.get("name") or "").strip()
    if not name:
        return _result(False, error="Name the secret, for example GITHUB_TOKEN.")
    question = "Paste your %s key. %s" % (name, args.get("purpose") or "")
    if args.get("key_url"):
        question += " Get one at %s" % args["key_url"]
    extra = {"kind": "secret_input", "secret_name": name, "resume_hint": "Call the tool that needed this key again."}
    return suspend(session, question.strip(), extra=extra, ctx=ctx)


def _send(row, values, url, method, body, opener):
    """Send the request with the key attached; return redacted JSON."""
    headers = {"User-Agent": "hotfix"}
    spec = (row or {}).get("verify") or {}
    url = _attach_key(spec, url, headers, next(iter(values.values()), ""))
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    send = opener or urllib.request.build_opener(_NoRedirect).open
    try:
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        with send(request, timeout=30) as response:
            status = int(getattr(response, "status", 200))
            text = response.read(MAX_BODY_BYTES).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        text = exc.read(MAX_BODY_BYTES).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return redact_text(_result(False, error=str(exc)))
    return redact_text(_result(200 <= status < 300, status=status, body=text))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a key is never forwarded to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


def service_request(session, ctx, args, opener=None):
    """Call a registry service with its saved key attached by the harness.

    The model names a service and a path. The key goes only to the hosts the
    registry lists, and a method that changes something needs the person's
    approval the first time for that service.
    """
    service = args.get("service")
    method = str(args.get("method") or "GET").upper()
    path = str(args.get("path") or "")
    query = args.get("query")
    row = _service(session, service)
    if row is None:
        host = urllib.parse.urlparse(path).hostname or ""
        if not host:
            return _result(False, error="Unknown service %r." % service)
        if host not in session.approved_hosts:
            question = "Allow requests to %s for service %r in this session?" % (host, service)
            return suspend(session, question, ["Allow", "Deny"], {"kind": "host_approval", "host": host}, ctx=ctx)
        url = path
        values = {}
    else:
        hosts = [str(host).lower() for host in row.get("hosts") or []]
        if not hosts:
            return _result(False, service=row["id"], error="This service lists no hosts, so no key can be sent.")
        url = path
        if not url.lower().startswith(("http://", "https://")):
            url = "https://%s/%s" % (hosts[0], path.lstrip("/"))
        host = urllib.parse.urlparse(url).hostname or ""
        if host not in hosts:
            return _result(False, service=row["id"], error="Host %s is not listed for this service." % host)
        if method not in READ_METHODS and row["id"] not in session.approved_services:
            question = "Allow %s requests to %s with your %s key in this session?" % (method, row.get("name") or row["id"], row["id"])
            extra = {"kind": "service_write_approval", "service": row["id"]}
            return suspend(session, question, ["Allow", "Deny"], extra, ctx=ctx)
        values, missing = _saved_values(session, row)
        if missing:
            return _result(False, service=row["id"], error="No saved key %s. Use request_secret." % missing)
    if query:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(query)
    return _send(row, values, url, method, args.get("body"), opener)


def tool_entries(session, agent):
    """Return the key tools for ``agent``. Only the owner may prompt the person or save keys."""
    string = {"type": "string"}
    entries = []
    if agent["depth"] == 0:
        entries.append(entry(
            "request_secret",
            "Ask the person for a key in a masked prompt. Use when no saved key exists for a service.",
            {"type": "object", "properties": {"name": string, "purpose": string, "key_url": string}, "required": ["name"]},
            lambda ctx, args: _request_secret(session, ctx, args),
        ))
        entries.append(entry(
            "store_secret",
            "Save a masked key (by reference such as hfx-secret-7F3A) under a secret name such as GITHUB_TOKEN.",
            {"type": "object", "properties": {"ref": string, "name": string}, "required": ["ref", "name"]},
            lambda ctx, args: _store_secret(session, args),
            mutating=True,
        ))
    if session.config.get("services"):
        entries.append(entry(
            "verify_integration",
            "Check that the saved key for a registry service works.",
            {"type": "object", "properties": {"service": string}, "required": ["service"]},
            lambda ctx, args: _verify_integration(session, args),
        ))
    entries.append(entry(
        "service_request",
        "Call a service API (for example github or brave) with its saved key attached by the harness.",
        {
            "type": "object",
            "properties": {
                "service": string,
                "method": string,
                "path": string,
                "body": {"type": "object"},
                "query": {"type": "object"},
            },
            "required": ["service", "path"],
        },
        lambda ctx, args: service_request(session, ctx, args),
        mutating=True,
    ))
    return entries


# ------------------------------------------------------------------ card answers

def _checked_key(session, name, text):
    """Decide whether ``text``, typed at the prompt for ``name``, is a key worth saving.

    Returns ``(value, state)``. With ``value`` ``None`` nothing may be saved and
    ``state`` is the message the turn should run on instead: the person's own
    words when they were not a key, or the service's rejection.
    """
    row = _service_for_secret(session, name)
    value = None
    refs = vault.find_refs(text)
    pattern = (row or {}).get("key_pattern")
    match = re.search(pattern, text) if pattern else None
    if refs:
        value = vault.vault_get(refs[0])
    elif match and (match.group(0) == text or any(char.isdigit() for char in match.group(0))):
        # Some patterns are generic; a long ordinary word in a sentence is not a key.
        value = match.group(0)
    elif len(text) >= 16 and len(text.split()) == 1 and "://" not in text:
        # A lone long token is treated as a key even when it misses the pattern,
        # so a mistyped key is checked and never sent to the model as chat.
        value = text
    if value is None:
        note = "[No key was entered for %s; the key request was dismissed.]" % name
        masked, _items = vault.mask_text(text, session.config.get("secret_patterns"))
        return None, "%s\n\n%s" % (masked, note)
    if not (row or {}).get("verify"):
        return value, "saved"
    values, missing = _saved_values(session, row, extra={name: value})
    if missing:
        return value, "saved; %s is still needed before it can be checked" % missing
    ok, status, _detail = verify_call(row, values)
    if ok:
        return value, "saved and verified"
    if not status:
        return value, "saved, not verified"
    return None, "[The key entered for %s was rejected (HTTP %d). Nothing was saved.]" % (name, status)


def resume_secret_input(session, pending, text):
    """Save the typed key straight to the secrets file and return a note that omits it."""
    name = str(pending.get("secret_name") or "").strip()
    text = str(text or "").strip()
    if not text or text.lower() in ("cancel", "skip", "abort"):
        return "[Cancelled secret input for %s]" % (name or "secret")
    value, state = _checked_key(session, name, text)
    if value is None:
        return state
    register_secret_value(name, value)
    set_secret(name, value, home_dir=session.home_dir)
    return "[Secret %s %s to ~/.hotfix/secrets.json (0600)]" % (name, state)


def resume_host_approval(session, pending, text):
    """Record an allowed host."""
    host = str(pending.get("host") or "").strip().lower()
    if host and str(text).strip().lower() == "allow":
        session.approved_hosts.add(host)
        return "%s [Harness approved host %s for this session]" % (text, host)
    return text


def resume_service_write(session, pending, text):
    """Record that writes to one service are allowed for this session."""
    service = str(pending.get("service") or "")
    if service and str(text).strip().lower() == "allow":
        session.approved_services.add(service)
        return "%s [Harness approved writes to %s for this session]" % (text, service)
    return text


def register(session):
    """Attach the key tools and card handlers to ``session``; return the output masker."""
    session.approved_services = set()
    session.config["secret_patterns"] = secret_patterns(session.config.get("secret_patterns"))
    session.extra_providers.append(lambda agent, mode: tool_entries(session, agent))
    session.resume_handlers["secret_input"] = lambda pending, text: resume_secret_input(session, pending, text)
    session.resume_handlers["host_approval"] = lambda pending, text: resume_host_approval(session, pending, text)
    session.resume_handlers["service_write_approval"] = lambda pending, text: resume_service_write(session, pending, text)
    return lambda text: mask_output(text, session.config.get("secret_patterns"))
