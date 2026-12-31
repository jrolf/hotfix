"""Transcript model for Neo V7: the conversation as a plain list of segment dicts.

Rendering still mounts the same widgets as before. Copy Msg, Undo, Fork, and quoting
read this list, never the widgets. Copying the chat still uses the engine transcript;
without that transcript, the copy formats this list. A later window can release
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


def engine_turn_index(messages, prompts, turn_id):
    """Return the engine's 1-based person-message number for screen turn ``turn_id``.

    The two counts differ after a steer. A message sent while the agent is working is
    drawn inside the running turn, but the engine may store it as a person message of
    its own, so screen turn 2 can be the engine's message 3. ``SessionEngine.rewind``
    needs the engine's number, or it cuts the conversation in the wrong place.

    ``messages`` is ``engine.visible_messages()`` and ``prompts`` maps each screen turn
    to its text. Each turn is matched, in order, to the next person message with the
    same text. When a turn has no match the screen number is returned unchanged.

    Example::

        messages = [{"role": "user", "content": "one"},
                    {"role": "user", "content": "a steer"},
                    {"role": "user", "content": "two"}]
        engine_turn_index(messages, {1: "one", 2: "two"}, 2)   # 3
    """
    target = int(turn_id or 0)
    sent = []
    for message in messages or []:
        if message.get("role") == "user":
            sent.append(str(message.get("content") or "").strip())
    position = 0
    for turn in range(1, target + 1):
        wanted = str(prompts.get(turn) or "").strip()
        while position < len(sent) and sent[position] != wanted:
            position += 1
        if position >= len(sent):
            return target
        position += 1
    return position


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


def split_markdown_blocks(text):
    """Split Markdown into top-level block slices that join back to ``text``.

    Uses the same ``gfm-like`` parser Textual's Markdown widget uses, so a fence,
    list, table, or quote stays one block. Blank lines between blocks stay attached
    to the block before them, so ``"".join(split_markdown_blocks(text)) == text``.
    An empty or whitespace-only string returns no blocks.

    Example: ``split_markdown_blocks("A\\n\\nB")`` is ``["A\\n\\n", "B"]``.
    """
    source = str(text or "")
    if not source.strip():
        return []
    from markdown_it import MarkdownIt

    parser = MarkdownIt("gfm-like")
    lines = source.splitlines(keepends=True)
    ranges = []
    for token in parser.parse(source):
        if token.level != 0 or token.map is None or token.nesting == -1:
            continue
        start, end = token.map
        if ranges and start < ranges[-1][1]:
            continue
        ranges.append((start, end))
    if not ranges:
        return [source]
    slices = []
    cursor = 0
    for index, (_start, end) in enumerate(ranges):
        stop = end
        if index + 1 < len(ranges):
            # Keep the blank lines that sit between this block and the next.
            stop = ranges[index + 1][0]
        slices.append("".join(lines[cursor:stop]))
        cursor = stop
    if cursor < len(lines):
        tail = "".join(lines[cursor:])
        if slices:
            slices[-1] += tail
        else:
            slices.append(tail)
    if "".join(slices) != source:
        return [source]
    return slices


def replace_segment_with_blocks(segments, segment_id, kind):
    """Replace one prose or thought segment with one segment per Markdown block.

    The first block keeps the original id so Copy Msg still finds the reply. Each
    block stores the full reply in ``data["run"]`` and its own slice in ``data["text"]``.
    Returns the new block segments, or an empty list when there is nothing to split.
    """
    segment = segment_by_id(segments, segment_id)
    if segment is None:
        return []
    text = str(segment.get("data", {}).get("text") or "")
    blocks = split_markdown_blocks(text)
    if len(blocks) <= 1:
        return [segment]
    index = segments.index(segment)
    turn = segment.get("turn")
    expanded = segment.get("expanded", True)
    built = []
    for offset, block in enumerate(blocks):
        if offset == 0:
            piece = segment
            piece["kind"] = kind
        else:
            piece = new_segment("%s.%d" % (segment_id, offset), turn, kind, expanded=expanded)
        piece["data"] = dict(segment.get("data") or {})
        piece["data"]["text"] = block
        piece["data"]["run"] = text
        built.append(piece)
    segments[index:index + 1] = built
    return built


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
    """Return the reply a prose Copy Msg should copy.

    After a reply is split into blocks, the clicked card still names the first
    block. ``data["run"]`` holds the whole reply so Copy Msg stays the full text.
    """
    segment = segment_by_id(segments, segment_id)
    if segment is None or segment.get("kind") != "prose":
        return ""
    run = segment.get("data", {}).get("run")
    if run:
        return str(run)
    return str(segment.get("data", {}).get("text") or "")


def copy_chat_from_model(segments):
    """Format user and prose segments as the stage walk's chat copy text.

    User cards become ``YOU (stamp):`` plus the message. Consecutive prose blocks
    of the same reply become one ``AGENT:`` section, so splitting a reply does not
    change the chat copy. Other kinds stay out. Empty prose is skipped.
    """
    chunks = []
    prose_parts = []
    prose_turn = None

    def flush_prose():
        text = "".join(prose_parts).strip()
        if text:
            chunks.append("AGENT:\n" + text)
        prose_parts.clear()

    for segment in segments:
        kind = segment.get("kind")
        data = segment.get("data") or {}
        if kind == "prose":
            turn = int(segment.get("turn") or 0)
            if prose_parts and turn != prose_turn:
                flush_prose()
            prose_turn = turn
            prose_parts.append(str(data.get("text") or ""))
            continue
        if prose_parts:
            flush_prose()
            prose_turn = None
        if kind == "user":
            stamp = str(data.get("stamp") or "")
            text = str(data.get("text") or "")
            chunks.append("YOU (%s):\n%s" % (stamp, text))
    if prose_parts:
        flush_prose()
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


def is_work_member(segment):
    """Return True when ``segment`` belongs in a hop-0 thought/tool work stretch.

    Lane thoughts (hop > 0) stay inside their lane. Tools at hop 0 are members.
    A ``work`` header segment is not itself a member row.
    """
    kind = str((segment or {}).get("kind") or "")
    data = (segment or {}).get("data") or {}
    if kind == "tool":
        return True
    if kind == "thought" and int(data.get("hop") or 0) == 0:
        return True
    return False


def work_row_from_segment(segment):
    """Return the summary row dict for one work-member segment."""
    data = (segment or {}).get("data") or {}
    kind = str((segment or {}).get("kind") or "tool")
    error = ""
    if kind == "tool" and data.get("ok") is False:
        error = str(data.get("summary") or data.get("detail") or "failed")
    return {"kind": "thought" if kind == "thought" else "tool", "error": error}


def work_group_summary(rows):
    """Return the one-line header for a run of hop-0 thoughts and tools.

    ``rows`` is a list of dicts with ``kind`` (``thought`` or ``tool``) and
    optionally ``error``. The line names the counts, then the error count, then
    the first error so a collapsed group does not hide a failure.

    Example::

        work_group_summary([
            {"kind": "thought"},
            {"kind": "tool"},
            {"kind": "tool", "error": "exit 1"},
        ])
        # '2 tool calls, 1 thought, 1 error exit 1'
    """
    tools = 0
    thoughts = 0
    errors = []
    for row in rows or []:
        kind = str((row or {}).get("kind") or "tool")
        if kind == "thought":
            thoughts += 1
        else:
            tools += 1
        error = str((row or {}).get("error") or "").strip()
        if error:
            errors.append(error)
    parts = []
    if tools:
        noun = "tool call" if tools == 1 else "tool calls"
        parts.append("%d %s" % (tools, noun))
    if thoughts:
        noun = "thought" if thoughts == 1 else "thoughts"
        parts.append("%d %s" % (thoughts, noun))
    if errors:
        noun = "error" if len(errors) == 1 else "errors"
        parts.append("%d %s" % (len(errors), noun))
    line = ", ".join(parts) if parts else "Work"
    if errors:
        line = "%s %s" % (line, errors[0])
    return line


def should_collapse_work(row_count):
    """Return True when a work stretch is long enough to fold to one summary row.

    A single thought or tool is already one line, so it stays as itself.
    Two or more rows collapse after the agent sends user-facing text.
    """
    return int(row_count or 0) >= 2


LEGACY_THINKING_LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def thinking_view_for(current, config):
    """Return the thinking view the chip, picker, and rail should show.

    When ``current`` carries ``thinking_effective``, the engine already resolved
    the certified level. A frozen generation that reports no such field gets
    the legacy view: the seven legacy names, the config's
    ``default_thinking_level``, and ``auto`` when that level is ``off`` and
    was never chosen, because nothing is sent and the model decides.

    Returns ``{"thinking", "levels", "reason", "certified", "legacy"}``.
    """
    current = current or {}
    config = config or {}
    if "thinking_effective" in current:
        return {
            "thinking": str(current.get("thinking_effective") or "NA"),
            "levels": list(current.get("thinking_levels") or []),
            "reason": str(current.get("thinking_reason") or ""),
            "certified": bool(current.get("certified")),
            "legacy": False,
        }
    level = str(config.get("default_thinking_level") or "off")
    if level == "off" and not config.get("thinking_explicit"):
        shown = "auto"
    elif level == "off":
        shown = "none"
    else:
        shown = level
    return {
        "thinking": shown,
        "levels": list(LEGACY_THINKING_LEVELS),
        "reason": "legacy",
        "certified": False,
        "legacy": True,
    }


def collapse_text(text, trigger=1500, view=1400):
    """Return ``(shown, collapsed)`` for a long chat message.

    Text of ``trigger`` characters or fewer is returned whole. Longer text is
    cut to ``view`` characters, preferring the last line break before the cut.
    If the cut leaves a Markdown code fence open, the shown text closes it.
    """
    raw = str(text or "")
    if len(raw) <= int(trigger or 0):
        return raw, False
    cut = raw[: max(int(view or 0), 0)]
    break_at = cut.rfind("\n")
    if break_at > 0:
        cut = cut[:break_at]
    if cut.count("```") % 2 == 1:
        cut = cut + "\n```"
    return cut, True


# Exact chip labels that open a window without a model turn. The matcher
# does not guess beyond these strings.
NEXT_STEP_PHRASES = {
    "Open Settings": ("settings", ""),
    "Open Routines": ("routines", ""),
    "Open the Routines dashboard": ("routines", ""),
    "Open Chat History": ("history", ""),
}

# App action ids a next-step chip may name. Anything else is treated as a
# normal chip that sends its label as the next message.
NEXT_STEP_ACTIONS = {
    "settings", "routines", "history", "review", "save-chat", "model",
    "mode", "thinking", "harness", "shortcuts", "help", "info", "logs", "theme",
}


def next_step_action(step):
    """Return ``(action, arg)`` when a next-step chip should run an app action.

    A dict step may carry ``action`` and optional ``arg``. A plain string
    matches only the exact phrases in ``NEXT_STEP_PHRASES``. Anything else
    returns ``("", "")`` so the chip still sends its label as a message.
    """
    phrases = NEXT_STEP_PHRASES
    valid = NEXT_STEP_ACTIONS
    if isinstance(step, dict):
        action = str(step.get("action") or "").strip()
        if action in valid:
            return action, str(step.get("arg") or "")
        label = str(step.get("label") or "")
        if label in phrases:
            return phrases[label]
        return "", ""
    label = str(step or "")
    if label in phrases:
        return phrases[label]
    return "", ""


def clone_group_label(count, running):
    """Return the parallel-group head text for ``count`` clone lanes.

    One lane still reports its count so a solo group that could not hide its
    head still reads as one clone.
    """
    n = int(count or 0)
    live = int(running or 0)
    noun = "clone" if n == 1 else "clones"
    if live:
        progress = "%d running" % live
    else:
        progress = "all done"
    return "Parallel . %d %s . %s" % (n, noun, progress)


def work_runs_from_segments(segments, turn_id):
    """Return consecutive hop-0 thought/tool runs for ``turn_id``.

    Each run is a list of member segments. A ``work`` header is skipped; any
    other kind closes the open run. Used by rebuild and by unit tests.
    """
    runs = []
    current = []
    tid = int(turn_id or 0)
    for segment in segments or []:
        if int(segment.get("turn") or 0) != tid:
            continue
        kind = str(segment.get("kind") or "")
        if kind == "work":
            continue
        if is_work_member(segment):
            current.append(segment)
            continue
        if current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs
