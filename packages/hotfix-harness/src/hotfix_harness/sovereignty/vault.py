"""In-memory session vault: pasted keys become references like ``hfx-secret-7F3A``.

A key pasted into the composer is replaced by a reference before it reaches memory, the
event log, any listener, or a model request. The value lives only in this module's dict
until the process ends, or until ``store_secret`` writes it to the secrets file.
Nothing here imports the coder: the client passes per-service patterns in.
"""

import re
import secrets as _stdlib_secrets
import threading


_VAULT = {}
_LOCK = threading.Lock()

REF_RE = re.compile(r"hfx-secret-[0-9A-F]{4}")
_KEYWORD_RE = re.compile(r"(key|token|secret|password|passwd|bearer)", re.IGNORECASE)
_GENERAL_RE = re.compile(r"[A-Za-z0-9_\-]{24,}")
_HOTFIX_KEY_RE = re.compile(r"hfx_key_[A-Za-z0-9]{33}")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_HASH_RE = re.compile(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}")
_HEX_RE = re.compile(r"[0-9a-fA-F]+")
CONTEXT_CHARS = 60


def clear_vault():
    """Drop every reference and value (end of session, and isolated tests)."""
    with _LOCK:
        _VAULT.clear()


def has_items():
    """Return True when at least one reference is held."""
    with _LOCK:
        return bool(_VAULT)


def vault_put(value, service=""):
    """Hold ``value`` and return its reference; the same value always gets the same reference."""
    with _LOCK:
        for ref, row in _VAULT.items():
            if row["value"] == value:
                return ref
        ref = "hfx-secret-%s" % _stdlib_secrets.token_hex(2).upper()
        while ref in _VAULT:
            ref = "hfx-secret-%s" % _stdlib_secrets.token_hex(2).upper()
        _VAULT[ref] = {"value": value, "service": str(service or ""), "stored_as": ""}
        return ref


def vault_get(ref):
    """Return the held value for ``ref``, or None when the reference is unknown."""
    with _LOCK:
        row = _VAULT.get(str(ref or "").strip())
        return row["value"] if row else None


def vault_info(ref):
    """Return ``{"service", "stored_as"}`` for ``ref`` without the value, or None."""
    with _LOCK:
        row = _VAULT.get(str(ref or "").strip())
        if not row:
            return None
        return {"service": row["service"], "stored_as": row["stored_as"]}


def vault_mark_stored(ref, name):
    """Record that ``ref`` was saved under secret ``name``."""
    with _LOCK:
        if ref in _VAULT:
            _VAULT[ref]["stored_as"] = str(name)


def find_refs(text):
    """Return the references in ``text`` that this vault holds, in order of appearance."""
    if not isinstance(text, str):
        return []
    with _LOCK:
        return [ref for ref in REF_RE.findall(text) if ref in _VAULT]


def resolve_refs(text):
    """Replace every held reference in ``text`` with its value (provider key and MCP setup)."""
    if not isinstance(text, str) or not has_items():
        return text
    with _LOCK:
        return REF_RE.sub(lambda m: _VAULT[m.group(0)]["value"] if m.group(0) in _VAULT else m.group(0), text)


def replace_values(text):
    """Replace every held value in ``text`` with its reference (longest value first)."""
    if not isinstance(text, str):
        return text
    with _LOCK:
        if not _VAULT:
            return text
        pairs = sorted(((row["value"], ref) for ref, row in _VAULT.items()), key=lambda p: len(p[0]), reverse=True)
    for value, ref in pairs:
        if value in text:
            text = text.replace(value, ref)
    return text


