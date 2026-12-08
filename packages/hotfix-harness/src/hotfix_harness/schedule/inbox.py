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
    the resumed ``MEMORY`` completes its post-resume step AND writes its updated session snapshot
    durably to disk. If the resume callback raises or crashes mid-flight, the inbox item remains
    ``status = 'open'`` pointing at the intact pre-resume snapshot so it can be retried cleanly.
    """

    def __init__(self, root_dir=None):
        self.root_dir = root_dir or os.path.join(hotfix_home(), "inbox")
        self.index_path = os.path.join(self.root_dir, "inbox_index.json")
        self.snapshots_dir = os.path.join(self.root_dir, "snapshots")
        self._lock = threading.RLock()
        os.makedirs(self.snapshots_dir, exist_ok=True)

    def _load_items(self):
        if not os.path.isfile(self.index_path):
            return {}
        try:
            with open(self.index_path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_items(self, items):
        _atomic_write_json(self.index_path, redact_object(items))

    def enqueue_suspended(self, memory, cwd, session_id="default", source="interactive"):
        """Persist ``memory`` snapshot and create an ``open`` inbox item for its suspension."""
        susp = memory.get_suspension() or {"reason": "Clarification needed", "pending": {}}
        item_id = "inb_" + uuid.uuid4().hex[:10]
        snap_path = os.path.join(self.snapshots_dir, "%s_pre.json" % item_id)
        memory.to_json(snap_path, slim=False)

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
            "pre_snapshot_path": snap_path,
            "post_snapshot_path": None,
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
        item stays ``status == 'open'`` and its ``pre_snapshot_path`` remains untouched!
        """
        with self._lock:
            items = self._load_items()
            item = items.get(str(item_id))
            if not item:
                raise KeyError("Unknown inbox item %r." % item_id)
            if item.get("status") == "resolved":
                return {"already_resolved": True, "item": item}

        pre_mem = MEMORY.from_json(item["pre_snapshot_path"])
        pre_mem.resolve_suspension(decision=decision)

        # Execute post-resume work BEFORE mutating inbox status.
        callback_out = resume_callback(pre_mem, decision)
        if isinstance(callback_out, dict) and isinstance(callback_out.get("memory"), MEMORY):
            post_mem = callback_out["memory"]
        elif isinstance(callback_out, MEMORY):
            post_mem = callback_out
        else:
            post_mem = pre_mem

        # Step 1: Durably write the post-resume session snapshot FIRST.
        post_snap_path = os.path.join(self.snapshots_dir, "%s_post.json" % item_id)
        fd, tmp_snap = tempfile.mkstemp(prefix=".tmp_post_", dir=self.snapshots_dir)
        os.close(fd)
        try:
            post_mem.to_json(tmp_snap, slim=False)
            os.replace(tmp_snap, post_snap_path)
        except Exception:
            if os.path.exists(tmp_snap):
                os.remove(tmp_snap)
            raise

        # Step 2: Only after post_snap_path is safely on disk, close the inbox item!
        with self._lock:
            items = self._load_items()
            updated = dict(items[item_id])
            updated["status"] = "resolved"
            updated["resolved_at"] = round(time.time(), 3)
            updated["decision"] = decision
            updated["post_snapshot_path"] = post_snap_path
            items[item_id] = updated
            self._save_items(items)

        return {"already_resolved": False, "item": updated, "result": callback_out}
