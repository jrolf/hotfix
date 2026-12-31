"""Async breadth-first cache of the working folder.

The cache is an augmentation. A turn, a tool, and a reply never wait for it.
A miss means the caller reads the live filesystem, which is always correct.

The walker records the top of the tree before anything buried deeper. A file
of ``CACHE_FILE_BYTES`` or more is mapped with its size and is not read.
Smaller files are read into memory until ``CACHE_FILE_COUNT`` bodies or
``CACHE_TOTAL_BYTES`` of bodies, then the walk stops.

Example::

    cache = WorkspaceCache()
    cache.start("/tmp/project")
    entry = cache.peek("app.py")  # None while the walk is still running
"""

from collections import deque
import hashlib
import os
import threading


CACHE_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".hotfix",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    ".venv",
    "venv",
}
# Files this large stay on disk. The map still records the path and size.
CACHE_FILE_BYTES = 10 * 1024 * 1024
CACHE_TOTAL_BYTES = 240 * 1024 * 1024
CACHE_FILE_COUNT = 10000
HASH_CHUNK = 1024 * 1024


def streamed_digest(path):
    """Return the SHA-1 of ``path``, reading in chunks so a large file never lands in one bytes object."""
    digest = hashlib.sha1()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(HASH_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def oversized_record(path, size):
    """Return the cache record for a file that is too large to hold in memory."""
    record = {
        "size": int(size),
        "oversized": True,
        "body": None,
        "sha": "",
    }
    try:
        record["sha"] = streamed_digest(path)
    except OSError:
        record["sha"] = ""
    return record


def walk_workspace(root, cancel_event=None, on_file=None, status=None):
    """Walk ``root`` breadth-first and return the cache map.

    ``on_file(rel, record)`` is called as each file is recorded, so a live
    cache can publish entries before the walk finishes. ``cancel_event``
    stops the walk when a workspace switch or session close asks it to.
    ``status``, when given, is filled with ``complete`` (True only when the
    walk saw the whole tree) and ``stopped`` (the reason it stopped early).
    The returned dict is ``{relative path: record}``. ``record`` always has
    ``size``, ``oversized``, and ``body``. Oversized files have ``body`` of
    ``None``.
    """
    root = os.path.realpath(root)
    found = {}
    cached_count = 0
    cached_bytes = 0
    queue = deque([(root, 0)])
    seen_dirs = set()

    def _stop(reason):
        if status is not None:
            status["complete"] = False
            status["stopped"] = reason
        return found

    while queue:
        if cancel_event is not None and cancel_event.is_set():
            return _stop("cancelled")
        dirpath, depth = queue.popleft()
        real_dir = os.path.realpath(dirpath)
        if real_dir in seen_dirs:
            continue
        seen_dirs.add(real_dir)
        try:
            names = sorted(os.listdir(dirpath))
        except OSError:
            continue
        child_dirs = []
        for name in names:
            if cancel_event is not None and cancel_event.is_set():
                return _stop("cancelled")
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                continue
            if os.path.isdir(full):
                if name not in CACHE_SKIP_DIRS:
                    child_dirs.append(full)
                continue
            if not os.path.isfile(full):
                continue
            rel = os.path.relpath(full, root).replace("\\", "/")
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            if size >= CACHE_FILE_BYTES:
                record = oversized_record(full, size)
                record["depth"] = depth
                found[rel] = record
                if on_file is not None:
                    on_file(rel, record)
                continue
            # Adding this body would pass a cap, so stop. The top of the
            # tree is already mapped because the walk is breadth-first.
            if cached_count >= CACHE_FILE_COUNT:
                return _stop("file count")
            if cached_bytes + size > CACHE_TOTAL_BYTES:
                return _stop("byte cap")
            try:
                with open(full, "rb") as handle:
                    body = handle.read()
            except OSError:
                continue
            cached_count += 1
            cached_bytes += len(body)
            record = {
                "size": len(body),
                "oversized": False,
                "body": body,
                "sha": "",
                "depth": depth,
            }
            found[rel] = record
            if on_file is not None:
                on_file(rel, record)
            if cached_count >= CACHE_FILE_COUNT:
                return _stop("file count")
            if cached_bytes >= CACHE_TOTAL_BYTES:
                return _stop("byte cap")
        for child in child_dirs:
            queue.append((child, depth + 1))
    if status is not None:
        status["complete"] = True
        status["stopped"] = ""
    return found


class WorkspaceCache:
    """One session's live map of the working folder.

    ``start(cwd)`` cancels any walk already running and begins a new one on
    a daemon thread. Readers use ``peek`` and ``paths`` and never join the
    thread.
    """

    def __init__(self):
        """Create an empty cache. Call ``start`` to walk a folder."""
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread = None
        self.cwd = ""
        self.files = {}
        self.order = []
        self.done = False
        self.complete = False
        self.cached_count = 0
        self.cached_bytes = 0

    def start(self, cwd):
        """Cancel the current walk, clear the map, and walk ``cwd`` in the background."""
        self.stop()
        self._cancel = threading.Event()
        target = os.path.realpath(cwd)
        with self._lock:
            self.cwd = target
            self.files = {}
            self.order = []
            self.done = False
            self.complete = False
            self.cached_count = 0
            self.cached_bytes = 0
        cancel = self._cancel

        def _run():
            def _publish(rel, record):
                with self._lock:
                    if cancel.is_set():
                        return
                    self.files[rel] = record
                    self.order.append(rel)
                    if not record.get("oversized"):
                        self.cached_count += 1
                        self.cached_bytes += int(record.get("size") or 0)

            status = {"complete": False, "stopped": ""}
            walk_workspace(target, cancel_event=cancel, on_file=_publish, status=status)
            with self._lock:
                if not cancel.is_set():
                    self.done = True
                    self.complete = bool(status.get("complete"))

        thread = threading.Thread(target=_run, name="hotfix-workspace-cache", daemon=True)
        self._thread = thread
        thread.start()
        return thread

    def stop(self):
        """Ask the current walk to stop. Does not wait for the thread."""
        self._cancel.set()
        self._thread = None

    def peek(self, rel):
        """Return the cache record for ``rel``, or ``None`` when it is not mapped yet."""
        label = str(rel or "").replace("\\", "/").lstrip("./")
        with self._lock:
            record = self.files.get(label)
            if record is None:
                return None
            return dict(record)

    def paths(self):
        """Return the relative paths mapped so far, in breadth-first order."""
        with self._lock:
            return list(self.order)

    def bodies(self):
        """Return ``{path: bytes}`` for cached bodies mapped so far.

        Oversized files are omitted. Callers that need those files read the
        live filesystem.
        """
        with self._lock:
            found = {}
            for rel, record in self.files.items():
                if record.get("oversized"):
                    continue
                body = record.get("body")
                if body is not None:
                    found[rel] = body
            return found

    def has_map(self):
        """Return True when at least one path has been recorded."""
        with self._lock:
            return bool(self.files)

    def wait(self, timeout=1.0):
        """Wait up to ``timeout`` seconds for the walk to finish. For tests and branch start."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        with self._lock:
            return bool(self.done)
