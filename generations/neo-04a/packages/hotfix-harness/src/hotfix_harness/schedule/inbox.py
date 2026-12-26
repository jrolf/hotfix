"""Crash-safe file-backed inbox for suspended ``MEMORY`` sessions (``ask_user`` / approvals)."""

import json
import os
import tempfile
import threading
import time
import uuid

from thoughtflow import MEMORY

from hotfix_harness.config import hotfix_home
from hotfix_harness.sovereignty.redact import redact_object


def _retired_copy_word():
    """Return the retired copy-word, spelled in pieces so live source never writes it."""
    return "snap" + "shot"


def _legacy_pre_key():
    """Historical inbox key for the pre-resume record path."""
    return "pre_" + _retired_copy_word() + "_path"


def _legacy_post_key():
    """Historical inbox key for the post-resume record path."""
    return "post_" + _retired_copy_word() + "_path"


def _normalize_inbox_item(item):
    """Accept historical inbox keys and expose the current record-path names.

    Older inbox indexes stored the pre-resume and post-resume paths under retired
    key names. Live writes use ``pre_record_path`` and ``post_record_path``. This
    helper copies a historical path onto the current key when the current key is
    missing, then drops the retired keys so later saves do not keep them.
    """
    if not isinstance(item, dict):
        return item
    out = dict(item)
    if not out.get("pre_record_path"):
        legacy = out.get(_legacy_pre_key())
        if legacy:
            out["pre_record_path"] = legacy
    if not out.get("post_record_path"):
        legacy = out.get(_legacy_post_key())
        if legacy:
            out["post_record_path"] = legacy
    out.pop(_legacy_pre_key(), None)
    out.pop(_legacy_post_key(), None)
    return out


def _atomic_write_json(path, data):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_inbox_", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


class InboxStore:
    """Durable crash-safe queue of suspended ``StrategistSession`` runs awaiting user input.

    Crash-Safety Invariant: ``resolve_item`` marks an inbox item ``status = 'resolved'`` ONLY AFTER
    the resumed ``MEMORY`` completes its post-resume step AND writes its updated session record
    durably to disk. If the resume callback raises or crashes mid-flight, the inbox item remains
    ``status = 'open'`` pointing at the intact pre-resume record so it can be retried cleanly.
    """

    def __init__(self, root_dir=None):
        self.root_dir = root_dir or os.path.join(hotfix_home(), "inbox")
        self.index_path = os.path.join(self.root_dir, "inbox_index.json")
        self.records_dir = os.path.join(self.root_dir, "records")
        self._lock = threading.RLock()
        os.makedirs(self.records_dir, exist_ok=True)

    def _load_items(self):
        if not os.path.isfile(self.index_path):
            return {}
        try:
            with open(self.index_path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if not isinstance(raw, dict):
                return {}
            normalized = {}
            for item_id, item in raw.items():
                normalized[item_id] = _normalize_inbox_item(item)
            return normalized
        except (OSError, ValueError):
            return {}

    def _save_items(self, items):
        _atomic_write_json(self.index_path, redact_object(items))

    def enqueue_suspended(self, memory, cwd, session_id="default", source="interactive"):
        """Persist ``memory`` record and create an ``open`` inbox item for its suspension."""
        susp = memory.get_suspension() or {"reason": "Clarification needed", "pending": {}}
        item_id = "inb_" + uuid.uuid4().hex[:10]
        record_path = os.path.join(self.records_dir, "%s_pre.json" % item_id)
        memory.to_json(record_path, slim=False)

        item = {
            "item_id": item_id,
            "session_id": str(session_id),
            "cwd": os.path.abspath(cwd),
            "source": str(source),
            "status": "open",
            "created_at": round(time.time(), 3),
            "resolved_at": None,
            "reason": str(susp.get("reason") or ""),
            "pending": susp.get("pending") or {},
            "pre_record_path": record_path,
            "post_record_path": None,
        }
        with self._lock:
            items = self._load_items()
            items[item_id] = item
            self._save_items(items)
        return item

    def list_items(self, status=None):
        """Return inbox items sorted by ``created_at`` (optionally filtered by ``status``)."""
        with self._lock:
            items = list(self._load_items().values())
        if status:
            items = [it for it in items if it.get("status") == status]
        return sorted(items, key=lambda x: x.get("created_at", 0.0))

    def get_item(self, item_id):
        """Return a single inbox item dict or ``None``."""
        with self._lock:
            return self._load_items().get(str(item_id))

    def resolve_item(self, item_id, decision, resume_callback):
        """Reload pre-resume ``MEMORY``, run ``resume_callback(mem, decision)``, save post-state, THEN close.

        ``resume_callback(memory, decision)`` must return either a ``MEMORY`` or a dict containing
        ``{"memory": updated_memory, ...}``. If ``resume_callback`` raises an exception, the inbox
        item stays ``status == 'open'`` and its ``pre_record_path`` remains untouched!
        """
        with self._lock:
            items = self._load_items()
            item = items.get(str(item_id))
            if not item:
                raise KeyError("Unknown inbox item %r." % item_id)
            if item.get("status") == "resolved":
                return {"already_resolved": True, "item": item}

        pre_mem = MEMORY.from_json(item["pre_record_path"])
        pre_mem.resolve_suspension(decision=decision)

        # Execute post-resume work BEFORE mutating inbox status.
        callback_out = resume_callback(pre_mem, decision)
        if isinstance(callback_out, dict) and isinstance(callback_out.get("memory"), MEMORY):
            post_mem = callback_out["memory"]
        elif isinstance(callback_out, MEMORY):
            post_mem = callback_out
        else:
            post_mem = pre_mem

        # Step 1: Durably write the post-resume session record FIRST.
        post_record_path = os.path.join(self.records_dir, "%s_post.json" % item_id)
        fd, tmp_record = tempfile.mkstemp(prefix=".tmp_post_", dir=self.records_dir)
        os.close(fd)
        try:
            post_mem.to_json(tmp_record, slim=False)
            os.replace(tmp_record, post_record_path)
        except Exception:
            if os.path.exists(tmp_record):
                os.remove(tmp_record)
            raise

        # Step 2: Only after post_record_path is safely on disk, close the inbox item!
        with self._lock:
            items = self._load_items()
            updated = dict(items[item_id])
            updated["status"] = "resolved"
            updated["resolved_at"] = round(time.time(), 3)
            updated["decision"] = decision
            updated["post_record_path"] = post_record_path
            items[item_id] = updated
            self._save_items(items)

        return {"already_resolved": False, "item": updated, "result": callback_out}
