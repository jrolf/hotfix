"""File and screenshot attachments for the Neo V7 composer.

A person drops a file, pastes a path, or stages a clipboard screenshot. This
module turns that into a small record, copies the bytes into a folder beside
the session, and later folds the staged records into the one string the
harness already accepts. Nothing here imports Textual, starts a subprocess,
or talks to a model. The composer and the app own those steps.

The sent string is the person's text, a blank line, then one delimited block.
The block sits at the end so a session title and a history row still use the
person's first line. Display code calls ``split_attachment_block`` and shows
only the text in front of the block.

Example::

    record = stage_file("/tmp/notes.txt", "/tmp/chat.attachments", 1, "text")
    payload = compose_message("summarize this", [record])
    visible, chips, block = split_attachment_block(payload)
"""

import os
import shutil
from urllib.parse import unquote, urlparse

from hotfix_harness.conversation import store


# How many chips one draft may hold. A ninth drop is refused with a toast.
MAX_ATTACHMENTS = 8
# Hard ceiling for any one dropped file, image or text.
MAX_FILE_BYTES = 20 * 1024 * 1024
# Text larger than this is refused rather than inlined or truncated.
MAX_TEXT_BYTES = 2 * 1024 * 1024
# One text file longer than this is inlined only in part.
INLINE_CHAR_CAP = 24000
# Once the inlined text of one turn passes this, later files are truncated too.
TURN_CHAR_CAP = 48000
# How many leading lines stay when a file is truncated.
TRUNCATE_KEEP_LINES = 200

ATTACH_HEADER = "[Hotfix attachments]"
ATTACH_FOOTER = "[End Hotfix attachments]"
TRUNCATE_LINE = "[Truncated. Read the rest with read_slice at the saved path above.]"
IMAGE_READING_NOTE = (
    "This is a machine reading of the image. The person has not checked it. "
    "If a detail matters and looks wrong, ask."
)

# Copied from the harness path jail. These names are never attached, even when
# the person drops the file on purpose: the contents would otherwise be inlined
# into the chat.
REFUSED_BASENAMES = frozenset({
    "secrets.json",
    ".env",
    ".env.local",
    ".env.production",
    "id_rsa",
    "id_ed25519",
})
REFUSED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")

# Suffix written on the vault copy, keyed by the format ``sniff_kind`` returns.
IMAGE_SUFFIX_BY_KIND = {
    "png": ".png",
    "jpeg": ".jpg",
    "gif": ".gif",
    "webp": ".webp",
    "tiff": ".tiff",
    "bmp": ".bmp",
    "heic": ".heic",
}

# Brands that sit in an ISO BMFF ``ftyp`` box and mean a HEIC/HEIF still.
_HEIC_BRANDS = frozenset({
    b"heic",
    b"heix",
    b"heif",
    b"mif1",
    b"msf1",
    b"heim",
    b"heis",
})


def parse_dropped_paths(text):
    """Return absolute existing file paths found in ``text``, or ``[]``.

    Terminals deliver a drag as pasted text. The spelling depends on the
    terminal: backslash-escaped spaces, single or double quotes, a ``file://``
    URI, a leading ``~``, or a Windows drive path. Tokens may be separated by
    spaces or by newlines. The paste counts as a drop only when every token is
    an absolute path to a file that exists right now. Ordinary prose, a
    relative path, and a path that is gone all return ``[]`` so the composer
    can paste them as text.

    Example::

        parse_dropped_paths("/tmp/notes.txt")  # doctest: +SKIP
    """
    raw = str(text or "")
    if not raw.strip():
        return []
    tokens = _drop_tokens(raw)
    if not tokens:
        return []
    paths = []
    for token in tokens:
        path = _normalize_drop_token(token)
        if not path or not os.path.isabs(path) or not os.path.isfile(path):
            return []
        paths.append(path)
    return paths


def _drop_tokens(text):
    """Split a pasted drop into raw tokens, honoring quotes and backslash escapes.

    A hand loop is used instead of ``shlex`` because POSIX ``shlex`` treats a
    Windows backslash as an escape and would eat the separators in
    ``C:\\Users\\me\\shot.png``.
    """
    tokens = []
    index = 0
    length = len(text)
    while index < length:
        while index < length and text[index] in " \t\r\n":
            index += 1
        if index >= length:
            break
        char = text[index]
        if char in ("'", '"'):
            index += 1
            start = index
            while index < length and text[index] != char:
                index += 1
            tokens.append(text[start:index])
            if index < length:
                index += 1
            continue
        chars = []
        while index < length and text[index] not in " \t\r\n":
            if text[index] == "\\" and index + 1 < length and text[index + 1] in " \t":
                # A terminal escapes a space in a dropped path. Other backslashes
                # stay, so a Windows path keeps its separators.
                chars.append(text[index + 1])
                index += 2
                continue
            chars.append(text[index])
            index += 1
        tokens.append("".join(chars))
    return tokens


