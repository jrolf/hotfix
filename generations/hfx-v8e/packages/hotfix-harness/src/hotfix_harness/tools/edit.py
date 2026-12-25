"""3-rung forgiving file edit tool with path-lease enforcement and closest-region hints.

Preserves V1's proven three-rung matcher:
  - Rung 1: Exact substring match (must occur uniquely).
  - Rung 2: Unicode NFKC + smart-quote + dash + special-space + trailing-whitespace normalized map.
  - Rung 3: Indentation-insensitive line-window match.

When no match succeeds, builds a line-numbered closest-region hint via ``difflib.SequenceMatcher``
so smaller local models self-correct in one step without re-reading the entire file.
"""

import difflib
import json
import os
import re
import stat
import tempfile
import unicodedata

from thoughtflow import TOOL

from hotfix_harness.graph.undo import remember_file
from hotfix_harness.tools.common import (
    ToolError,
    check_abort,
    check_path_lease,
    finalize_tool_output,
    is_scratch_rel_label,
    resolve_workspace_path,
)


_UTF8_BOM = "\ufeff"
_GUTTER_PREFIX_RE = re.compile(r"^\s*\d+\|(.*)$")


def _strip_line_number_gutters(text):
    """Strip accidental ``'   12|code'`` prefixes when every non-empty line carries a read_slice gutter."""
    if not text or "|" not in text:
        return None
    lines = text.split("\n")
    non_empty = [ln for ln in lines if ln.strip()]
    if not non_empty:
        return None
    stripped_lines = []
    for ln in lines:
        if not ln.strip():
            stripped_lines.append("")
            continue
        match = _GUTTER_PREFIX_RE.match(ln)
        if not match:
            return None
        stripped_lines.append(match.group(1))
    candidate = "\n".join(stripped_lines)
    return candidate if candidate != text else None


def _split_bom(text):
    """Separate a leading UTF-8 BOM from body text."""
    if text.startswith(_UTF8_BOM):
        return _UTF8_BOM, text[1:]
    return "", text


def _detect_line_ending(text):
    """Detect whether ``text`` uses ``\\r\\n`` or ``\\n``."""
    crlf = text.find("\r\n")
    lf = text.find("\n")
    if lf == -1 or crlf == -1:
        return "\n"
    return "\r\n" if crlf < lf else "\n"


