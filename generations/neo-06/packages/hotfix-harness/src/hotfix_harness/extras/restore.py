"""File checkpoints: record the workspace before the agent changes it, and put it back.

A checkpoint is taken before the first change of a turn (by any agent) and its
end state is recorded when the turn finishes, so a restore can warn about files
the person edited afterwards. Git folders use tree objects (see ``gitrees``).
Plain folders under ``FILE_LIMIT`` files are copied into a content store; larger
or general folders record each file just before ``file_edit`` or ``file_write``
touches it.

Records live in ``<home>/checkpoints/<session id>.json``, outside the workspace.
The copies are byte for byte, so a restore is exact, and they are not a chat,
log, or export: a key in the person's file is in its backup too. The store is
therefore readable by the person's account only.
"""

import hashlib
import json
import os
import threading
import time

from hotfix_harness.config import hotfix_home, is_unscoped_workspace
from hotfix_harness.extras import gitrees
from hotfix_harness.extras.toolkit import entry, outcome


FILE_LIMIT = 2000
BYTE_LIMIT = 5 * 1024 * 1024
KEEP = 50
SKIP_DIRS = {".git", ".hotfix", "node_modules", "__pycache__", ".venv", "venv"}


def _walk(cwd):
    """Return the relative paths of the workspace files, or ``None`` past ``FILE_LIMIT``."""
    found = []
    for folder, dirs, names in os.walk(cwd):
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
        for name in names:
            full = os.path.join(folder, name)
            if os.path.islink(full) or not os.path.isfile(full) or os.path.getsize(full) > BYTE_LIMIT:
                continue
            found.append(os.path.relpath(full, cwd))
            if len(found) > FILE_LIMIT:
                return None
    return found


def _digest(path):
    """Return the SHA-1 of the file at ``path``, or ``None`` when it does not exist."""
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as handle:
        return hashlib.sha1(handle.read()).hexdigest()