def _normalize_drop_token(token):
    """Turn one drop token into a filesystem path, or ``""`` when it is not one."""
    text = str(token or "").strip()
    if not text:
        return ""
    if text.lower().startswith("file:"):
        parsed = urlparse(text)
        path = unquote(parsed.path or "")
        # file://localhost/tmp/a and file:///tmp/a both land here. A Windows
        # URI is file:///C:/example/a.txt, and the leading slash is not part
        # of the path.
        if os.name == "nt" and len(path) >= 3 and path[0] == "/" and path[2] == ":":
            path = path[1:]
        text = path
    text = os.path.expanduser(text)
    if not text:
        return ""
    return os.path.abspath(text)


def sniff_kind(head_bytes):
    """Return an image or PDF format name from the first bytes, or ``""``.

    Magic bytes beat the filename. A PNG saved as ``notes.txt`` is still a PNG.
    ``head_bytes`` may be shorter than 16 bytes; a short read simply fails to
    match the longer signatures.

    Example::

        sniff_kind(b"\\x89PNG\\r\\n\\x1a\\n")
        'png'
    """
    data = bytes(head_bytes or b"")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "gif"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"II*\x00") or data.startswith(b"MM\x00*"):
        return "tiff"
    if data.startswith(b"BM"):
        return "bmp"
    if data.startswith(b"%PDF"):
        return "pdf"
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in _HEIC_BRANDS:
        return "heic"
    return ""


def classify_file(path):
    """Decide whether ``path`` can be attached, and whether it is text or an image.

    Returns ``{"ok", "kind", "image_format", "reason"}``. ``kind`` is ``"image"``
    or ``"text"`` when ``ok`` is true, otherwise ``""``. ``reason`` is a short
    English key the app turns into a toast: ``missing``, ``secret``, ``too_large``,
    ``pdf``, ``binary``, ``text_too_large``, or ``not_text``.

    Refusals, in order: the path is not a file; the basename or suffix is on the
    secret list; the file is over ``MAX_FILE_BYTES``; the bytes are a PDF; a
    non-image contains a NUL in the first 8192 bytes; a non-image is over
    ``MAX_TEXT_BYTES``; a non-image is not UTF-8 (UTF-16 is accepted only when
    a BOM is present).
    """
    result = {"ok": False, "kind": "", "image_format": "", "reason": "missing"}
    target = str(path or "")
    if not target or not os.path.isfile(target):
        return result
    base = os.path.basename(target)
    lowered = base.lower()
    if lowered in REFUSED_BASENAMES or lowered.startswith(".env."):
        result["reason"] = "secret"
        return result
    if lowered.endswith(REFUSED_SUFFIXES):
        result["reason"] = "secret"
        return result
    try:
        size = os.path.getsize(target)
    except OSError:
        return result
    if size > MAX_FILE_BYTES:
        result["reason"] = "too_large"
        return result
    try:
        with open(target, "rb") as handle:
            head = handle.read(8192)
    except OSError:
        return result
    image_format = sniff_kind(head[:16])
    if image_format == "pdf":
        result["reason"] = "pdf"
        return result
    if image_format:
        result["ok"] = True
        result["kind"] = "image"
        result["image_format"] = image_format
        result["reason"] = ""
        return result
    if b"\x00" in head:
        result["reason"] = "binary"
        return result
    if size > MAX_TEXT_BYTES:
        result["reason"] = "text_too_large"
        return result
    try:
        _decode_text_bytes(head if size <= len(head) else _read_all_bytes(target))
    except (OSError, UnicodeError):
        result["reason"] = "not_text"
        return result
    result["ok"] = True
    result["kind"] = "text"
    result["reason"] = ""
    return result


def _read_all_bytes(path):
    """Return the full contents of ``path`` as bytes."""
    with open(path, "rb") as handle:
        return handle.read()


