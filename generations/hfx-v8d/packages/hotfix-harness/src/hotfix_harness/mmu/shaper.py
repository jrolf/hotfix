"""Stage 1 Pre-Ingestion Middle-Out Observation Shaper for the TFC V2a 50k Context MMU.

When a tool observation stays at or below ``inline_observation_cap_tokens`` (``1,500`` tokens at
50k, and ``2,200`` tokens for ``read_slice`` windows), it enters ``Zone 3`` verbatim with zero
indirection. When an observation exceeds that inline allowance:

    1. Save the complete raw un-numbered payload to ``.tfc/artifacts/obs_<sha12>.txt``.
    2. Index 40-line overlapping chunks into ``VectorIndex`` (``EMBED`` + ``numpy`` or BM25).
    3. Render a true **Middle-Out Snip**: concrete head lines + structural symbol spans (for
       source code) + an explicit ``[... snipped -> artifact_id=obs_<sha12> ...]`` marker +
       concrete tail lines (preserving trailing tracebacks and return values).
"""

import json
import os

from hotfix_harness.config import DEFAULT_CONFIG, scaled_budgets
from hotfix_harness.index.symbols import SOURCE_EXTENSIONS, extract_code_outline, format_symbol_outline
from hotfix_harness.mmu.tokens import default_calibrator


def _classify_payload(tool_name, hint_path, raw_output):
    """Classify an observation into ``'code'``, ``'shell'``, or ``'document'``."""
    name = str(tool_name or "").lower()
    if name in ("bash", "bash_scoped", "run_checks"):
        return "shell"
    if hint_path:
        _, ext = os.path.splitext(str(hint_path).lower())
        if ext in SOURCE_EXTENSIONS:
            return "code"
    if name in ("read", "read_slice") and ("def " in raw_output or "class " in raw_output or "function " in raw_output):
        return "code"
    return "document"


_ERROR_ANCHOR_TOKENS = (
    "FAILED",
    "AssertionError",
    "Traceback (most recent call last)",
    "error[E",
    "FAIL:",
    "SyntaxError:",
    "TypeError:",
    "ValueError:",
)


