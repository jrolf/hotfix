"""Unified single-numbered slice reader and Plane B context unpacker for workspace files and artifacts."""

import hashlib
import json
import os

from thoughtflow import TOOL

from hotfix_harness.config import DEFAULT_CONFIG, eval_enforced, scaled_budgets
from hotfix_harness.index.symbols import SOURCE_EXTENSIONS, extract_code_outline, format_symbol_outline
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.sovereignty.redact import redact_text
from hotfix_harness.tools.common import ToolError, check_abort, resolve_workspace_path


DEFAULT_SLICE_LIMIT = 280
MAX_SLICE_LIMIT = 600


def _unpack_artifact_slice(runtime_ctx, target_id, start_line=1, limit=DEFAULT_SLICE_LIMIT, end_line=None):
    """Read a bounded single-numbered window from Plane B ``ArtifactStore``."""
    store = (runtime_ctx or {}).get("artifact_store")
    if store is None:
        return "Error: artifact_store is not configured."

    clamped_start = max(1, int(start_line or 1))
    clamped_end = None
    if end_line is not None:
        clamped_end = max(clamped_start, min(clamped_start + MAX_SLICE_LIMIT - 1, int(end_line)))
    clamped_limit = max(1, min(MAX_SLICE_LIMIT, int(limit or DEFAULT_SLICE_LIMIT)))

    try:
        out = store.read_lines(
            target_id,
            start_line=clamped_start,
            limit=clamped_limit,
            end_line=clamped_end,
        )
    except KeyError as exc:
        return "Error: %s" % exc

    scrubbed_slice = redact_text(out)
    if len(scrubbed_slice) > 9500:
        scrubbed_slice = (
            scrubbed_slice[:9500].rstrip()
            + "\n... [slice clamped at 9500 chars; narrow end_line/limit or advance start_line]"
        )
    return scrubbed_slice


def _format_oversized_file_snip(rel_path, all_lines, start_idx, end_idx, artifact_id, est_tokens):
    """Build a single-numbered middle-out snip when even the requested slice exceeds 2,200 tokens."""
    total = len(all_lines)
    win_len = end_idx - start_idx
    head_n = min(35, win_len)
    tail_n = min(25, max(0, win_len - head_n))
    tail_start = end_idx - tail_n

    head_lines = [
        "%6d|%s" % (idx + 1, all_lines[idx][:160])
        for idx in range(start_idx, start_idx + head_n)
    ]
    tail_lines = [
        "%6d|%s" % (idx + 1, all_lines[idx][:160])
        for idx in range(tail_start, end_idx)
    ]

    bridge_parts = []
    _, ext = os.path.splitext(rel_path.lower())
    if ext in SOURCE_EXTENSIONS:
        symbols, _ = extract_code_outline("\n".join(all_lines), filename=rel_path)
        if symbols:
            bridge_parts.append("Symbol spans in %s:\n%s" % (rel_path, format_symbol_outline(symbols, max_items=14)))

    snipped_count = max(0, tail_start - (start_idx + head_n))
    snip_start = start_idx + head_n + 1
    snip_end = min(end_idx, snip_start + 119)
    bridge_parts.append(
        "[... %d middle lines (~%d tokens) snipped -> artifact_id=%r; "
        "call read_slice(artifact_id=%r, start_line=%d, end_line=%d) to unpack exact lines ...]"
        % (snipped_count, est_tokens, artifact_id, artifact_id, snip_start, max(snip_start, snip_end))
    )

    header = "[File %s | lines %d-%d of %d | raw stored as %s]" % (
        rel_path,
        start_idx + 1 if total else 0,
        end_idx,
        total,
        artifact_id,
    )
    sections = [header, "\n".join(head_lines), "\n".join(bridge_parts)]
    if tail_lines:
        sections.append("\n".join(tail_lines))
    return "\n".join(part for part in sections if part)


LARGE_STRUCTURED_FILE_BYTES = 50 * 1024