def _decode_text_bytes(data):
    """Decode attachment bytes as text.

    UTF-8 is the default, and a UTF-8 BOM is stripped. UTF-16 is tried only
    when the bytes start with a UTF-16 BOM, so a random binary file is not
    misread as text.
    """
    raw = bytes(data or b"")
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def attachments_dir(sessions_dir, cwd, session_id):
    """Return the folder that holds one session's attachment copies.

    The folder sits beside the session record:
    ``<sessions>/<workspace-key>/<session-id>.attachments``. An empty session
    id uses ``unsaved`` so a drop before the first save still has a home.

    Example::

        attachments_dir("/tmp/sessions", "/tmp/proj", "abc")  # doctest: +SKIP
    """
    safe_id = os.path.basename(str(session_id or "unsaved")) or "unsaved"
    folder = os.path.join(str(sessions_dir or ""), store.workspace_key(cwd or "."))
    return os.path.join(folder, "%s.attachments" % safe_id)


def stage_file(source_path, dest_dir, number, kind, name=None):
    """Copy ``source_path`` into ``dest_dir`` and return the attachment record.

    The vault name is ``att_NN`` plus the source suffix, so two drops of the
    same basename do not overwrite each other. ``kind`` is ``"text"`` or
    ``"image"``. Text starts ``ready``. An image starts ``reading`` because the
    app still has to ask the model what the picture says. ``name`` defaults to
    the source basename.

    The returned dict is the record the tray, the send path, and the tests share:
    ``number``, ``kind``, ``name``, ``label``, ``path``, ``chars``, ``status``,
    ``reading``, ``reader``.
    """
    source = str(source_path or "")
    folder = str(dest_dir or "")
    os.makedirs(folder, exist_ok=True)
    display_name = str(name or os.path.basename(source) or "attachment")
    suffix = os.path.splitext(display_name)[1] or os.path.splitext(source)[1]
    if kind == "image" and not suffix:
        suffix = ".png"
    dest_name = "att_%02d%s" % (int(number), suffix)
    dest_path = os.path.join(folder, dest_name)
    shutil.copyfile(source, dest_path)
    chars = 0
    status = "reading"
    if kind == "text":
        chars = len(read_text_attachment(dest_path))
        status = "ready"
    label_kind = "Image" if kind == "image" else "File"
    return {
        "number": int(number),
        "kind": kind,
        "name": display_name,
        "label": "%s #%d" % (label_kind, int(number)),
        "path": dest_path,
        "chars": chars,
        "status": status,
        "reading": "",
        "reader": "",
    }


def read_text_attachment(path):
    """Return the decoded text of a staged text attachment."""
    return _decode_text_bytes(_read_all_bytes(path))


def compose_message(text, attachments):
    """Return the string ``engine.submit`` should receive for this draft.

    With no attachments the person's text is returned unchanged. Otherwise the
    text (or the chip labels, when the person sent only attachments) is followed
    by one block that carries each file's contents or each image's reading.
    A text file over ``INLINE_CHAR_CAP``, or one that would push the turn past
    ``TURN_CHAR_CAP``, contributes its first ``TRUNCATE_KEEP_LINES`` lines and
    the truncation line. The saved path stays in the header so the agent can
    read the rest with ``read_slice``.
    """
    items = list(attachments or [])
    if not items:
        return text
    person = str(text or "").strip()
    if not person:
        labels = []
        for item in items:
            labels.append("%s %s" % (item.get("label") or "", item.get("name") or ""))
        person = ", ".join(part.strip() for part in labels if part.strip())
    lines = [
        person,
        "",
        ATTACH_HEADER,
        "The person attached %d items to this message. Their contents follow." % len(items),
    ]
    used = 0
    for item in items:
        label = str(item.get("label") or "")
        name = str(item.get("name") or "")
        path = str(item.get("path") or "")
        kind = str(item.get("kind") or "")
        if kind == "image":
            reader = str(item.get("reader") or "the active model")
            lines.append(
                "--- [%s] %s (image, machine reading by %s) saved at %s ---"
                % (label, name, reader, path)
            )
            lines.append(IMAGE_READING_NOTE)
            lines.append(str(item.get("reading") or "").rstrip())
            lines.append("--- end [%s] ---" % label)
            continue
        body = read_text_attachment(path) if path and os.path.isfile(path) else ""
        chars = len(body)
        lines.append(
            "--- [%s] %s (text, %d chars) saved at %s ---" % (label, name, chars, path)
        )
        clipped, used = _inline_text(body, used)
        lines.append(clipped)
        lines.append("--- end [%s] ---" % label)
    lines.append(ATTACH_FOOTER)
    return "\n".join(lines)


