"""Ingress API keys: mint, shape check, and digest.

The registry itself is a later slice. These functions are pure so a key can be
checked before any file is read. A key is 41 characters: the prefix ``hfx_key_``
and 33 ASCII letters or digits.
"""

import hashlib
import secrets
import string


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
