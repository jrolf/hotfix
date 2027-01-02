"""Ingress API keys: mint, shape check, digest, and the on-disk registry.

A key is 41 characters: the prefix ``hfx_key_`` and 33 ASCII letters or digits.
The registry stores only the SHA-256 hash. Every failed check is the same
refusal, so a caller learns nothing about why.
"""

import hashlib
import os
import secrets
import string
import time

from hotfix_server import store


PREFIX = "hfx_key_"
BODY_LENGTH = 33
ALPHABET = string.ascii_letters + string.digits


def mint():
    """Return a new key of the exact required shape."""
    body = []
    index = 0
    while index < BODY_LENGTH:
        body.append(secrets.choice(ALPHABET))
        index += 1
    return PREFIX + "".join(body)


def shape_problem(key):
    """Return the first shape failure, or ``""`` when the key has the right shape.

    Checks run in this order: length (must be 41), prefix, then characters.
    """
    text = "" if key is None else str(key)
    if len(text) != len(PREFIX) + BODY_LENGTH:
        return "length"
    if not text.startswith(PREFIX):
        return "prefix"
    body = text[len(PREFIX):]
    for char in body:
        if char not in ALPHABET:
            return "characters"
    return ""


def digest(key):
    """Return the SHA-256 hex digest of ``key``. The raw key is never stored."""
    text = "" if key is None else str(key)
    hashed = hashlib.sha256(text.encode("utf-8"))
    return hashed.hexdigest()


UNAUTHORIZED = {"error": "unauthorized"}


def _path(home_dir=None):
    """Return the path of ``keys.json``."""
    return os.path.join(store.server_home(home_dir), "keys.json")


def load_keys(home_dir=None):
    """Return the list of key records."""
    data = store.read_json(_path(home_dir), default=[])
    if not isinstance(data, list):
        return []
    return data


def save_keys(rows, home_dir=None):
    """Write the key registry."""
    store.write_json(_path(home_dir), rows)


def public_row(row):
    """Return a key record without the hash."""
    return {
        "id": row.get("id") or "",
        "label": row.get("label") or "",
        "created": row.get("created") or 0,
        "last_used": row.get("last_used") or 0,
        "status": row.get("status") or "active",
        "routes": list(row.get("routes") or []),
    }


def mint_record(label="", routes=None, home_dir=None):
    """Mint a key, store its hash, and return ``{"key", "record"}``.

    The raw key is shown once. It is never written to disk.
    """
    raw = mint()
    rows = load_keys(home_dir)
    record = {
        "id": "k%d" % (time.time_ns() // 1000000),
        "label": label or "",
        "hash": digest(raw),
        "created": time.time(),
        "last_used": 0,
        "status": "active",
        "routes": list(routes or ["hooks"]),
    }
    rows.append(record)
    save_keys(rows, home_dir)
    return {"key": raw, "record": public_row(record)}


def revoke(key_id, home_dir=None):
    """Mark a key revoked. Return the public row, or None."""
    rows = load_keys(home_dir)
    found = None
    for row in rows:
        if row.get("id") == key_id:
            row["status"] = "revoked"
            found = row
            break
    if found is None:
        return None
    save_keys(rows, home_dir)
    return public_row(found)


def extract_key(headers, query=None):
    """Return the key from Authorization, X-Hotfix-Key, or the query."""
    headers = headers or {}
    header = headers.get("Authorization") or headers.get("authorization") or ""
    if header.startswith("Bearer "):
        return header[len("Bearer "):].strip()
    given = headers.get("X-Hotfix-Key") or headers.get("x-hotfix-key") or ""
    if given:
        return str(given).strip()
    query = query or {}
    values = query.get("key") or query.get("hotfix_key") or []
    if isinstance(values, list) and values:
        return str(values[0])
    if isinstance(values, str):
        return values
    return ""


def check_key(raw, route, home_dir=None):
    """Return the matching active record, or None.

    Shape failures and unknown keys both return None. The caller always
    answers with the same 401.
    """
    if shape_problem(raw):
        return None
    wanted = digest(raw)
    rows = load_keys(home_dir)
    found = None
    for row in rows:
        stored = row.get("hash") or ""
        if stored and secrets.compare_digest(stored, wanted):
            found = row
            break
    if found is None:
        return None
    if found.get("status") != "active":
        return None
    allowed = found.get("routes") or []
    if allowed and route not in allowed and "*" not in allowed:
        return None
    found["last_used"] = time.time()
    save_keys(rows, home_dir)
    return found