def _inline_text(body, used):
    """Return ``(inlined_text, new_used_count)`` for one text attachment."""
    text = str(body or "")
    over_file = len(text) > INLINE_CHAR_CAP
    over_turn = used + len(text) > TURN_CHAR_CAP
    if not over_file and not over_turn:
        return text, used + len(text)
    kept = text.splitlines()[:TRUNCATE_KEEP_LINES]
    clipped = "\n".join(kept)
    if clipped:
        clipped = clipped + "\n" + TRUNCATE_LINE
    else:
        clipped = TRUNCATE_LINE
    return clipped, used + len(clipped)


def split_attachment_block(text):
    """Split a stored user message into visible text, chips, and the raw block.

    Returns ``(visible_text, chips, block)``. ``chips`` is a list of
    ``{"label", "name", "kind"}`` parsed from the ``--- [Kind #N] name (``
    header lines. When the header or the footer is missing, the whole string
    is visible text and the other two values are empty.

    The header is found with ``find`` and the footer with ``rfind``. Text after
    the footer is kept on the visible side, because the engine may append a
    ``[Secret masked: ...]`` line there and the person should still see it.
    """
    raw = str(text or "")
    start = raw.find(ATTACH_HEADER)
    end = raw.rfind(ATTACH_FOOTER)
    if start < 0 or end < 0 or end < start:
        return raw, [], ""
    before = raw[:start].rstrip()
    footer_end = end + len(ATTACH_FOOTER)
    block = raw[start:footer_end]
    after = raw[footer_end:]
    visible = before
    if after.strip():
        visible = (before + "\n" + after.strip()).strip()
    return visible, _chips_from_block(block), block


def _chips_from_block(block):
    """Return chip dicts parsed from the header lines of one attachment block."""
    chips = []
    for line in str(block or "").splitlines():
        chip = _chip_from_header(line)
        if chip is not None:
            chips.append(chip)
    return chips


def _chip_from_header(line):
    """Parse ``--- [File #1] notes.txt (`` into a chip dict, or return None."""
    text = str(line or "")
    if not text.startswith("--- [") or "] " not in text:
        return None
    close = text.find("] ")
    label = text[5:close]
    rest = text[close + 2:]
    marker = " ("
    cut = rest.find(marker)
    if cut < 0:
        return None
    name = rest[:cut]
    kind = "image" if label.startswith("Image #") else "text"
    if not label or not name:
        return None
    return {"label": label, "name": name, "kind": kind}


def strip_attachment_blocks_from_transcript(markdown):
    """Replace each attachment block in a whole-chat export with one ``Attached:`` line.

    Copy and Save use this after the environment notice has already been
    stripped, so the exported chat names the files without repeating their
    contents.
    """
    raw = str(markdown or "")
    if ATTACH_HEADER not in raw:
        return raw
    pieces = []
    cursor = 0
    while True:
        start = raw.find(ATTACH_HEADER, cursor)
        if start < 0:
            pieces.append(raw[cursor:])
            break
        end = raw.find(ATTACH_FOOTER, start)
        if end < 0:
            pieces.append(raw[cursor:])
            break
        pieces.append(raw[cursor:start])
        block = raw[start:end + len(ATTACH_FOOTER)]
        chips = _chips_from_block(block)
        labels = []
        for chip in chips:
            labels.append("%s %s" % (chip["label"], chip["name"]))
        summary = "Attached: " + ", ".join(labels) if labels else "Attached:"
        pieces.append(summary)
        cursor = end + len(ATTACH_FOOTER)
        # The block was preceded by a blank line in the stored message. Leave
        # the newline that already sits in ``pieces`` and drop one extra blank
        # line the replacement would otherwise double.
        if pieces[-2].endswith("\n\n"):
            pieces[-2] = pieces[-2][:-1]
    return "".join(pieces)


def short_attachment_name(name, limit=24):
    """Middle-truncate ``name`` to ``limit`` characters, keeping the extension.

    The tray is one row tall, so a long basename has to shrink. Keeping the
    extension means ``Screenshot 2027-01-01.png`` still reads as a PNG.
    """
    text = str(name or "")
    width = int(limit or 24)
    if len(text) <= width:
        return text
    stem, ext = os.path.splitext(text)
    # Leave room for the ellipsis and the extension.
    keep = width - len(ext) - 3
    if keep < 4:
        return text[: max(1, width - 3)] + "..."
    head = max(1, keep // 2)
    tail = max(1, keep - head)
    return stem[:head] + "..." + stem[-tail:] + ext
