"""Zero-dependency Markdown frontmatter parser and serializer for TFC V3.

Supports the practical subset of frontmatter used across ``.tfc/``, ``.cursor/``, ``.agents/``,
and ``.claude/`` rules, skills, commands, and subagent definitions without requiring PyYAML:

- Plain ``key: value`` scalars (strings, single/double-quoted strings, booleans, ints, floats)
- Inline lists (``[a, b, c]``) and indented multi-line ``- item`` lists
- Folded (``>``, ``>-``) and literal (``|``, ``|-``) multi-line string blocks
- Files without frontmatter (returns ``({}, raw_text)`` cleanly)
"""


def _strip_quotes(val):
    """Remove matching outer single or double quotes from a scalar string."""
    s = val.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def _parse_scalar(raw):
    """Coerce a raw frontmatter scalar string into bool, int, float, list, or str."""
    s = raw.strip()
    if not s:
        return ""
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none", "~"):
        return None
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        items = []
        buf = []
        in_quote = None
        for ch in inner:
            if in_quote:
                if ch == in_quote:
                    in_quote = None
                buf.append(ch)
            elif ch in ('"', "'"):
                in_quote = ch
                buf.append(ch)
            elif ch == ",":
                token = _strip_quotes("".join(buf).strip())
                if token:
                    items.append(token)
                buf = []
            else:
                buf.append(ch)
        last = _strip_quotes("".join(buf).strip())
        if last:
            items.append(last)
        return items
    if (s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'"):
        return s[1:-1]
    try:
        if s.isdigit() or (s.startswith("-") and s[1:].isdigit()):
            return int(s)
        return float(s)
    except ValueError:
        return s


def parse_frontmatter(text):
    """Parse leading ``---`` frontmatter from ``text`` and return ``(meta_dict, body_str)``.

    If ``text`` does not start with a ``---`` delimiter or has no closing ``---``, returns
    ``({}, text)`` without raising.
    """
    raw = str(text or "")
    if not raw.startswith("---"):
        return {}, raw

    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, raw

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1:]).lstrip("\n")
    meta = {}

    i = 0
    total = len(fm_lines)
    while i < total:
        line = fm_lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue

        key_part, _, val_part = line.partition(":")
        key = key_part.strip()
        val_raw = val_part.strip()
        if not key:
            i += 1
            continue

        # Multi-line folded (> / >-) or literal (| / |-) block scalar.
        if val_raw in (">", ">-", "|", "|-"):
            is_folded = val_raw.startswith(">")
            block_lines = []
            i += 1
            block_indent = None
            while i < total:
                nxt = fm_lines[i]
                if not nxt.strip():
                    block_lines.append("")
                    i += 1
                    continue
                indent = len(nxt) - len(nxt.lstrip(" "))
                if indent == 0:
                    break
                if block_indent is None:
                    block_indent = indent
                block_lines.append(nxt[min(indent, block_indent):])
                i += 1
            while block_lines and block_lines[-1] == "":
                block_lines.pop()
            if is_folded:
                paragraphs = []
                cur = []
                for bl in block_lines:
                    if bl == "":
                        if cur:
                            paragraphs.append(" ".join(cur))
                            cur = []
                    else:
                        cur.append(bl.strip())
                if cur:
                    paragraphs.append(" ".join(cur))
                meta[key] = "\n\n".join(paragraphs)
            else:
                meta[key] = "\n".join(block_lines)
            continue

        # Indented multi-line list following an empty value.
        if val_raw == "":
            list_items = []
            j = i + 1
            while j < total:
                nxt = fm_lines[j]
                nxt_strip = nxt.strip()
                if not nxt_strip:
                    j += 1
                    continue
                if nxt.startswith(" ") or nxt.startswith("\t") or nxt_strip.startswith("- "):
                    if nxt_strip.startswith("- "):
                        list_items.append(_parse_scalar(nxt_strip[2:]))
                        j += 1
                        continue
                break
            if list_items:
                meta[key] = list_items
                i = j
                continue
            meta[key] = ""
            i += 1
            continue

        meta[key] = _parse_scalar(val_raw)
        i += 1

    return meta, body


def _format_scalar(val):
    """Format a scalar value for deterministic plain-ASCII frontmatter output."""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    text = str(val or "")
    if any(ch in text for ch in (":", "#", "[", "]", "{", "}", "\n")) or text.startswith(" ") or text.endswith(" "):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
        return '"%s"' % escaped
    return text


def dump_frontmatter(meta, body):
    """Serialize ``meta`` dict and ``body`` Markdown string into ``---`` frontmatter format."""
    if not meta:
        return str(body or "")

    out = ["---"]
    for key in sorted(meta.keys()):
        val = meta[key]
        if val is None:
            continue
        if isinstance(val, list):
            if not val:
                out.append("%s: []" % key)
            else:
                formatted = ", ".join(_format_scalar(item) for item in val)
                out.append("%s: [%s]" % (key, formatted))
        else:
            out.append("%s: %s" % (key, _format_scalar(val)))
    out.append("---")
    body_str = str(body or "").lstrip("\n")
    if body_str:
        return "\n".join(out) + "\n\n" + body_str
    return "\n".join(out) + "\n"


def first_summary_line(body, max_chars=160):
    """Extract a concise one-line summary from Markdown ``body`` when frontmatter omits description."""
    for line in str(body or "").splitlines():
        clean = line.strip().lstrip("#").strip()
        if clean:
            return clean[:max_chars]
    return ""
