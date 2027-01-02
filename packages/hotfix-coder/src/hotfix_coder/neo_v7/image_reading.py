"""Clipboard screenshots and the one model call that reads them.

Neo V7 cannot receive image bytes through the terminal paste event. On an
empty paste, the app asks this module to save whatever image is on the OS
clipboard as a PNG. Ordinary text paste stays a text paste. A second call sends that PNG to the active
model and returns a text reading. The agent later sees the reading, not the
pixels: the harness submit path is still a string.

Nothing here imports Textual. ``run`` is injectable so a unit test can fake
the clipboard tool without touching the real pasteboard.
"""

import base64
import os
import subprocess
import sys

from hotfix_coder.neo_v7.attachments import sniff_kind
from hotfix_harness.llm_factory import (
    build_raw_llm,
    default_call_params,
    load_models_catalog,
    route_fields,
)


# Formats a vision route already accepts. Anything else is converted on macOS
# with ``sips`` and refused elsewhere.
_MODEL_READY = frozenset({"png", "jpeg", "gif", "webp"})

READ_PROMPT = (
    "Read this image for a coding agent. First transcribe every piece of visible "
    "text exactly, keeping line breaks, and put code and error text in a fenced "
    "block. If you cannot read a character, write [unreadable] and do not guess. "
    "Then, in two to four sentences, say what the screen shows, how it is laid "
    "out, and anything that is highlighted, circled, or visibly broken."
)


def clipboard_image_commands(platform, dest_png):
    """Return the argv lists that try to save a clipboard image as PNG.

    ``platform`` is a ``sys.platform`` string. The commands are tried in order
    by ``grab_clipboard_image``. macOS asks the pasteboard for PNG, which also
    converts the TIFF a screenshot leaves on the clipboard. Linux asks
    ``wl-paste`` and then ``xclip``. Windows asks PowerShell to save the
    clipboard image as PNG.

    Example::

        clipboard_image_commands("darwin", "/tmp/clip.png")  # doctest: +SKIP
    """
    dest = str(dest_png or "")
    system = str(platform or "")
    if system == "darwin":
        script = (
            "set png_data to (the clipboard as " + chr(0x00AB) + "class PNGf" + chr(0x00BB) + ")\n"
            "set fp to open for access POSIX file " + _applescript_quote(dest) + " with write permission\n"
            "set eof of fp to 0\n"
            "write png_data to fp\n"
            "close access fp"
        )
        return [["osascript", "-e", script]]
    if system.startswith("linux"):
        return [
            ["wl-paste", "--type", "image/png"],
            ["xclip", "-selection", "clipboard", "-t", "image/png", "-o"],
        ]
    if system == "win32":
        command = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$image = [System.Windows.Forms.Clipboard]::GetImage(); "
            "if ($image -eq $null) { exit 1 }; "
            "$image.Save(%s, [System.Drawing.Imaging.ImageFormat]::Png)"
            % _powershell_quote(dest)
        )
        return [["powershell", "-NoProfile", "-Command", command]]
    return []


def _applescript_quote(text):
    """Quote ``text`` as an AppleScript string literal."""
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _powershell_quote(text):
    """Quote ``text`` as a PowerShell single-quoted string."""
    return "'" + str(text).replace("'", "''") + "'"


def grab_clipboard_image(dest_png, timeout=4.0, run=None):
    """Save the clipboard image to ``dest_png``. Return True only for a real PNG.

    Each platform command is tried until one writes a non-empty file whose
    magic bytes are PNG. A missing tool, a timeout, or a clipboard that holds
    only text returns False. ``run`` defaults to ``subprocess.run`` and exists
    so a test can pretend the tool wrote the file.
    """
    dest = str(dest_png or "")
    if not dest:
        return False
    runner = run or subprocess.run
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    for argv in clipboard_image_commands(sys.platform, dest):
        if os.path.exists(dest):
            try:
                os.remove(dest)
            except OSError:
                pass
        try:
            result = runner(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        # wl-paste and xclip write the image on stdout. osascript and
        # PowerShell write the destination file themselves.
        stdout = getattr(result, "stdout", b"") or b""
        if stdout and not os.path.exists(dest):
            try:
                with open(dest, "wb") as handle:
                    handle.write(stdout)
            except OSError:
                continue
        if _is_png_file(dest):
            return True
    return False


def _is_png_file(path):
    """Return True when ``path`` is a non-empty file that starts with a PNG signature."""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) <= 0:
            return False
        with open(path, "rb") as handle:
            head = handle.read(16)
    except OSError:
        return False
    return sniff_kind(head) == "png"


