"""Content-addressed Plane B artifact store under ``<cwd>/.tfc/artifacts/``.

Whenever a tool observation exceeds ``inline_observation_cap_tokens`` (default ``800`` tokens),
or when an ``architect`` locks an interface contract or a Specialist writes a detailed report,
the raw payload is persisted here once by SHA-256 content hash. Keeping bulky text on Plane B
lets Zone 3 stay lean and append-only while ``read_slice`` and ``search_artifact`` pull exact
line windows on demand.
"""

import hashlib
import json
import os
import tempfile
import threading


def push_tool_stamp(runtime_ctx, call_id, tool_name):
    """Record the tool call running on this thread so a spill can name it.

    Parallel read-only tools share one ``runtime_ctx``. The stamp is keyed by
    thread id so two ``bash_scoped`` calls in the same specialist cannot steal
    each other's artifact event.

    Example:
        push_tool_stamp(runtime_ctx, "call_12", "bash_scoped")
    """
    if not isinstance(runtime_ctx, dict):
        return
    stamps = runtime_ctx.get("_tool_stamp_by_thread")
    if not isinstance(stamps, dict):
        stamps = {}
        runtime_ctx["_tool_stamp_by_thread"] = stamps
    stamps[threading.get_ident()] = {
        "toolCallId": str(call_id or ""),
        "toolName": str(tool_name or ""),
    }


def pop_tool_stamp(runtime_ctx):
    """Drop this thread's tool-call stamp after the tool returns."""
    if not isinstance(runtime_ctx, dict):
        return
    stamps = runtime_ctx.get("_tool_stamp_by_thread")
    if isinstance(stamps, dict):
        stamps.pop(threading.get_ident(), None)


def current_tool_stamp(runtime_ctx):
    """Return ``{toolCallId, toolName}`` for the tool running on this thread.

    Missing stamps return empty strings so an artifact written outside a tool
    call still emits a readable record.
    """
    empty = {"toolCallId": "", "toolName": ""}
    if not isinstance(runtime_ctx, dict):
        return empty
    stamps = runtime_ctx.get("_tool_stamp_by_thread")
    if not isinstance(stamps, dict):
        return empty
    current = stamps.get(threading.get_ident())
    if not isinstance(current, dict):
        return empty
    return {
        "toolCallId": str(current.get("toolCallId") or ""),
        "toolName": str(current.get("toolName") or ""),
    }


def hotfix_artifact_event(record, runtime_ctx=None, agent_id=""):
    """Build a ``hotfix_artifact`` event that names the agent and tool call.

    Existing record fields stay in place so logs remain readable. ``agent_id``
    and ``toolCallId`` are added when known. Older traces without those fields
    still render; the chat falls back to the latest step whose text starts with
    the tool name.

    Example:
        emit_event(hotfix_artifact_event(record, runtime_ctx, agent_id=run_id))
    """
    event = {"type": "hotfix_artifact"}
    if isinstance(record, dict):
        event.update(record)
    if agent_id:
        event["agent_id"] = str(agent_id)
    stamp = current_tool_stamp(runtime_ctx)
    if stamp["toolCallId"]:
        event["toolCallId"] = stamp["toolCallId"]
    if stamp["toolName"]:
        event["toolName"] = stamp["toolName"]
    return event

from hotfix_harness.sovereignty.redact import redact_text