def _render_large_json_preview(abs_path, rel_path, byte_size):
    """Render a compact <800-token structural schema header + head sample for >50KB JSON/JSONL files."""
    lower = rel_path.lower()
    header_lines = [
        "[Large Structured Data File %s | %d bytes (~%d KB)]" % (rel_path, byte_size, byte_size // 1024),
    ]
    sample_lines = []
    if lower.endswith(".jsonl"):
        line_count = 0
        first_keys = []
        with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
            for raw_ln in handle:
                line_count += 1
                if len(sample_lines) < 12:
                    clipped = raw_ln.rstrip()
                    sample_lines.append("%6d|%s" % (line_count, (clipped[:200] + "..." if len(clipped) > 200 else clipped)))
                if not first_keys and raw_ln.strip():
                    try:
                        rec = json.loads(raw_ln)
                        if isinstance(rec, dict):
                            first_keys = ["%s (%s)" % (k, type(v).__name__) for k, v in list(rec.items())[:25]]
                    except ValueError:
                        pass
        header_lines.append("Format: JSON Lines (%d records)" % line_count)
        if first_keys:
            header_lines.append("Record Schema (sample keys): " + ", ".join(first_keys))
    else:
        try:
            if byte_size <= 8 * 1024 * 1024:
                with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
                    parsed = json.load(handle)
                if isinstance(parsed, dict):
                    key_desc = []
                    for k in list(parsed.keys())[:25]:
                        val = parsed[k]
                        vtype = type(val).__name__
                        if isinstance(val, (list, dict)):
                            key_desc.append("%s (%s, len=%d)" % (k, vtype, len(val)))
                        else:
                            key_desc.append("%s (%s)" % (k, vtype))
                    header_lines.append("Top-Level JSON Object (%d keys): %s" % (len(parsed), ", ".join(key_desc)))
                elif isinstance(parsed, list):
                    elem_info = ""
                    if parsed and isinstance(parsed[0], dict):
                        elem_info = " | element keys: " + ", ".join(list(parsed[0].keys())[:20])
                    header_lines.append("Top-Level JSON Array (len=%d)%s" % (len(parsed), elem_info))
        except Exception:
            header_lines.append("Schema Note: JSON exceeds quick parse or is malformed; showing head lines.")

        with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
            for idx in range(18):
                raw_ln = handle.readline()
                if not raw_ln:
                    break
                clipped = raw_ln.rstrip()
                sample_lines.append("%6d|%s" % (idx + 1, (clipped[:200] + "..." if len(clipped) > 200 else clipped)))

    hint = (
        "\n... [Schema preview shown for >50 KB structured data file. "
        "Pass explicit start_line/end_line to read_slice(path=%r, start_line=1, end_line=120) "
        "for exact line ranges, or query structurally with `jq` in bash_scoped.]" % rel_path
    )
    return redact_text("\n".join(header_lines) + "\nSample Head:\n" + "\n".join(sample_lines) + hint)


def make_read_slice_tool(runtime_ctx):
    """Build the ``read_slice`` ``thoughtflow.TOOL`` bound to ``runtime_ctx``."""

    def _run_read_slice(path=None, artifact_id=None, id=None, start_line=1, end_line=None, limit=DEFAULT_SLICE_LIMIT):
        """Read a single-numbered window from workspace ``path`` (or ``@self/...``) or Plane B ``artifact_id``."""
        try:
            check_abort(runtime_ctx)
            target_art = artifact_id or id
            if target_art:
                return _unpack_artifact_slice(
                    runtime_ctx,
                    target_id=target_art,
                    start_line=start_line,
                    limit=limit,
                    end_line=end_line,
                )

            if isinstance(runtime_ctx, dict):
                runtime_ctx["_consecutive_bash_recon"] = 0

            if not path:
                return "Error: provide either 'path' (workspace file) or 'artifact_id' (Plane B artifact)."

            abs_path, rel_path = resolve_workspace_path(
                runtime_ctx["cwd"],
                path,
                allow_self_read=True,
                allow_scratch=True,
                scratch_root=runtime_ctx.get("scratch_root"),
                config=runtime_ctx.get("config"),
                home_dir=runtime_ctx.get("home_dir"),
                exclude_paths=runtime_ctx.get("exclude_paths"),
            )
            if not os.path.exists(abs_path):
                return "Error: file not found: %s" % rel_path
            if os.path.isdir(abs_path):
                return "Error: %s is a directory; use ls instead." % rel_path

            # Schema-first preview for >50KB .json / .jsonl files when no explicit range was requested.
            byte_size = os.path.getsize(abs_path)
            if (
                byte_size > LARGE_STRUCTURED_FILE_BYTES
                and rel_path.lower().endswith((".json", ".jsonl"))
                and int(start_line or 1) == 1
                and end_line is None
            ):
                return _render_large_json_preview(abs_path, rel_path, byte_size)

            with open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
                raw_file_text = handle.read()
            all_lines = raw_file_text.splitlines()

            clamped_start = max(1, int(start_line or 1))
            if end_line is not None:
                req_limit = max(1, int(end_line) - clamped_start + 1)
            else:
                req_limit = int(limit or DEFAULT_SLICE_LIMIT)
            clamped_limit = max(1, min(MAX_SLICE_LIMIT, req_limit))

            total = len(all_lines)
            start_idx = min(total, clamped_start - 1)
            end_idx = min(total, start_idx + clamped_limit)
            eff_start_line = start_idx + 1 if total else 0

            cfg = runtime_ctx.get("config") or DEFAULT_CONFIG
            if isinstance(runtime_ctx, dict) and (eval_enforced(cfg) or bool(cfg.get("enable_read_dedup", False))):
                file_sha = hashlib.sha256(raw_file_text.encode("utf-8", errors="replace")).hexdigest()[:16]
                seen_reads = runtime_ctx.setdefault("_seen_reads", {})
                prev_spans = seen_reads.setdefault(rel_path, [])
                for prev in prev_spans:
                    if (
                        prev.get("sha") == file_sha
                        and prev.get("start") <= eff_start_line
                        and prev.get("end") >= end_idx
                    ):
                        return (
                            "[Duplicate read_slice skipped: %s lines %d-%d are unchanged since earlier read "
                            "(lines %d-%d already in context). Refer to the earlier slice above, pass a new "
                            "start_line/end_line window, or apply your edit.]"
                            % (rel_path, eff_start_line, end_idx, prev["start"], prev["end"])
                        )
                # Drop stale spans if file content hash changed after an edit.
                prev_spans[:] = [p for p in prev_spans if p.get("sha") == file_sha]
                prev_spans.append({"sha": file_sha, "start": eff_start_line, "end": end_idx})

            numbered = [
                "%6d|%s" % (idx + 1, all_lines[idx])
                for idx in range(start_idx, end_idx)
            ]
            header = "[File %s | lines %d-%d of %d]" % (
                rel_path,
                start_idx + 1 if total else 0,
                end_idx,
                total,
            )
            if end_idx < total:
                footer = "\n... (%d more lines; call read_slice with path=%r, start_line=%d)" % (
                    total - end_idx,
                    rel_path,
                    end_idx + 1,
                )
            else:
                footer = ""
            body = header + "\n" + "\n".join(numbered) + footer

            extra_rules_block = ""
            rule_hook = runtime_ctx.get("on_file_read")
            if callable(rule_hook):
                extra_rules = rule_hook(rel_path)
                if extra_rules:
                    extra_rules_block = "\n\n<scoped_rules path=\"%s\">\n%s\n</scoped_rules>" % (rel_path, extra_rules)

            full_inline = redact_text(body + extra_rules_block)
            slice_cap = scaled_budgets(cfg)["read_slice_inline_cap"]
            cal = runtime_ctx.get("calibrator") or default_calibrator()
            est_tokens = cal.estimate_text(full_inline, model_id=runtime_ctx.get("model_id"))

            store = runtime_ctx.get("artifact_store")
            if est_tokens <= slice_cap or store is None:
                return full_inline

            # Store RAW UN-NUMBERED file text on Plane B so subsequent artifact_id reads
            # format '%6d|' once and never double-prefix line numbers.
            rec = store.put(
                raw_file_text,
                kind="observation",
                prefix="obs",
                ext=".txt",
                summary="raw file %s (%d lines)" % (rel_path, total),
                source=rel_path,
            )
            on_art = runtime_ctx.get("on_artifact")
            if callable(on_art):
                on_art(rec)
            vindex = runtime_ctx.get("vector_index")
            if vindex is not None:
                vindex.ingest_text(
                    raw_file_text,
                    kind="artifact",
                    artifact_id=rec["artifact_id"],
                    path=rel_path,
                    window_lines=40,
                    stride_lines=30,
                )

            snipped = _format_oversized_file_snip(
                rel_path=rel_path,
                all_lines=all_lines,
                start_idx=start_idx,
                end_idx=end_idx,
                artifact_id=rec["artifact_id"],
                est_tokens=est_tokens,
            )
            return redact_text(snipped + extra_rules_block)
        except ToolError as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="read_slice",
        description=(
            "Read a single-numbered line window from a workspace file (via path) or unpack an "
            "offloaded/snipped Plane B artifact or archived message (via artifact_id). "
            "Defaults to 140 lines from start_line=1."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative workspace file path to read."},
                "artifact_id": {"type": "string", "description": "Plane B artifact ID (obs_<sha12> or msg_<sha12>)."},
                "start_line": {"type": "integer", "description": "1-based starting line number (default 1)."},
                "end_line": {"type": "integer", "description": "Optional 1-based inclusive ending line number."},
                "limit": {"type": "integer", "description": "Maximum lines to read (default 140, max 400)."},
            },
        },
        fn=_run_read_slice,
    )
    tool.concurrent_safe = True
    return tool


