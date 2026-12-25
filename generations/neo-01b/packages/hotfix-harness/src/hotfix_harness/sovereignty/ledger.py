"""Append-only SHA-256 hash-chained JSONL audit ledger for sovereignty events."""

import hashlib
import json
import os
import threading
import time

from hotfix_harness.config import hotfix_home
from hotfix_harness.sovereignty.redact import redact_object


GENESIS_HASH = "0" * 64


def _compute_entry_hash(prev_hash, record_without_hash):
    """Compute ``sha256(prev_hash + '|' + canonical_json)`` for tamper-evident chaining."""
    canonical = json.dumps(record_without_hash, sort_keys=True, separators=(",", ":"))
    material = "%s|%s" % (prev_hash, canonical)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class AuditLedger:
    """Append-only tamper-evident SHA-256 chained audit log stored as JSONL."""

    def __init__(self, path=None, home_dir=None):
        self.path = path or os.path.join(home_dir or hotfix_home(), "audit_ledger.jsonl")
        self._lock = threading.Lock()

    def _last_hash_and_seq(self):
        if not os.path.isfile(self.path):
            return GENESIS_HASH, 0
        last_line = ""
        count = 0
        with open(self.path, "r", encoding="utf-8") as handle:
            for raw in handle:
                stripped = raw.strip()
                if stripped:
                    last_line = stripped
                    count += 1
        if not last_line:
            return GENESIS_HASH, 0
        parsed = json.loads(last_line)
        return str(parsed.get("entry_hash") or GENESIS_HASH), count

    def append(self, event_type, payload=None, actor="strategist"):
        """Append a redacted, hash-chained audit record and return the persisted dict."""
        with self._lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            prev_hash, seq = self._last_hash_and_seq()
            body = {
                "seq": seq + 1,
                "ts": round(time.time(), 6),
                "event_type": str(event_type),
                "actor": str(actor),
                "payload": redact_object(payload or {}),
                "prev_hash": prev_hash,
            }
            entry_hash = _compute_entry_hash(prev_hash, body)
            full_entry = dict(body, entry_hash=entry_hash)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(full_entry, sort_keys=True) + "\n")
                handle.flush()
            return full_entry

    def verify_chain(self):
        """Verify every ``prev_hash`` and ``entry_hash`` across the entire JSONL ledger."""
        if not os.path.isfile(self.path):
            return {"valid": True, "entries": 0, "broken_at": None}

        expected_prev = GENESIS_HASH
        count = 0
        with open(self.path, "r", encoding="utf-8") as handle:
            for idx, raw in enumerate(handle, start=1):
                stripped = raw.strip()
                if not stripped:
                    continue
                try:
                    entry = json.loads(stripped)
                except ValueError:
                    return {"valid": False, "entries": count, "broken_at": idx, "reason": "invalid_json"}

                if entry.get("prev_hash") != expected_prev:
                    return {"valid": False, "entries": count, "broken_at": idx, "reason": "prev_hash_mismatch"}

                without_hash = {k: v for k, v in entry.items() if k != "entry_hash"}
                recomputed = _compute_entry_hash(expected_prev, without_hash)
                if entry.get("entry_hash") != recomputed:
                    return {"valid": False, "entries": count, "broken_at": idx, "reason": "entry_hash_mismatch"}

                expected_prev = recomputed
                count += 1

        return {"valid": True, "entries": count, "broken_at": None}