class Checkpoints:
    """The checkpoints of one session; all methods are safe to call from clone threads."""

    def __init__(self, session, home_dir):
        """Keep the session (for its id, folder, and messages) and the store folder."""
        self.session = session
        self.folder = os.path.join(home_dir or hotfix_home(), "checkpoints")
        self.open_id = None
        self.moved_to = ""
        self.lock = threading.RLock()

    # ------------------------------------------------------------------ storage

    def _path(self):
        """Return this conversation's record file."""
        return os.path.join(self.folder, "%s.json" % self.session.session_id)

    def records(self):
        """Return every checkpoint of this conversation, oldest first."""
        try:
            with open(self._path(), "r", encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return []

    def _private(self, path):
        """Create ``path``'s folders for the owner only and return an owner-only file opener."""
        os.makedirs(self.folder, exist_ok=True)
        os.chmod(self.folder, 0o700)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        return lambda name, flags: os.open(name, flags, 0o600)

    def _save(self, records):
        """Write the newest ``KEEP`` records."""
        opener = self._private(self._path())
        with open(self._path(), "w", encoding="utf-8", opener=opener) as handle:
            json.dump(records[-KEEP:], handle)

    def _keep(self, full):
        """Copy the file at ``full`` into the content store and return its SHA (``None`` if absent)."""
        sha = _digest(full)
        if sha is None:
            return None
        target = os.path.join(self.folder, "blobs", sha)
        opener = self._private(target)
        if not os.path.exists(target):
            with open(full, "rb") as src, open(target, "wb", opener=opener) as dst:
                dst.write(src.read())
        return sha

    def _snapshot(self, cwd):
        """Return the current state of ``cwd`` as a git tree or a file manifest."""
        tree = gitrees.capture_tree(cwd)
        if tree:
            return {"tree": tree}
        paths = None if is_unscoped_workspace(cwd) else _walk(cwd)
        if paths is None:
            return {"files": {}, "partial": True}
        return {"files": {path: self._keep(os.path.join(cwd, path)) for path in paths}, "partial": False}

    # ------------------------------------------------------------------ capture

    def _label(self):
        """Return the person's latest message, shortened, to name a checkpoint."""
        for item in reversed(self.session.memory.get_msgs()):
            if item.get("role") == "user":
                return " ".join(str(item.get("content") or "").split())[:80]
        return ""

    def take(self, label=""):
        """Record the workspace now and return the new checkpoint id."""
        with self.lock:
            records = self.records()
            cwd = self.moved_to or self.session.cwd
            number = 1 + max([int(row["id"].rsplit("-", 1)[-1]) for row in records] or [0])
            record = {
                "id": "ck-%d" % number,
                "created": time.time(),
                "label": label or self._label(),
                "cwd": cwd,
                "start": self._snapshot(cwd),
                "end": None,
            }
            records.append(record)
            self._save(records)
            return record["id"]

    def before_change(self, _reason=""):
        """Take this turn's checkpoint if it has none yet."""
        with self.lock:
            if self.open_id is None:
                self.open_id = self.take()

    def remember(self, name, args):
        """In a partial checkpoint, keep a file's original before an edit tool touches it."""
        if name not in ("file_edit", "file_write"):
            return
        with self.lock:
            records = self.records()
            for record in records:
                start = record["start"]
                if record["id"] != self.open_id or not start.get("partial"):
                    continue
                full = os.path.realpath(os.path.join(record["cwd"], os.path.expanduser(str(args.get("path") or ""))))
                path = os.path.relpath(full, os.path.realpath(record["cwd"]))
                if path not in start["files"]:
                    start["files"][path] = self._keep(full)
                    self._save(records)

    def close_turn(self):
        """Record how the workspace looked when the agent stopped changing it."""
        with self.lock:
            records = self.records()
            for record in records:
                if record["id"] == self.open_id:
                    if record["start"].get("partial"):
                        files = record["start"]["files"]
                        end = {"files": {p: _digest(os.path.join(record["cwd"], p)) for p in files}, "partial": True}
                    else:
                        end = self._snapshot(record["cwd"])
                    record["end"] = end
                    self._save(records)

    def next_turn(self):
        """Forget the open checkpoint so the next change takes a new one."""
        self.open_id = None
        self.moved_to = ""

    def move(self, folder):
        """Follow a workspace switch made mid-turn: close this checkpoint and open one in ``folder``.

        The session itself moves only when the turn ends, so without this the
        files changed in the new folder would have no restore point.
        """
        with self.lock:
            self.close_turn()
            self.moved_to = folder
            self.open_id = self.take()

    # ------------------------------------------------------------------ compare and restore

    def _find(self, checkpoint_id):
        """Return the record for ``checkpoint_id`` or raise ``ValueError``."""
        for record in self.records():
            if record["id"] == checkpoint_id and record["cwd"] == self.session.cwd:
                return record
        raise ValueError("No checkpoint %r in this folder." % checkpoint_id)

    def _changes(self, record, state):
        """Return ``[{path, action}]`` that would bring the folder back to ``state``."""
        if state.get("tree"):
            return gitrees.tree_changes(record["cwd"], state["tree"])
        wanted = state["files"]
        paths = set(wanted)
        if not state.get("partial"):
            paths.update(_walk(record["cwd"]) or [])
        changes = []
        for path in sorted(paths):
            now = _digest(os.path.join(record["cwd"], path))
            then = wanted.get(path)
            if now == then:
                continue
            action = "remove" if then is None else ("recreate" if now is None else "restore")
            changes.append({"path": path, "action": action})
        return changes

    def preview(self, checkpoint_id):
        """Return the files a restore would change, flagging edits made after the agent finished.

        Example::

            for row in checkpoints.preview("ck-1")["files"]:
                print(row["path"], row["action"], row["changed_after"])
        """
        with self.lock:
            record = self._find(checkpoint_id)
            rows = self._changes(record, record["start"])
            later = set()
            if record["end"] is not None:
                later = {row["path"] for row in self._changes(record, record["end"])}
            for row in rows:
                row["changed_after"] = row["path"] in later
            warning = ""
            if any(row["changed_after"] for row in rows):
                warning = "Some of these files were edited after the agent finished. Restoring discards those edits."
            return {"checkpoint_id": checkpoint_id, "files": rows, "warning": warning}

    def restore(self, checkpoint_id):
        """Put the workspace back, after saving its current state so the restore can be undone."""
        with self.lock:
            record = self._find(checkpoint_id)
            saved = self.take("before restoring %s" % checkpoint_id)
            state = record["start"]
            if state.get("tree"):
                done = gitrees.restore_tree(record["cwd"], state["tree"])
            else:
                done = []
                for row in self._changes(record, state):
                    full = os.path.join(record["cwd"], row["path"])
                    if row["action"] == "remove":
                        os.remove(full)
                    else:
                        os.makedirs(os.path.dirname(full), exist_ok=True)
                        with open(os.path.join(self.folder, "blobs", state["files"][row["path"]]), "rb") as src:
                            data = src.read()
                        with open(full, "wb") as dst:
                            dst.write(data)
                    done.append(row)
            return {"checkpoint_id": checkpoint_id, "restored": done, "undo_with": saved}

    def listing(self):
        """Return ``[{id, created, label, files}]`` for this folder, newest first."""
        rows = []
        for record in reversed(self.records()):
            if record["cwd"] != self.session.cwd:
                continue
            rows.append({"id": record["id"], "created": record["created"], "label": record["label"]})
        return rows


def _restore_tool(checkpoints, args):
    """List checkpoints, or restore the named one."""
    wanted = str(args.get("id") or "").strip()
    if not wanted:
        lines = ["%s  %s" % (row["id"], row["label"]) for row in checkpoints.listing()]
        return "\n".join(lines) or "No checkpoints yet."
    try:
        done = checkpoints.restore(wanted)
    except (ValueError, OSError) as exc:
        return outcome(str(exc), True, "restore_failed")
    lines = ["%s %s" % (row["action"], row["path"]) for row in done["restored"]]
    return "Restored %s (undo with %s):\n%s" % (wanted, done["undo_with"], "\n".join(lines) or "nothing differed")


def register(session, home_dir):
    """Attach the checkpoint tools to ``session`` and return its :class:`Checkpoints`."""
    checkpoints = Checkpoints(session, home_dir)
    session.checkpoints = checkpoints
    session.turn_resets.append(checkpoints.next_turn)
    string = {"type": "string"}
    take = entry(
        "checkpoint",
        "Record every file now, so a risky change or a repair can be undone on its own.",
        {"type": "object", "properties": {"label": string}},
        lambda ctx, args: "Checkpoint %s recorded." % checkpoints.take(str(args.get("label") or "")),
    )
    restore = entry(
        "restore_checkpoint",
        "Put files back to a checkpoint. Without an id, lists the checkpoints.",
        {"type": "object", "properties": {"id": string}},
        lambda ctx, args: _restore_tool(checkpoints, args),
        mutating=True,
    )
    session.extra_providers.append(lambda agent, mode: [take, restore])
    return checkpoints