def _normalize_to_lf(text):
    """Convert CRLF and bare CR line breaks to LF."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _restore_line_endings(text, ending):
    """Restore LF text to ``ending``."""
    if ending == "\r\n":
        return text.replace("\n", "\r\n")
    return text


def _apply_fuzzy_char_replacements(text):
    """Map curly quotes, Unicode dashes, and exotic spaces to plain ASCII."""
    out = text
    for ch in "\u2018\u2019\u201a\u201b":
        out = out.replace(ch, "'")
    for ch in "\u201c\u201d\u201e\u201f":
        out = out.replace(ch, '"')
    for ch in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212":
        out = out.replace(ch, "-")
    for ch in "\u00a0\u202f\u205f\u3000":
        out = out.replace(ch, " ")
    for code in range(0x2002, 0x200B):
        out = out.replace(chr(code), " ")
    return out


def _normalize_single_line_body(body):
    """NFKC-normalize, strip trailing spaces, and ASCII-clean one line body."""
    norm = unicodedata.normalize("NFKC", body).rstrip()
    return _apply_fuzzy_char_replacements(norm)


def _line_spans(content):
    """Return ``[{'start', 'end'}, ...]`` character spans per line including trailing LF."""
    spans = []
    offset = 0
    total = len(content)
    while offset < total:
        nl = content.find("\n", offset)
        if nl == -1:
            spans.append({"start": offset, "end": total})
            break
        spans.append({"start": offset, "end": nl + 1})
        offset = nl + 1
    return spans


def _build_fuzzy_map(content):
    """Build fuzzy-normalized text plus ``(index_to_orig, line_windows)`` offset mapping."""
    fuzzy_parts = []
    index_to_orig = []
    line_windows = []
    fuzzy_pos = 0

    for span in _line_spans(content):
        line = content[span["start"]:span["end"]]
        has_nl = line.endswith("\n")
        body = line[:-1] if has_nl else line
        trimmed = body.rstrip()
        fuzzy_body = _normalize_single_line_body(body)
        line_fuzzy_start = fuzzy_pos
        body_start = span["start"]

        for char_idx in range(len(fuzzy_body)):
            if char_idx < len(trimmed):
                index_to_orig.append(body_start + char_idx)
            elif trimmed:
                index_to_orig.append(body_start + len(trimmed) - 1)
            else:
                index_to_orig.append(body_start)

        fuzzy_parts.append(fuzzy_body)
        fuzzy_pos += len(fuzzy_body)
        line_windows.append((line_fuzzy_start, len(fuzzy_body), body_start, len(body)))
        if has_nl:
            fuzzy_parts.append("\n")
            index_to_orig.append(span["end"] - 1)
            fuzzy_pos += 1

    return "".join(fuzzy_parts), index_to_orig, line_windows


def _span_from_fuzzy_match(fuzzy_start, fuzzy_len, index_to_orig, line_windows):
    """Translate a fuzzy match span back to exact character offsets in ``content``."""
    orig_start = index_to_orig[fuzzy_start]
    orig_end = index_to_orig[fuzzy_start + fuzzy_len - 1] + 1
    fuzzy_end = fuzzy_start + fuzzy_len
    for lf_start, lf_len, body_start, body_len in line_windows:
        lf_end = lf_start + lf_len
        if fuzzy_start >= lf_start and fuzzy_end <= lf_end:
            if fuzzy_end == lf_end:
                orig_end = body_start + body_len
            break
        if lf_start <= fuzzy_start < lf_end:
            break
    return orig_start, orig_end


def _count_substring(text, needle):
    """Count non-overlapping occurrences of ``needle`` in ``text``."""
    if not needle:
        return 0
    count = 0
    pos = 0
    while True:
        idx = text.find(needle, pos)
        if idx == -1:
            break
        count += 1
        pos = idx + len(needle)
    return count


def _indent_insensitive_starts(content, old_text):
    """Find starting 0-based line indices where ``old_text`` matches after ``lstrip()``."""
    old_lines = old_text.split("\n") if old_text else []
    if not old_lines:
        return []
    file_lines = content.split("\n")
    n_old = len(old_lines)
    if len(file_lines) < n_old:
        return []
    starts = []
    for idx in range(0, len(file_lines) - n_old + 1):
        if all(file_lines[idx + off].lstrip() == old_lines[off].lstrip() for off in range(n_old)):
            starts.append(idx)
    return starts


def _closest_region_hint(content, old_text, max_lines=12):
    """Render a line-numbered snippet around the closest matching window in ``content``."""
    old_lines = old_text.split("\n") if old_text else []
    file_lines = content.split("\n")
    if not old_lines or not file_lines:
        return ""

    win = len(old_lines)
    best_ratio = -1.0
    best_start = 0
    if len(file_lines) >= win:
        for idx in range(0, len(file_lines) - win + 1):
            ratio = difflib.SequenceMatcher(None, file_lines[idx:idx + win], old_lines).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_start = idx

    half = max_lines // 2
    show_start = max(0, best_start - half)
    show_end = min(len(file_lines), show_start + max_lines)
    show_start = max(0, show_end - max_lines)
    return "\n".join(
        "%6d|%s" % (ln + 1, file_lines[ln])
        for ln in range(show_start, show_end)
    )


def _match_edit(content, old_text, rel_path, idx, total):
    """Match ``old_text`` across rungs 1..3 and return ``(start, end, rung)``."""
    label = "The edit" if total == 1 else ("edits[%d]" % (idx + 1))

    exact_n = _count_substring(content, old_text)
    if exact_n == 1:
        pos = content.index(old_text)
        return pos, pos + len(old_text), 1
    if exact_n > 1:
        raise ToolError(
            "%s matches %d occurrences in %s. Include more surrounding lines so oldText is unique."
            % (label, exact_n, rel_path)
        )

    fuzzy_content, idx_map, windows = _build_fuzzy_map(content)
    fuzzy_old = "\n".join(_normalize_single_line_body(ln) for ln in old_text.split("\n"))
    fuzzy_n = _count_substring(fuzzy_content, fuzzy_old)
    if fuzzy_n == 1:
        f_start = fuzzy_content.index(fuzzy_old)
        s_off, e_off = _span_from_fuzzy_match(f_start, len(fuzzy_old), idx_map, windows)
        return s_off, e_off, 2
    if fuzzy_n > 1:
        raise ToolError(
            "%s matches %d occurrences in %s (forgiving match). Include more surrounding context."
            % (label, fuzzy_n, rel_path)
        )

    starts = _indent_insensitive_starts(content, old_text)
    if len(starts) == 1:
        spans = _line_spans(content)
        n_lines = len(old_text.split("\n"))
        return spans[starts[0]]["start"], spans[starts[0] + n_lines - 1]["end"], 3
    if len(starts) > 1:
        raise ToolError(
            "%s matches %d occurrences in %s (indentation-insensitive). Include more context."
            % (label, len(starts), rel_path)
        )

    hint = _closest_region_hint(content, old_text)
    msg = "Could not find %s in %s." % (label.lower(), rel_path)
    if hint:
        msg += " Closest region (line numbers):\n" + hint
    raise ToolError(msg)


def _write_atomic_preserve_mode(abs_path, text):
    """Atomically write ``text`` to ``abs_path`` while preserving file permissions."""
    folder = os.path.dirname(abs_path) or "."
    mode = stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH
    if os.path.exists(abs_path):
        mode = stat.S_IMODE(os.stat(abs_path).st_mode)
    fd, tmp_path = tempfile.mkstemp(prefix=".tfc_edit_", dir=folder, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def _coerce_and_validate_edits(edits, old_text_legacy=None, new_text_legacy=None):
    """Repair common small-model edit payload shapes and validate non-empty ``oldText``."""
    raw = edits
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise ToolError("edits must be a JSON array: %s" % exc) from exc
    if isinstance(raw, dict):
        raw = [raw]
    if isinstance(old_text_legacy, str) and isinstance(new_text_legacy, str):
        raw = list(raw) if isinstance(raw, list) else []
        raw.append({"oldText": old_text_legacy, "newText": new_text_legacy})

    if not isinstance(raw, list) or not raw:
        raise ToolError("edits must be a non-empty list of {oldText, newText} objects.")

    cleaned = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ToolError("edits[%d] must be an object." % (idx + 1))
        old_val = entry.get("oldText")
        new_val = entry.get("newText")
        if not isinstance(old_val, str) or not isinstance(new_val, str):
            raise ToolError("edits[%d] requires string oldText and newText." % (idx + 1))
        if old_val == "":
            raise ToolError("oldText must not be empty.")
        cleaned.append({"oldText": old_val, "newText": new_val})

    if all(it["oldText"] == it["newText"] for it in cleaned):
        raise ToolError("No changes made (oldText equals newText).")
    return cleaned


def apply_edits_to_file(
    cwd,
    path,
    edits,
    allowed_paths=None,
    file_originals=None,
    run_key="default",
    oldText=None,
    newText=None,
    config=None,
    scratch_root=None,
    allow_forge_write=False,
    home_dir=None,
    exclude_paths=None,
    runtime_ctx=None,
):
    """Apply validated 4-rung edits to ``path`` inside ``cwd`` (or scratch root or a forged build).

    ``exclude_paths`` is the session exclusion list (V7c); a path inside it is refused with
    ``[EXCLUDED_PATH]`` before any read or write.

    ``allow_forge_write`` turns on the ``@forge/<version>/`` lease, which is how a builder
    repairs an inert forged build. The lease itself refuses the running build, the forge
    manifest, and the constitutional frozen paths, so passing the flag here never widens
    what may actually change. ``home_dir`` pins which versions tree the label resolves in.
    """
    abs_path, rel_path = resolve_workspace_path(
        cwd,
        path,
        allow_scratch=True,
        scratch_root=scratch_root,
        config=config,
        home_dir=home_dir,
        exclude_paths=exclude_paths,
        allow_forge_write=allow_forge_write,
    )
    lease_note = check_path_lease(
        rel_path,
        allowed_paths,
        cwd=cwd,
        config=config,
        runtime_ctx=runtime_ctx,
    )

    if not os.path.exists(abs_path):
        raise ToolError("File not found: %s" % rel_path)
    if os.path.isdir(abs_path):
        raise ToolError("%s is a directory, not a file." % rel_path)

    normalized_edits = _coerce_and_validate_edits(edits, oldText, newText)
    with open(abs_path, "r", encoding="utf-8", newline="") as handle:
        raw_content = handle.read()

    for item in normalized_edits:
        new_txt = str(item.get("newText") or "")
        if "[redacted: " in new_txt and "[redacted: " not in raw_content:
            raise ToolError(
                "Write rejected: payload contains a literal '[redacted: ...]' placeholder from masked tool "
                "output. Preserve the original secret expression or reference the environment variable by name."
            )

    bom, body = _split_bom(raw_content)
    ending = _detect_line_ending(body)
    content = _normalize_to_lf(body)

    resolved = []
    total = len(normalized_edits)
    used_forgiving = False
    for idx, item in enumerate(normalized_edits):
        old_lf = _normalize_to_lf(item["oldText"])
        new_lf = _normalize_to_lf(item["newText"])
        try:
            start, end, rung = _match_edit(content, old_lf, rel_path, idx, total)
        except ToolError:
            # Rung 4: recover cleanly if the model copied '%6d|' read_slice gutters into oldText.
            deguttered_old = _strip_line_number_gutters(old_lf)
            if deguttered_old is None:
                raise
            start, end, _ = _match_edit(content, deguttered_old, rel_path, idx, total)
            deguttered_new = _strip_line_number_gutters(new_lf)
            if deguttered_new is not None:
                new_lf = deguttered_new
            rung = 4
        if rung > 1:
            used_forgiving = True
        resolved.append({"start": start, "end": end, "newText": new_lf, "index": idx})

    resolved.sort(key=lambda r: r["start"])
    for i in range(1, len(resolved)):
        if resolved[i - 1]["end"] > resolved[i]["start"]:
            raise ToolError(
                "edits[%d] and edits[%d] overlap in %s. Merge them into one edit."
                % (resolved[i - 1]["index"] + 1, resolved[i]["index"] + 1, rel_path)
            )

    updated = content
    for item in reversed(resolved):
        updated = updated[:item["start"]] + item["newText"] + updated[item["end"]:]
    if updated == content:
        raise ToolError("No changes made.")

    if isinstance(file_originals, dict) and not is_scratch_rel_label(rel_path):
        remember_file(file_originals, run_key, abs_path)

    final_text = bom + _restore_line_endings(updated, ending)
    _write_atomic_preserve_mode(abs_path, final_text)

    diff_text = "".join(
        difflib.unified_diff(
            content.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=rel_path,
            tofile=rel_path,
            n=3,
        )
    )
    note = " (forgiving match)" if used_forgiving else ""
    summary = "Edited %s (%d replacement%s)%s." % (
        rel_path,
        len(resolved),
        "" if len(resolved) == 1 else "s",
        note,
    )
    if lease_note:
        summary = "%s\n%s" % (summary, lease_note)
    return summary, diff_text


def make_edit_tool(runtime_ctx):
    """Build the ``edit`` ``thoughtflow.TOOL`` bound to ``runtime_ctx``."""

    def _run_edit(path, edits=None, oldText=None, newText=None):
        """Apply one or more unique replacements to ``path`` within ``allowed_paths``."""
        try:
            check_abort(runtime_ctx)
            summary, diff_text = apply_edits_to_file(
                cwd=runtime_ctx["cwd"],
                path=path,
                edits=edits,
                allowed_paths=runtime_ctx.get("allowed_paths"),
                file_originals=runtime_ctx.get("file_originals"),
                run_key=runtime_ctx.get("run_id") or "default",
                oldText=oldText,
                newText=newText,
                config=runtime_ctx.get("config"),
                scratch_root=runtime_ctx.get("scratch_root"),
                allow_forge_write=True,
                home_dir=runtime_ctx.get("home_dir"),
                exclude_paths=runtime_ctx.get("exclude_paths"),
                runtime_ctx=runtime_ctx,
            )
            mut_list = runtime_ctx.get("mutated_paths")
            if isinstance(mut_list, list):
                _, rel = resolve_workspace_path(
                    runtime_ctx["cwd"],
                    path,
                    allow_scratch=True,
                    scratch_root=runtime_ctx.get("scratch_root"),
                    config=runtime_ctx.get("config"),
                    home_dir=runtime_ctx.get("home_dir"),
                    allow_forge_write=True,
                )
                if not is_scratch_rel_label(rel) and rel not in mut_list:
                    mut_list.append(rel)
            combined = "%s\n%s" % (summary, diff_text)
            return finalize_tool_output("edit", combined, runtime_ctx, hint_path=path)
        except ToolError as exc:
            return finalize_tool_output("edit", "Error: %s" % exc, runtime_ctx, is_error=True, hint_path=path)

    return TOOL(
        name="edit",
        description=(
            "Edit a single file using unique text replacements. Every edits[].oldText must match "
            "a unique non-overlapping span of the file. Merge adjacent changes into one edit."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path to modify (must match allowed_paths; '@forge/<version>/...' edits a forged build)."},
                "edits": {
                    "type": "array",
                    "description": "Non-overlapping {oldText, newText} replacements.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "oldText": {"type": "string", "description": "Unique original text span."},
                            "newText": {"type": "string", "description": "Replacement text."},
                        },
                        "required": ["oldText", "newText"],
                    },
                },
            },
            "required": ["path", "edits"],
        },
        fn=_run_edit,
    )
