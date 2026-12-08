"""In-memory + ``.npz`` disk vector index pairing ``thoughtflow.EMBED`` + ``numpy`` with BM25.

Computes sub-millisecond exact cosine similarity across thousands of L2-normalized ``float32``
rows via ``scores = matrix @ query_vec`` when an embedding model is configured, and gracefully
falls back to pure-Python Okapi BM25 lexical scoring (plus ``thoughtflow.embed.cosine_retrieve``
for list-backed unit tests) whenever no embedding client is reachable.
"""

import hashlib
import json
import math
import os
import re
import threading

from thoughtflow.embed import cosine_retrieve

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None


_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")


def _tokenize_bm25(text):
    """Split snake_case, camelCase, and plain words into lowercase BM25 tokens."""
    raw_words = _WORD_RE.findall(str(text or ""))
    tokens = []
    for word in raw_words:
        lowered = word.lower()
        tokens.append(lowered)
        # Also split camelCase and snake_case parts so partial identifier queries hit cleanly.
        parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", word).replace("_", " ").lower().split()
        for part in parts:
            if len(part) >= 2 and part != lowered:
                tokens.append(part)
    return tokens


def chunk_lines(text, window_lines=40, stride_lines=30):
    """Split ``text`` into overlapping line windows with exact 1-based ``start_line`` and ``end_line``."""
    lines = str(text or "").splitlines()
    if not lines:
        return []

    chunks = []
    total = len(lines)
    step = max(1, int(stride_lines))
    size = max(1, int(window_lines))

    idx = 0
    while idx < total:
        end_idx = min(total, idx + size)
        chunk_body = "\n".join(lines[idx:end_idx])
        chunks.append({
            "start_line": idx + 1,
            "end_line": end_idx,
            "text": chunk_body,
        })
        if end_idx >= total:
            break
        idx += step
    return chunks


def rank_chunks_cosine(query_vec, matrix, items, top_k=8, min_score=0.32):
    """Rank indexed plain-dict ``items`` against ``query_vec`` using NumPy ``float32`` BLAS.

    Falls back to ``thoughtflow.embed.cosine_retrieve`` when ``matrix`` is a plain Python list
    or ``numpy`` is unavailable so hermetic tests and minimal runtimes behave identically.
    """
    if len(items) == 0 or query_vec is None:
        return []

    if np is None or not isinstance(matrix, np.ndarray):
        hits = cosine_retrieve(query_vec, items, top_k=top_k, min_score=min_score)
        ranked_fallback = []
        for entry in hits:
            hit = dict(entry["item"])
            hit["score"] = round(float(entry["score"]), 4)
            ranked_fallback.append(hit)
        return ranked_fallback

    q = np.asarray(query_vec, dtype=np.float32)
    norm = float(np.linalg.norm(q))
    if norm == 0.0 or matrix.shape[0] != len(items) or matrix.shape[1] != q.shape[0]:
        return []
    q = q / norm

    # Single contiguous BLAS matrix-vector multiply over pre-normalized float32 rows.
    scores = matrix @ q
    keep_mask = scores >= float(min_score)
    candidate_indices = np.flatnonzero(keep_mask)
    if candidate_indices.size == 0:
        return []

    candidate_scores = scores[candidate_indices]
    order = np.argsort(-candidate_scores)[:int(top_k)]
    ranked = []
    for pos in order:
        idx = int(candidate_indices[pos])
        hit = dict(items[idx])
        hit.pop("embedding", None)
        hit["score"] = round(float(candidate_scores[pos]), 4)
        ranked.append(hit)
    return ranked