def _atomic_write_text(path, content):
    """Write ``content`` UTF-8 atomically to ``path`` via ``os.replace``."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_art_", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


class ArtifactStore:
    """Thread-safe content-addressed Plane B store for offloaded outputs, diffs, and contracts."""

    def __init__(self, root_dir, scrubber=None, auto_flush=True):
        """Initialize an artifact store rooted at ``root_dir`` (typically ``<cwd>/.tfc``).

        Args:
            root_dir: Base ``.tfc`` directory path.
            scrubber: Optional ``fn(text) -> text`` secret redactor applied before disk writes.
            auto_flush: When False, batch in-memory ``index.json`` updates until ``flush()`` is called.
        """
        self.root_dir = os.path.abspath(root_dir)
        self.artifacts_dir = os.path.join(self.root_dir, "artifacts")
        self.contracts_dir = os.path.join(self.artifacts_dir, "contracts")
        self.index_path = os.path.join(self.artifacts_dir, "index.json")
        self.scrubber = scrubber if scrubber is not None else redact_text
        self.auto_flush = bool(auto_flush)
        self._lock = threading.Lock()
        self._records = {}
        self._dirty = False
        os.makedirs(self.contracts_dir, exist_ok=True)
        self._load_index()

    def _load_index(self):
        """Hydrate existing artifact metadata from ``index.json`` when present."""
        if not os.path.exists(self.index_path):
            return
        try:
            with open(self.index_path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                self._records = loaded
        except (OSError, ValueError):
            self._records = {}

    def _save_index_locked(self):
        """Persist ``self._records`` atomically while holding ``self._lock``."""
        _atomic_write_text(self.index_path, json.dumps(self._records, indent=2, sort_keys=True))
        self._dirty = False

    def flush(self):
        """Flush pending metadata updates to ``index.json`` if any writes were buffered."""
        with self._lock:
            if self._dirty:
                self._save_index_locked()

    def put(self, content, kind="observation", prefix="obs", ext=".txt", summary="", source="", flush=None):
        """Store ``content`` on Plane B and return its plain-dict artifact metadata record."""
        clean_text = str(content or "")
        if callable(self.scrubber):
            clean_text = self.scrubber(clean_text)

        digest = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()
        short_hash = digest[:12]
        artifact_id = "%s_%s" % (prefix, short_hash)

        subdir = self.contracts_dir if kind == "contract" else self.artifacts_dir
        filename = "%s%s" % (artifact_id, ext)
        full_path = os.path.join(subdir, filename)

        if not os.path.exists(full_path):
            _atomic_write_text(full_path, clean_text)

        lines = clean_text.splitlines()
        record = {
            "artifact_id": artifact_id,
            "kind": kind,
            "sha256": digest,
            "path": full_path,
            "byte_size": len(clean_text.encode("utf-8")),
            "line_count": len(lines),
            "summary": summary or "",
            "source": source or "",
        }
        should_flush = self.auto_flush if flush is None else bool(flush)
        with self._lock:
            self._records[artifact_id] = record
            self._dirty = True
            if should_flush:
                self._save_index_locked()
        return dict(record)

    def put_contract(self, name, contract_data, summary=""):
        """Write an immutable ``architect`` contract under ``.tfc/artifacts/contracts/``."""
        safe_stem = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in str(name))
        if isinstance(contract_data, str):
            text = contract_data
            ext = ".md"
        else:
            text = json.dumps(contract_data, indent=2, sort_keys=True)
            ext = ".json"
        return self.put(
            text,
            kind="contract",
            prefix="contract_%s" % safe_stem[:24],
            ext=ext,
            summary=summary or ("Interface contract: %s" % name),
            source=name,
        )

    def get_meta(self, artifact_id_or_uri):
        """Return the plain-dict metadata record for ``artifact_id_or_uri``, or ``None``."""
        key = self._normalize_id(artifact_id_or_uri)
        with self._lock:
            rec = self._records.get(key)
            if rec:
                return dict(rec)
        # Allow lookup by direct path inside artifacts_dir if created in an earlier process.
        candidate = self._resolve_candidate_path(artifact_id_or_uri)
        if candidate and os.path.isfile(candidate):
            with open(candidate, "r", encoding="utf-8", errors="replace") as handle:
                body = handle.read()
            digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
            return {
                "artifact_id": key,
                "kind": "artifact",
                "sha256": digest,
                "path": candidate,
                "byte_size": len(body.encode("utf-8")),
                "line_count": len(body.splitlines()),
                "summary": "",
                "source": candidate,
            }
        return None

    def get_text(self, artifact_id_or_uri):
        """Return the full UTF-8 text of a stored artifact, raising KeyError if missing."""
        meta = self.get_meta(artifact_id_or_uri)
        if not meta or not os.path.exists(meta["path"]):
            raise KeyError("Unknown artifact: %r" % (artifact_id_or_uri,))
        with open(meta["path"], "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()

    def read_lines(self, artifact_id_or_uri, start_line=1, limit=120, end_line=None):
        """Return single-numbered slice text from a stored artifact (1-indexed inclusive bounds)."""
        text = self.get_text(artifact_id_or_uri)
        lines = text.splitlines()
        total = len(lines)
        start_idx = min(total, max(0, int(start_line or 1) - 1))
        if end_line is not None:
            effective_limit = max(1, int(end_line) - start_idx)
        else:
            effective_limit = max(1, int(limit or 120))
        end_idx = min(total, start_idx + effective_limit)

        norm_id = self._normalize_id(artifact_id_or_uri)
        rendered = []
        for idx in range(start_idx, end_idx):
            rendered.append("%6d|%s" % (idx + 1, lines[idx]))
        header = "[Artifact %s | lines %d-%d of %d]" % (
            norm_id,
            start_idx + 1 if total else 0,
            end_idx,
            total,
        )
        footer = ""
        if end_idx < total:
            footer = "\n... (%d more lines; call read_slice with artifact_id=%r, start_line=%d)" % (
                total - end_idx,
                norm_id,
                end_idx + 1,
            )
        return header + "\n" + "\n".join(rendered) + footer

    def list_records(self, kind=None):
        """Return all stored artifact metadata dicts, optionally filtered by ``kind``."""
        with self._lock:
            items = [dict(rec) for rec in self._records.values()]
        if kind:
            items = [rec for rec in items if rec.get("kind") == kind]
        items.sort(key=lambda rec: rec.get("artifact_id", ""))
        return items

    def _normalize_id(self, value):
        """Strip ``artifact://`` prefixes or file extensions from an identifier."""
        raw = str(value or "").strip()
        if raw.startswith("artifact://"):
            raw = raw[len("artifact://"):]
        base = os.path.basename(raw)
        stem, ext = os.path.splitext(base)
        if ext in (".txt", ".json", ".md", ".diff"):
            return stem
        return base or raw

    def _resolve_candidate_path(self, value):
        """Safely map an artifact ID or path onto a real file strictly inside ``artifacts_dir``."""
        raw = str(value or "").strip()
        if raw.startswith("artifact://"):
            raw = raw[len("artifact://"):]
        root_real = os.path.realpath(self.artifacts_dir)

        candidates = [raw]
        for folder in (self.artifacts_dir, self.contracts_dir):
            for ext in ("", ".txt", ".json", ".md", ".diff"):
                candidates.append(os.path.join(folder, raw + ext))

        for cand in candidates:
            if not cand:
                continue
            real = os.path.realpath(cand)
            if (real == root_real or real.startswith(root_real + os.sep)) and os.path.isfile(real):
                return real
        return None