def _extract_error_anchor_window(lines, start_after=0, end_before=None, window_lines=20):
    """Find the first high-signal error/traceback anchor and return a centered line window.

    Returns:
        tuple: ``(anchor_block_text, window_start_idx, window_end_idx)`` or ``("", -1, -1)``.
    """
    total = len(lines)
    upper = total if end_before is None else min(total, int(end_before))
    anchor_idx = -1
    for idx in range(max(0, int(start_after)), upper):
        line = lines[idx]
        for tok in _ERROR_ANCHOR_TOKENS:
            if tok in line:
                anchor_idx = idx
                break
        if anchor_idx != -1:
            break
    if anchor_idx == -1:
        return "", -1, -1

    half = max(4, int(window_lines) // 2)
    win_start = max(int(start_after), anchor_idx - half)
    win_end = min(upper, win_start + int(window_lines))
    block = "\n".join("%6d|%s" % (i + 1, lines[i][:140]) for i in range(win_start, win_end))
    return block, win_start, win_end


def _build_middle_out_snip(raw_output, payload_kind, artifact_id, est_tokens, is_error=False, hint_path=None):
    """Render concrete head lines + structural/error bridge + snipped marker + concrete tail lines."""
    lines = raw_output.splitlines()
    total = len(lines)

    # Wide-line / compact-line payloads (such as minified JSON or 2-line synthetic notes):
    # keep per-line width bounded so 35 offloaded observations stay comfortably under 8k tokens.
    if total <= 55:
        meta_bridge = ""
        stripped = raw_output.strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    keys = list(parsed.keys())
                    meta_bridge = "JSON object (%d keys): %s" % (len(keys), ", ".join(str(k) for k in keys[:20]))
                elif isinstance(parsed, list):
                    meta_bridge = "JSON array (%d elements)" % len(parsed)
            except ValueError:
                pass
        head_n = min(10, total)
        tail_n = min(8, max(0, total - head_n))
        tail_start = total - tail_n
        head_block = "\n".join("%6d|%s" % (i + 1, lines[i][:120]) for i in range(head_n))
        tail_block = "\n".join("%6d|%s" % (i + 1, lines[i][:120]) for i in range(tail_start, total))
        marker = (
            "[... ~%d tokens snipped -> artifact_id=%r (%d lines); "
            "call read_slice(artifact_id=%r, start_line=1, end_line=%d) or "
            "search_artifact(query=\"...\", artifact_id=%r) ...]"
            % (est_tokens, artifact_id, total, artifact_id, min(120, max(1, total)), artifact_id)
        )
        parts = [meta_bridge, head_block, marker, tail_block]
        return "\n".join(p for p in parts if p)

    if payload_kind == "shell":
        head_n = 20
        tail_n = 20
    else:
        head_n = 30
        tail_n = 30 if is_error else 22
    if head_n + tail_n > total:
        head_n = min(total, head_n)
        tail_n = max(0, total - head_n)
    tail_start = total - tail_n

    head_block = "\n".join("%6d|%s" % (i + 1, lines[i][:140]) for i in range(head_n))
    tail_block = "\n".join("%6d|%s" % (i + 1, lines[i][:140]) for i in range(tail_start, total))

    bridge_lines = []
    if payload_kind == "shell":
        err_block, w_s, w_e = _extract_error_anchor_window(
            lines, start_after=head_n, end_before=tail_start, window_lines=20
        )
        if err_block:
            bridge_lines.append("First Error/Failure Window (L%d-L%d):\n%s" % (w_s + 1, w_e, err_block))
    elif payload_kind == "code":
        symbols, _ = extract_code_outline(raw_output, filename=hint_path or "snippet.py")
        if symbols:
            bridge_lines.append("Symbols:\n" + format_symbol_outline(symbols, max_items=12))
    elif payload_kind == "document":
        headings = []
        for idx, line in enumerate(lines, start=1):
            if line.lstrip().startswith("#"):
                headings.append("  L%d: %s" % (idx, line.strip()[:90]))
        if headings:
            bridge_lines.append("Headings:\n" + "\n".join(headings[:10]))

    snipped_lines = max(0, tail_start - head_n)
    next_start = head_n + 1
    next_end = min(total, next_start + 119)
    bridge_lines.append(
        "[... %d middle lines (~%d tokens) snipped -> artifact_id=%r; "
        "call read_slice(artifact_id=%r, start_line=%d, end_line=%d) or "
        "search_artifact(query=\"...\", artifact_id=%r) ...]"
        % (snipped_lines, est_tokens, artifact_id, artifact_id, next_start, next_end, artifact_id)
    )

    parts = [head_block, "\n".join(bridge_lines), tail_block]
    return "\n".join(p for p in parts if p)


def _inline_cap_for_tool(tool_name, cfg):
    """Return the per-tool-class inline observation token allowance."""
    budgets = scaled_budgets(cfg)
    base_cap = budgets["inline_obs_cap"]
    name = str(tool_name or "").lower()
    if name in ("bash", "bash_scoped", "run_checks"):
        return min(base_cap, max(250, int(cfg.get("shell_inline_cap_tokens", 850))))
    if name in ("grep", "find", "search"):
        return min(base_cap, max(250, int(cfg.get("search_inline_cap_tokens", 800))))
    return base_cap


def shape_and_ingest_observation(
    tool_name,
    raw_output,
    is_error=False,
    artifact_store=None,
    vector_index=None,
    config=None,
    hint_path=None,
    model_id=None,
    calibrator=None,
    on_artifact=None,
):
    """Shape an observation prior to Zone 3 ingestion using Stage 1 Middle-Out Snipping.

    Returns:
        tuple: ``(inline_text, artifact_record_or_none)``.
    """
    text = str(raw_output or "")
    active_calibrator = calibrator or default_calibrator()
    cfg = config or DEFAULT_CONFIG
    inline_cap = _inline_cap_for_tool(tool_name, cfg)
    estimated_tokens = active_calibrator.estimate_text(text, model_id=model_id)

    if estimated_tokens <= inline_cap or artifact_store is None:
        return text, None

    payload_kind = _classify_payload(tool_name, hint_path, text)
    record = artifact_store.put(
        text,
        kind="observation",
        prefix="obs",
        ext=".txt",
        summary="%s output (%d lines)" % (tool_name, len(text.splitlines())),
        source=hint_path or tool_name,
    )
    if callable(on_artifact):
        on_artifact(record)

    if vector_index is not None:
        vector_index.ingest_text(
            text,
            kind="artifact",
            artifact_id=record["artifact_id"],
            path=hint_path or record["path"],
            window_lines=40,
            stride_lines=30,
        )

    snipped_body = _build_middle_out_snip(
        raw_output=text,
        payload_kind=payload_kind,
        artifact_id=record["artifact_id"],
        est_tokens=estimated_tokens,
        is_error=is_error,
        hint_path=hint_path,
    )
    source_note = (" | source=%s" % hint_path) if hint_path else ""
    handle = (
        "<offloaded_observation artifact_id=\"%s\" lines=\"%d\" est_tokens=\"%d\"%s>\n"
        "%s\n"
        "</offloaded_observation>"
    ) % (
        record["artifact_id"],
        record["line_count"],
        estimated_tokens,
        source_note,
        snipped_body,
    )
    return handle, record
