"""Transcript model for Neo V7: the conversation as a plain list of segment dicts.

Rendering still mounts the same widgets as before. Copy Msg, Undo, Fork, and quoting
read this list, never the widgets. Live Copy Chat still uses the engine transcript;
without that transcript, Copy Chat formats this list. A later window can release
widgets without losing the conversation.

Each segment is a dict with:

- ``id``: stable string such as ``s3``
- ``turn``: person-message number (1, 2, 3...), or 0 for a notice outside a turn
- ``kind``: what was mounted (``user``, ``prose``, ``thought``, ``tool``, and so on)
- ``data``: the text and fields needed to copy or rebuild that segment
- ``expanded``: whether a foldable body is open
- ``height`` and ``width``: last recorded size in cells, or 0 before the first measure

Example::

    segments = []
    seq = [0]
    append_segment(segments, seq, 1, "user", {"text": "Hi", "stamp": "12:00:00.00"})
    append_segment(segments, seq, 1, "prose", {"text": "Hello."})
    copy_chat_from_model(segments)
"""


def new_segment(segment_id, turn, kind, data=None, expanded=True):
    """Return one segment dict.

    ``data`` is copied so later edits to the caller's dict do not leak into the model.
    ``height`` and ``width`` start at 0; the window fills them after layout.
    """
    payload = dict(data or {})
    return {
        "id": str(segment_id),
        "turn": int(turn or 0),
        "kind": str(kind or ""),
        "data": payload,
        "expanded": bool(expanded),
        "height": 0,
        "width": 0,
    }


def append_segment(segments, seq, turn, kind, data=None, expanded=True):
    """Append a new segment and return it.

    ``seq`` is a one-item list holding the last issued number, so ids stay unique
    after Undo drops later turns. Example: ``seq`` starts as ``[0]``.
    """
    seq[0] = int(seq[0]) + 1
    segment = new_segment("s%d" % seq[0], turn, kind, data=data, expanded=expanded)
    segments.append(segment)
    return segment


def segment_by_id(segments, segment_id):
    """Return the segment whose id is ``segment_id``, or None."""
    wanted = str(segment_id or "")
    if not wanted:
        return None
    for segment in segments:
        if segment.get("id") == wanted:
            return segment
    return None


def extend_segment_text(segments, segment_id, chunk, key="text"):
    """Append ``chunk`` to ``data[key]`` on the named segment. Return the segment or None."""
    segment = segment_by_id(segments, segment_id)
    if segment is None:
        return None
    piece = str(chunk or "")
    if not piece:
        return segment
    current = str(segment["data"].get(key) or "")
    segment["data"][key] = current + piece
    return segment


def set_segment_expanded(segments, segment_id, expanded):
    """Record whether the named segment's body is open. Return the segment or None."""
    segment = segment_by_id(segments, segment_id)
    if segment is None:
        return None
    segment["expanded"] = bool(expanded)
    return segment


def turns_at_or_after(segments, turn_id):
    """Return the sorted turn numbers in ``segments`` that Undo of ``turn_id`` removes."""
    tid = int(turn_id or 0)
    found = []
    seen = set()
    for segment in segments:
        turn = int(segment.get("turn") or 0)
        if turn >= tid and turn not in seen:
            seen.add(turn)
            found.append(turn)
    found.sort()
    return found


def drop_turns_from(segments, turn_id):
    """Return a new list without segments whose turn is ``turn_id`` or later.

    Notices with turn 0 stay, because they were not part of a person message.
    """
    tid = int(turn_id or 0)
    kept = []
    for segment in segments:
        turn = int(segment.get("turn") or 0)
        if turn == 0 or turn < tid:
            kept.append(segment)
    return kept


def has_turn(segments, turn_id):
    """Return True when the model still holds any segment of ``turn_id``."""
    tid = int(turn_id or 0)
    if tid < 1:
        return False
    for segment in segments:
        if int(segment.get("turn") or 0) == tid:
            return True
    return False


def user_text_for_turn(segments, turn_id):
    """Return the first person message text for ``turn_id``, or ``""``."""
    tid = int(turn_id or 0)
    for segment in segments:
        if segment.get("kind") == "user" and int(segment.get("turn") or 0) == tid:
            return str(segment.get("data", {}).get("text") or "")
    return ""


def user_text_for_segment(segments, segment_id):
    """Return one user segment's text, or ``""``.

    A turn can hold more than one user card (the opening message, then a
    ``Selected:`` answer). Copy Msg must name the card, not the turn.
    """
    segment = segment_by_id(segments, segment_id)
    if segment is None or segment.get("kind") != "user":
        return ""
    return str(segment.get("data", {}).get("text") or "")


def reply_text_for_turn(segments, turn_id):
    """Return every prose chunk of ``turn_id``, joined in model order."""
    tid = int(turn_id or 0)
    parts = []
    for segment in segments:
        if segment.get("kind") != "prose":
            continue
        if int(segment.get("turn") or 0) != tid:
            continue
        text = str(segment.get("data", {}).get("text") or "")
        if text:
            parts.append(text)
    return "".join(parts)


def prose_text_for_segment(segments, segment_id):
    """Return one prose segment's text, or ``""``."""
    segment = segment_by_id(segments, segment_id)
    if segment is None or segment.get("kind") != "prose":
        return ""
    return str(segment.get("data", {}).get("text") or "")


def copy_chat_from_model(segments):
    """Format user and prose segments as the stage walk's Copy Chat text.

    User cards become ``YOU (stamp):`` plus the message. Prose becomes ``AGENT:``
    plus the stripped reply. Other kinds (thoughts, tools, notices) stay out, matching
    the previous walk. Empty prose is skipped. Chunks are joined with a blank line.
    """
    chunks = []
    for segment in segments:
        kind = segment.get("kind")
        data = segment.get("data") or {}
        if kind == "user":
            stamp = str(data.get("stamp") or "")
            text = str(data.get("text") or "")
            chunks.append("YOU (%s):\n%s" % (stamp, text))
        elif kind == "prose":
            text = str(data.get("text") or "").strip()
            if text:
                chunks.append("AGENT:\n" + text)
    return "\n\n".join(chunks)


def model_plain_text(segments):
    """Return every segment's copyable text, joined with newlines, for quote lookup."""
    parts = []
    for segment in segments:
        data = segment.get("data") or {}
        for key in ("text", "reply", "markdown", "content", "detail", "summary", "prompt"):
            value = data.get(key)
            if value:
                parts.append(str(value))
        lines = data.get("lines")
        if isinstance(lines, list):
            for line in lines:
                parts.append(str(line))
    return "\n".join(parts)


def quote_from_model(segments, selected):
    """Return the selected text when it appears in the model, else ``""``.

    The person still chooses the range on screen. The quoted characters are accepted
    only when that same string (or its whitespace-collapsed form) is present in the
    model's stored text, so quoting never reads a widget buffer.
    """
    needle = str(selected or "")
    if not needle.strip():
        return ""
    hay = model_plain_text(segments)
    if needle in hay:
        return needle
    flat_needle = " ".join(needle.split())
    flat_hay = " ".join(hay.split())
    if flat_needle and flat_needle in flat_hay:
        return needle
    return ""
