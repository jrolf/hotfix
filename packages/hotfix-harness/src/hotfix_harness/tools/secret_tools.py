"""Interactive-only key tools: ``store_secret``, ``verify_integration``, ``request_secret``.

The model only ever sees references like ``hfx-secret-7F3A``. These tools turn a
reference into a saved secret, a live check, or a masked key prompt. The service
registry arrives through ``session.config["services"]`` so the harness never imports the coder.
"""

import json
import re
import urllib.error
import urllib.request

from thoughtflow import TOOL

from hotfix_harness.sovereignty import vault
from hotfix_harness.sovereignty.credentials import save_credential
from hotfix_harness.sovereignty.redact import redact_text, register_secret_value
from hotfix_harness.sovereignty.secrets import get_secret

SHELL_REF_MESSAGE = (
    "Error: a secret reference cannot be used in a shell command. "
    "Call request_secret (or store_secret for a pasted key) so the harness handles the value."
)


def shell_has_reference(command):
    """Return True when ``command`` names a reference the vault holds."""
    return bool(vault.find_refs(str(command or "")))


def _service(session, service_id):
    """Return the registry entry for ``service_id`` or None."""
    for entry in session.config.get("services") or []:
        if entry.get("id") == str(service_id or "").strip().lower():
            return entry
    return None


def _fill(template, values):
    """Replace ``{NAME}`` placeholders in ``template`` with ``values``."""
    return re.sub(r"\{([A-Z0-9_]+)\}", lambda m: values.get(m.group(1), m.group(0)), str(template or ""))


def verify_call(entry, values, opener=None, timeout=15):
    """Run the registry verify call with ``values`` (secret name to value); return ``(ok, status, detail)``."""
    spec = entry.get("verify") or {}
    url = _fill(spec.get("url"), values)
    headers = {"User-Agent": "hotfix"}
    key = next(iter(values.values()), "")
    if spec.get("header"):
        headers[spec["header"]] = ("%s %s" % (spec["scheme"], key)) if spec.get("scheme") else key
    elif spec.get("scheme") == "query-token":
        url += ("&" if "?" in url else "?") + "token=" + key
    body = None
    if str(spec.get("method") or "GET").upper() == "POST":
        body = json.dumps(spec.get("body") or {"query": "{ viewer { id } }"}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method=str(spec.get("method") or "GET").upper())
    try:
        with (opener or urllib.request.urlopen)(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
    except (urllib.error.URLError, OSError) as exc:
        return False, 0, redact_text(str(exc))
    return status == int(spec.get("status") or 200), status, ""


def make_store_secret_tool(session):
    """Build ``store_secret(ref, name)``: save a vaulted value under a secret name."""

    def _store(ref, name):
        value = vault.vault_get(ref)
        if value is None:
            return json.dumps({"ok": False, "error": "Unknown reference %s. Ask for it with request_secret." % ref})
        try:
            clean = save_credential(name, value, home_dir=session.home_dir)
        except ValueError as exc:
            return json.dumps({"ok": False, "error": str(exc)})
        register_secret_value(clean, value)
        vault.vault_mark_stored(ref, clean)
        return json.dumps({"ok": True, "ref": ref, "stored_as": clean})

    return TOOL(
        name="store_secret",
        description="Save a masked key (by reference such as hfx-secret-7F3A) under a secret name such as GITHUB_TOKEN.",
        parameters={"type": "object", "properties": {"ref": {"type": "string"}, "name": {"type": "string"}}, "required": ["ref", "name"]},
        fn=_store,
    )


def make_verify_integration_tool(session, opener=None):
    """Build ``verify_integration(service)``: run the registry's check call with the stored or vaulted key."""

    def _verify(service):
        entry = _service(session, service)
        if entry is None:
            return json.dumps({"ok": False, "error": "Unknown service %r." % service})
        values = {}
        for name in entry.get("secrets") or []:
            value = get_secret(name, home_dir=session.home_dir)
            if not value:
                return json.dumps({"ok": False, "service": entry["id"], "error": "No saved key %s. Use request_secret." % name})
            values[name] = value
        ok, status, detail = verify_call(entry, values, opener=opener)
        return json.dumps({"ok": ok, "service": entry["id"], "status": status, "detail": detail})

    return TOOL(
        name="verify_integration",
        description="Check that the saved key for a registry service works, using the registry's verify call.",
        parameters={"type": "object", "properties": {"service": {"type": "string"}}, "required": ["service"]},
        fn=_verify,
    )


def make_request_secret_tool(session, suspend_fn):
    """Build ``request_secret(name, purpose, key_url)``: open the masked ``secret_input`` card."""

    def _request(name, purpose="", key_url=""):
        question = "Paste your %s key. %s" % (name, purpose)
        if key_url:
            question += " Get one at %s" % key_url
        suspend_fn(question.strip(), None, {"kind": "secret_input", "secret_name": str(name).strip(), "resume_hint": "Call the tool that needed this key again."})
        return "Session suspended awaiting %s." % name

    return TOOL(
        name="request_secret",
        description="Ask the person for a key in a masked prompt. Use when no saved key exists for a service.",
        parameters={"type": "object", "properties": {"name": {"type": "string"}, "purpose": {"type": "string"}, "key_url": {"type": "string"}}, "required": ["name"]},
        fn=_request,
    )