def mask_object(value):
    """Copy plain dicts and lists, replacing every held value in each string leaf."""
    if not has_items():
        return value
    if isinstance(value, str):
        return replace_values(value)
    if isinstance(value, dict):
        return {k: mask_object(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask_object(item) for item in value]
    return value


def patterns_from_registry(registry):
    """Turn service registry entries into the pattern dicts ``detect_secrets`` reads."""
    rows = []
    for entry in registry or []:
        if entry.get("key_pattern"):
            rows.append({
                "service": str(entry.get("id") or ""),
                "name": str(entry.get("name") or ""),
                "pattern": str(entry["key_pattern"]),
            })
    return rows


def _excluded(value):
    """Return True for shapes that are almost never keys: UUIDs and 40 or 64 character hex hashes."""
    return bool(_UUID_RE.fullmatch(value) or _HASH_RE.fullmatch(value))


def _near_keyword(text, start, extra=()):
    """Return True when "key", "token", "secret" (or a service word) sits just before ``start`` on its line."""
    line_start = text.rfind("\n", 0, start) + 1
    before = text[max(line_start, start - CONTEXT_CHARS):start].lower()
    return bool(_KEYWORD_RE.search(before)) or any(word and word in before for word in extra)


def _overlaps(span, taken):
    """Return True when ``span`` overlaps any span in ``taken``."""
    return any(span[0] < other[1] and other[0] < span[1] for other in taken)


def detect_secrets(text, patterns):
    """Find likely secrets in ``text``; return ``[{"value", "service", "start", "end"}]`` by position.

    ``patterns`` is a list of ``{"service", "name", "pattern"}`` dicts. A service match
    with a literal prefix counts on its own. A match shaped like a bare hex or random
    string needs "key", "token", "secret", or the service name just before it. A UUID or
    a 40 or 64 character hex hash never counts without that hint. A general rule then
    catches long random strings that sit near those words.
    """
    if not isinstance(text, str) or not text:
        return []
    found = []
    taken = []
    for match in _HOTFIX_KEY_RE.finditer(text):
        value = match.group(0)
        span = match.span()
        found.append({"value": value, "service": "hotfix-server", "start": span[0], "end": span[1]})
        taken.append(span)
    # Prefixed shapes go first so a bare hex or random pattern cannot claim part of them.
    for row in sorted(patterns or [], key=lambda r: str(r.get("pattern", "")).startswith("\\b[")):
        try:
            rx = re.compile(row["pattern"])
        except (re.error, KeyError):
            continue
        words = (str(row.get("service") or "").lower(), str(row.get("name") or "").lower())
        bare = rx.pattern.startswith("\\b[")
        for match in rx.finditer(text):
            value = match.group(0)
            span = match.span()
            if _overlaps(span, taken):
                continue
            if (bare or _excluded(value)) and not _near_keyword(text, span[0], words):
                continue
            found.append({"value": value, "service": row["service"], "start": span[0], "end": span[1]})
            taken.append(span)
    for match in _GENERAL_RE.finditer(text):
        value = match.group(0)
        span = match.span()
        if _overlaps(span, taken) or _excluded(value) or _HEX_RE.fullmatch(value):
            continue
        if not (any(c.isdigit() for c in value) and any(c.isalpha() for c in value)):
            continue
        if _near_keyword(text, span[0]):
            found.append({"value": value, "service": "", "start": span[0], "end": span[1]})
            taken.append(span)
    return sorted(found, key=lambda item: item["start"])


def mask_text(text, patterns=None):
    """Replace each detected secret in ``text`` with a vault reference.

    Returns ``(masked_text, items)`` where each item is ``{"ref", "service"}``. Values
    already held are masked too, so a pasted key never comes back in the clear.
    """
    if not isinstance(text, str) or not text:
        return text, []
    out = []
    items = []
    seen = set()
    cursor = 0
    for hit in detect_secrets(text, patterns):
        ref = vault_put(hit["value"], hit["service"])
        out.append(text[cursor:hit["start"]])
        out.append(ref)
        cursor = hit["end"]
        if ref not in seen:
            seen.add(ref)
            items.append({"ref": ref, "service": hit["service"]})
    out.append(text[cursor:])
    return replace_values("".join(out)), items


def control_line(items):
    """Return one line naming each reference and its likely service (no values)."""
    parts = ["%s (%s)" % (item["ref"], item["service"] or "unknown service") for item in items]
    return "[Secret masked: %s. Use the reference, never the value.]" % ", ".join(parts)