def to_model_image(path, image_format, dest_dir, run=None):
    """Return a path the vision call can send, or None when conversion is impossible.

    PNG, JPEG, GIF, and WebP pass through unchanged. TIFF, BMP, and HEIC are
    converted to PNG with ``sips`` on macOS. On any other platform those
    formats return None so the app can refuse the chip with a toast.
    """
    source = str(path or "")
    kind = str(image_format or "")
    if kind in _MODEL_READY:
        return source
    if sys.platform != "darwin":
        return None
    folder = str(dest_dir or os.path.dirname(source) or ".")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, os.path.splitext(os.path.basename(source))[0] + ".model.png")
    runner = run or subprocess.run
    try:
        result = runner(
            ["sips", "-s", "format", "png", source, "--out", dest],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(result, "returncode", 1) != 0:
        return None
    if not os.path.isfile(dest) or os.path.getsize(dest) <= 0:
        return None
    return dest


def mime_for_format(image_format):
    """Return the image MIME type for a ``sniff_kind`` format name."""
    kind = str(image_format or "")
    if kind == "jpeg":
        return "image/jpeg"
    if kind == "png":
        return "image/png"
    if kind == "gif":
        return "image/gif"
    if kind == "webp":
        return "image/webp"
    return "image/png"


def pick_reading_level(current_model):
    """Choose the thinking level for the screenshot reading call.

    Prefer ``none`` so the reading stays short and cheap. Otherwise take the
    first of ``low``, ``medium``, ``high`` that the model lists, and finally
    the level the next turn would already send.
    """
    current = current_model if isinstance(current_model, dict) else {}
    levels = list(current.get("thinking_levels") or [])
    if "none" in levels:
        return "none"
    for level in ("low", "medium", "high"):
        if level in levels:
            return level
    return current.get("thinking_effective")


def read_image_with_model(
    image_path,
    mime,
    provider_id,
    model_id,
    thinking_level,
    home_dir=None,
    cwd=None,
    timeout=60.0,
    cancel=None,
):
    """Ask the active model to read one image and return ``{"ok", "text"}`` or a failure.

    The route is built the same way certification builds a wake call:
    ``load_models_catalog``, ``route_fields``, ``default_call_params``, and
    ``build_raw_llm``. The user message is one text part and one ``image_url``
    data URL. An empty reply is a failure. Any exception becomes
    ``{"ok": False, "reason": ...}`` with the reason clipped to 200 characters.
    """
    try:
        catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
        entry = catalog.get(provider_id) or {}
        route = route_fields(provider_id, entry, model_id, home_dir=home_dir)
        spec = {
            "provider": provider_id,
            "model": model_id,
            "base_url": str(route.get("base_url") or "").rstrip("/"),
            "api": route.get("api") or "openai-completions",
            "api_key": str(route.get("api_key") or ""),
            "compat": dict(route.get("compat") or {}),
            "max_tokens": 3000,
            "interactive_thinking": True,
            "sampling_params": {},
            "thinking": thinking_level,
            "thinking_effective": thinking_level,
        }
        with open(image_path, "rb") as handle:
            raw = handle.read()
        encoded = base64.b64encode(raw).decode("ascii")
        data_url = "data:%s;base64,%s" % (mime or "image/png", encoded)
        llm = build_raw_llm(spec, default_call_params(spec), timeout)
        message = llm.chat(
            [{
                "role": "user",
                "content": [
                    {"type": "text", "text": READ_PROMPT},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }],
            cancel=cancel,
        )
        text = _reply_text(message).strip()
        if not text:
            return {"ok": False, "reason": "the model returned an empty reading"}
        return {"ok": True, "text": text}
    except Exception as exc:
        return {"ok": False, "reason": str(exc)[:200]}


def _reply_text(message):
    """Return the assistant text from a chat message, flattening list content."""
    if not isinstance(message, dict):
        return str(message or "")
    content = message.get("content")
    if isinstance(content, str):
        return content
    parts = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
    return "".join(parts)