def make_unpack_context_tool(runtime_ctx):
    """Build the dedicated ``unpack_context(id, start_line, end_line)`` Plane B recovery tool."""

    def _run_unpack_context(id, start_line=1, end_line=120):
        """Retrieve exact line ranges from a snipped ``obs_<sha12>`` or ``msg_<sha12>`` artifact."""
        try:
            check_abort(runtime_ctx)
            if not id:
                return "Error: 'id' is required (for example obs_a1b2c3d4e5f6 or msg_a1b2c3d4e5f6)."
            return _unpack_artifact_slice(
                runtime_ctx,
                target_id=id,
                start_line=start_line,
                end_line=end_line,
            )
        except ToolError as exc:
            return "Error: %s" % exc

    tool = TOOL(
        name="unpack_context",
        description=(
            "Unpack exact line ranges from a middle-out snipped observation (obs_<sha12>) "
            "or archived conversation message (msg_<sha12>) stored on Plane B."
        ),
        parameters={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Artifact ID from the snipped marker (obs_... or msg_...)."},
                "start_line": {"type": "integer", "description": "1-based inclusive start line (default 1)."},
                "end_line": {"type": "integer", "description": "1-based inclusive end line (default 120)."},
            },
            "required": ["id"],
        },
        fn=_run_unpack_context,
    )
    tool.concurrent_safe = True
    return tool
