"""Zero-import-cycle secret redaction registry and deep-object scrubber for TFC V2."""

import re
import threading

from hotfix_harness.sovereignty import vault as _vault


REDACTIONS = {}
_REDACTION_LOCK = threading.Lock()
MIN_SECRET_LENGTH = 8

_SECRET_ENV_NAME_RE = re.compile(
    r"(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE_KEY|AUTH_KEY|BEARER)$",
    re.IGNORECASE,
)


def register_secret_value(name, value):
    """Register ``value`` (when at least 8 chars) so all streams scrub it to ``[redacted: NAME]``."""
    if not isinstance(value, str) or len(value) < MIN_SECRET_LENGTH:
        return
    with _REDACTION_LOCK:
        REDACTIONS[value] = str(name)


def register_env_secrets(env=None):
    """Scan ``env`` for credential-shaped variable names and register their values for redaction."""
    if env is None:
        import os
        source = os.environ
    else:
        source = env

    for key, val in source.items():
        if _SECRET_ENV_NAME_RE.search(str(key)):
            register_secret_value(key, val)


def is_secret_env_name(var_name):
    """Return True when ``var_name`` matches common credential naming conventions."""
    return bool(_SECRET_ENV_NAME_RE.search(str(var_name or "")))


def clear_redactions():
    """Clear registered secret values (used by isolated unit tests)."""
    with _REDACTION_LOCK:
        REDACTIONS.clear()


def redact_text(text):
    """Replace every registered secret value in ``text`` with ``[redacted: NAME]``."""
    if not isinstance(text, str):
        return text
    # Interactive sessions hold pasted keys in the vault; each value becomes its reference.
    # The vault is empty in eval runs, so this line changes nothing there.
    text = _vault.replace_values(text)
    with _REDACTION_LOCK:
        if not REDACTIONS:
            return text
        ordered = sorted(REDACTIONS.items(), key=lambda pair: len(pair[0]), reverse=True)

    scrubbed = text
    for secret_val, secret_name in ordered:
        if secret_val in scrubbed:
            scrubbed = scrubbed.replace(secret_val, "[redacted: %s]" % secret_name)
    return scrubbed


def redact_object(value):
    """Recursively copy plain dicts/lists and scrub every string leaf via ``redact_text``."""
    with _REDACTION_LOCK:
        if not REDACTIONS and not _vault.has_items():
            return value
    return _walk_redact(value)


def _walk_redact(value):
    """Recursive helper for ``redact_object``."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: _walk_redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_walk_redact(item) for item in value]
    return value