class VectorIndex:
    """Thread-safe hybrid semantic (``EMBED`` + ``numpy``) and BM25 lexical chunk index."""

    def __init__(self, embed_client=None, cache_dir=None, min_cosine=0.32):
        """Initialize the index with optional ``thoughtflow.EMBED`` client and ``.npz`` cache dir."""
        self.embed_client = embed_client
        self.cache_dir = os.path.abspath(cache_dir) if cache_dir else None
        self.min_cosine = float(min_cosine)
        self._lock = threading.Lock()
        self._items = []
        self._seen_hashes = set()
        self._matrix = None
        self._embed_cache = {}
        self._doc_tokens = []
        self._doc_freqs = {}
        self._total_doc_len = 0
        if self.cache_dir:
            os.makedirs(self.cache_dir, exist_ok=True)
            self._load_disk_cache()

    def _cache_paths(self):
        """Return ``(npz_path, meta_json_path)`` inside ``self.cache_dir``."""
        return (
            os.path.join(self.cache_dir, "vectors.npz"),
            os.path.join(self.cache_dir, "vectors_meta.json"),
        )

    def _load_disk_cache(self):
        """Load persisted SHA-keyed embedding vectors from ``.npz`` when available."""
        if np is None or not self.cache_dir:
            return
        npz_path, meta_path = self._cache_paths()
        if not (os.path.exists(npz_path) and os.path.exists(meta_path)):
            return
        try:
            with open(meta_path, "r", encoding="utf-8") as handle:
                keys = json.load(handle)
            archive = np.load(npz_path)
            matrix = archive["vectors"]
            if isinstance(keys, list) and matrix.shape[0] == len(keys):
                for idx, sha_key in enumerate(keys):
                    self._embed_cache[sha_key] = matrix[idx]
        except Exception:
            return

    def save_disk_cache(self):
        """Persist cached normalized ``float32`` embeddings to ``vectors.npz``."""
        if np is None or not self.cache_dir:
            return
        with self._lock:
            if not self._embed_cache:
                return
            keys = sorted(self._embed_cache.keys())
            stacked = np.vstack([self._embed_cache[k] for k in keys]).astype(np.float32)
        npz_path, meta_path = self._cache_paths()
        np.savez_compressed(npz_path, vectors=stacked)
        with open(meta_path, "w", encoding="utf-8") as handle:
            json.dump(keys, handle)

    def _embed_text(self, text):
        """Return an L2-normalized ``float32`` 1-D vector via ``self.embed_client``, or ``None``."""
        if self.embed_client is None:
            return None
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self._lock:
            cached = self._embed_cache.get(digest)
        if cached is not None:
            return cached

        try:
            raw_vec = self.embed_client.call(text)
            if isinstance(raw_vec, list) and raw_vec and isinstance(raw_vec[0], list):
                raw_vec = raw_vec[0]
        except Exception:
            return None

        if not raw_vec:
            return None
        if np is not None:
            arr = np.asarray(raw_vec, dtype=np.float32)
            norm = float(np.linalg.norm(arr))
            if norm == 0.0:
                return None
            arr = arr / norm
            with self._lock:
                self._embed_cache[digest] = arr
            return arr
        return list(raw_vec)

    def ingest_chunks(self, chunks, kind="artifact", artifact_id=None, path=None):
        """Add ``chunks`` (dicts with ``text``, ``start_line``, ``end_line``) to the index."""
        added = 0
        for chunk in chunks or []:
            body = str(chunk.get("text") or "").strip()
            if not body:
                continue
            dedupe_material = "%s|%s|%s|%s|%s" % (
                kind,
                artifact_id or "",
                path or "",
                chunk.get("start_line", 0),
                hashlib.sha256(body.encode("utf-8")).hexdigest()[:16],
            )
            with self._lock:
                if dedupe_material in self._seen_hashes:
                    continue

            vec = self._embed_text(body)
            tokens = _tokenize_bm25(body)
            record = {
                "kind": kind,
                "artifact_id": artifact_id,
                "path": path,
                "start_line": int(chunk.get("start_line", 1)),
                "end_line": int(chunk.get("end_line", 1)),
                "text": body,
            }
            if vec is not None and np is None:
                record["embedding"] = vec

            with self._lock:
                if dedupe_material in self._seen_hashes:
                    continue
                self._seen_hashes.add(dedupe_material)
                self._items.append(record)
                self._doc_tokens.append(tokens)
                self._total_doc_len += len(tokens)
                for term in set(tokens):
                    self._doc_freqs[term] = self._doc_freqs.get(term, 0) + 1

                if vec is not None and np is not None:
                    row = vec.reshape(1, -1)
                    if self._matrix is None:
                        self._matrix = row
                    elif self._matrix.shape[1] == row.shape[1]:
                        self._matrix = np.vstack([self._matrix, row])
                added += 1
        return added

    def ingest_text(self, text, kind="artifact", artifact_id=None, path=None, window_lines=40, stride_lines=30):
        """Chunk ``text`` into overlapping windows and ingest all chunks."""
        windows = chunk_lines(text, window_lines=window_lines, stride_lines=stride_lines)
        return self.ingest_chunks(windows, kind=kind, artifact_id=artifact_id, path=path)

    def search(self, query, top_k=8, kind=None, artifact_id=None, min_score=None):
        """Search indexed chunks by NumPy cosine similarity, falling back cleanly to Okapi BM25."""
        if not query:
            return []
        cutoff = self.min_cosine if min_score is None else float(min_score)

        with self._lock:
            items_snapshot = list(self._items)
            matrix_snapshot = self._matrix.copy() if (np is not None and self._matrix is not None) else None
            tokens_snapshot = list(self._doc_tokens)
            freqs_snapshot = dict(self._doc_freqs)
            total_len = self._total_doc_len

        if not items_snapshot:
            return []

        mask = []
        for idx, item in enumerate(items_snapshot):
            if kind and item.get("kind") != kind:
                continue
            if artifact_id and item.get("artifact_id") != artifact_id:
                continue
            mask.append(idx)
        if not mask:
            return []

        filtered_items = [items_snapshot[i] for i in mask]

        # Path 1: Vector cosine via EMBED + NumPy BLAS when embeddings cover all items.
        if self.embed_client is not None:
            q_vec = self._embed_text(str(query))
            if q_vec is not None:
                if np is not None and matrix_snapshot is not None and matrix_snapshot.shape[0] == len(items_snapshot):
                    sub_matrix = matrix_snapshot[mask]
                    hits = rank_chunks_cosine(q_vec, sub_matrix, filtered_items, top_k=top_k, min_score=cutoff)
                    if hits:
                        return hits
                elif all("embedding" in it for it in filtered_items):
                    hits = rank_chunks_cosine(q_vec, None, filtered_items, top_k=top_k, min_score=cutoff)
                    if hits:
                        return hits

        # Path 2: Pure-Python Okapi BM25 lexical fallback.
        return self._search_bm25(query, mask, items_snapshot, tokens_snapshot, freqs_snapshot, total_len, top_k=top_k)

    def _search_bm25(self, query, mask, items, doc_tokens, doc_freqs, total_len, top_k=8):
        """Score candidate chunks using Okapi BM25 (k1=1.5, b=0.75)."""
        q_terms = _tokenize_bm25(query)
        if not q_terms:
            return []

        n_docs = max(1, len(items))
        avg_dl = float(total_len) / float(n_docs) if total_len > 0 else 1.0
        k1 = 1.5
        b = 0.75

        scored = []
        for idx in mask:
            tokens = doc_tokens[idx]
            if not tokens:
                continue
            dl = len(tokens)
            counts = {}
            for tok in tokens:
                counts[tok] = counts.get(tok, 0) + 1

            score = 0.0
            for term in q_terms:
                tf = counts.get(term, 0)
                if tf == 0:
                    continue
                df = doc_freqs.get(term, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                denom = tf + k1 * (1.0 - b + b * (float(dl) / avg_dl))
                score += idf * ((tf * (k1 + 1.0)) / denom)

            if score > 0.0:
                hit = dict(items[idx])
                hit.pop("embedding", None)
                hit["score"] = round(score, 4)
                scored.append(hit)

        scored.sort(key=lambda item: (-item["score"], item.get("start_line", 0)))
        return scored[:int(top_k)]

    def size(self):
        """Return the number of indexed chunks."""
        with self._lock:
            return len(self._items)
