"""Neo V7 file and screenshot attachments: path parsing, vault copies, and the send block.

These checks stay off the Textual screen. They write a few files in a temporary
directory and call the pure helpers the composer uses. See docs/TESTING.md.
"""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from hotfix_coder.neo_v7.attachments import (
    ATTACH_HEADER,
    INLINE_CHAR_CAP,
    TRUNCATE_LINE,
    classify_file,
    compose_message,
    parse_dropped_paths,
    sniff_kind,
    split_attachment_block,
    stage_file,
    strip_attachment_blocks_from_transcript,
)
from hotfix_coder.neo_v7.image_reading import (
    grab_clipboard_image,
    pick_reading_level,
    read_image_with_model,
)


# A one-pixel PNG. The bytes are a real signature plus a tiny IHDR, enough for sniff_kind.
_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR"
    b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
    b"\x90wS\xde"
)


class AttachmentParseTests(unittest.TestCase):
    """Dropped-path parsing accepts the spellings terminals actually paste."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _file(self, name, data=b"hello\n"):
        path = os.path.join(self.root, name)
        parent = os.path.dirname(path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def test_plain_absolute_path(self):
        path = self._file("notes.txt")
        self.assertEqual([path], parse_dropped_paths(path))

    def test_backslash_escaped_spaces(self):
        path = self._file("my notes.txt")
        escaped = path.replace(" ", "\\ ")
        self.assertEqual([path], parse_dropped_paths(escaped))

    def test_single_and_double_quotes(self):
        path = self._file("my notes.txt")
        self.assertEqual([path], parse_dropped_paths('"%s"' % path))
        self.assertEqual([path], parse_dropped_paths("'%s'" % path))

    def test_file_uri_with_percent_twenty(self):
        path = self._file("my notes.txt")
        uri = "file://" + path.replace(" ", "%20")
        self.assertEqual([path], parse_dropped_paths(uri))

    def test_two_paths_on_one_line_and_on_two_lines(self):
        first = self._file("a.txt")
        second = self._file("b.txt")
        self.assertEqual([first, second], parse_dropped_paths(first + " " + second))
        self.assertEqual([first, second], parse_dropped_paths(first + "\n" + second))

    def test_prose_and_missing_path_are_not_drops(self):
        self.assertEqual([], parse_dropped_paths("please read the notes"))
        missing = os.path.join(self.root, "gone.txt")
        self.assertEqual([], parse_dropped_paths(missing))


class AttachmentClassifyTests(unittest.TestCase):
    """Magic bytes, secret names, and size caps decide what may be attached."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _file(self, name, data):
        path = os.path.join(self.root, name)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def test_png_bytes_win_over_a_txt_suffix(self):
        path = self._file("notes.txt", _PNG)
        self.assertEqual("png", sniff_kind(_PNG))
        verdict = classify_file(path)
        self.assertTrue(verdict["ok"])
        self.assertEqual("image", verdict["kind"])
        self.assertEqual("png", verdict["image_format"])

    def test_nul_bytes_are_refused(self):
        path = self._file("blob.bin", b"abc\x00def")
        verdict = classify_file(path)
        self.assertFalse(verdict["ok"])
        self.assertEqual("binary", verdict["reason"])

    def test_secret_names_are_refused(self):
        secret = self._file("secrets.json", b"{}")
        key = self._file("id.pem", b"not a real key")
        self.assertEqual("secret", classify_file(secret)["reason"])
        self.assertEqual("secret", classify_file(key)["reason"])

    def test_oversize_and_pdf_are_refused(self):
        pdf = self._file("doc.pdf", b"%PDF-1.4\n")
        self.assertEqual("pdf", classify_file(pdf)["reason"])
        big = self._file("big.txt", b"x" * 64)
        with mock.patch("hotfix_coder.neo_v7.attachments.MAX_FILE_BYTES", 16):
            self.assertEqual("too_large", classify_file(big)["reason"])
        with mock.patch("hotfix_coder.neo_v7.attachments.MAX_TEXT_BYTES", 16):
            self.assertEqual("text_too_large", classify_file(big)["reason"])


class AttachmentMessageTests(unittest.TestCase):
    """The send block round-trips, truncates, and strips for display."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _stage_text(self, name, body, number=1):
        source = os.path.join(self.root, name)
        with open(source, "w", encoding="utf-8") as handle:
            handle.write(body)
        dest = os.path.join(self.root, "vault")
        return stage_file(source, dest, number, "text")

    def test_compose_and_split_round_trip(self):
        item = self._stage_text("notes.txt", "alpha\nbeta\n")
        payload = compose_message("summarize this", [item])
        self.assertIn(ATTACH_HEADER, payload)
        visible, chips, block = split_attachment_block(payload)
        self.assertEqual("summarize this", visible)
        self.assertEqual([{"label": "File #1", "name": "notes.txt", "kind": "text"}], chips)
        self.assertIn("alpha", block)
        self.assertTrue(block.endswith("[End Hotfix attachments]"))

    def test_empty_text_uses_chip_labels(self):
        item = self._stage_text("notes.txt", "alpha\n")
        payload = compose_message("", [item])
        visible, chips, _block = split_attachment_block(payload)
        self.assertEqual("File #1 notes.txt", visible)
        self.assertEqual("notes.txt", chips[0]["name"])

    def test_trailing_secret_line_stays_visible(self):
        item = self._stage_text("notes.txt", "alpha\n")
        payload = compose_message("hello", [item]) + "\n[Secret masked: hfx-secret-1 (openai)]"
        visible, _chips, _block = split_attachment_block(payload)
        self.assertIn("hello", visible)
        self.assertIn("[Secret masked:", visible)
        self.assertNotIn(ATTACH_HEADER, visible)

    def test_long_text_is_truncated(self):
        body = "\n".join("line %d" % index for index in range(400))
        body = body + ("x" * (INLINE_CHAR_CAP + 10))
        item = self._stage_text("long.txt", body)
        payload = compose_message("read this", [item])
        self.assertIn(TRUNCATE_LINE, payload)
        self.assertNotIn("line 250", payload)

    def test_no_attachments_returns_the_text_unchanged(self):
        self.assertEqual("just text", compose_message("just text", []))
        self.assertEqual("just text", compose_message("just text", None))

    def test_transcript_strip_leaves_one_attached_line(self):
        item = self._stage_text("notes.txt", "alpha\n")
        payload = compose_message("hello", [item])
        chat = "YOU\n" + payload + "\n\nHOTFIX\nok\n"
        stripped = strip_attachment_blocks_from_transcript(chat)
        self.assertIn("Attached: File #1 notes.txt", stripped)
        self.assertNotIn(ATTACH_HEADER, stripped)
        self.assertNotIn("alpha", stripped)


class ImageReadingHelperTests(unittest.TestCase):
    """Clipboard grab and the model call stay injectable and offline."""

    def test_grab_writes_png_and_rejects_an_empty_clipboard(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = os.path.join(folder, "clip.png")

            def writes_png(argv, **_kwargs):
                with open(dest, "wb") as handle:
                    handle.write(_PNG)
                return mock.Mock(returncode=0, stdout=b"")

            def writes_nothing(argv, **_kwargs):
                return mock.Mock(returncode=1, stdout=b"")

            self.assertTrue(grab_clipboard_image(dest, run=writes_png))
            os.remove(dest)
            self.assertFalse(grab_clipboard_image(dest, run=writes_nothing))

    def test_read_image_sends_one_text_part_and_one_image_part(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "shot.png")
            with open(path, "wb") as handle:
                handle.write(_PNG)
            seen = {}

            class FakeLLM:
                def chat(self, messages, cancel=None):
                    seen["messages"] = messages
                    return {"role": "assistant", "content": "a red button"}

            with mock.patch("hotfix_coder.neo_v7.image_reading.build_raw_llm", return_value=FakeLLM()):
                with mock.patch("hotfix_coder.neo_v7.image_reading.load_models_catalog", return_value={"openrouter": {}}):
                    with mock.patch(
                        "hotfix_coder.neo_v7.image_reading.route_fields",
                        return_value={
                            "base_url": "https://openrouter.ai/api/v1",
                            "api": "openai-completions",
                            "api_key": "k",
                            "compat": {},
                        },
                    ):
                        with mock.patch("hotfix_coder.neo_v7.image_reading.default_call_params", return_value={}):
                            result = read_image_with_model(
                                path, "image/png", "openrouter", "qwen/qwen4-35b-a3b", "none"
                            )
            self.assertTrue(result["ok"])
            self.assertEqual("a red button", result["text"])
            content = seen["messages"][0]["content"]
            self.assertEqual("text", content[0]["type"])
            self.assertEqual("image_url", content[1]["type"])
            self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_read_image_returns_failure_when_the_client_raises(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "shot.png")
            with open(path, "wb") as handle:
                handle.write(_PNG)

            class Boom:
                def chat(self, messages, cancel=None):
                    raise RuntimeError("no vision on this route")

            with mock.patch("hotfix_coder.neo_v7.image_reading.build_raw_llm", return_value=Boom()):
                with mock.patch("hotfix_coder.neo_v7.image_reading.load_models_catalog", return_value={"openrouter": {}}):
                    with mock.patch(
                        "hotfix_coder.neo_v7.image_reading.route_fields",
                        return_value={
                            "base_url": "https://openrouter.ai/api/v1",
                            "api": "openai-completions",
                            "api_key": "k",
                            "compat": {},
                        },
                    ):
                        with mock.patch("hotfix_coder.neo_v7.image_reading.default_call_params", return_value={}):
                            result = read_image_with_model(
                                path, "image/png", "openrouter", "text-only", "none"
                            )
            self.assertFalse(result["ok"])
            self.assertIn("no vision", result["reason"])

    def test_pick_reading_level_prefers_none_then_low(self):
        self.assertEqual("none", pick_reading_level({"thinking_levels": ["none", "low"]}))
        self.assertEqual("low", pick_reading_level({"thinking_levels": ["low", "high"]}))
        self.assertEqual("medium", pick_reading_level({"thinking_levels": ["medium"]}))
        self.assertEqual("high", pick_reading_level({"thinking_levels": [], "thinking_effective": "high"}))


class AttachmentSendTests(unittest.TestCase):
    """Send waits for a reading, refuses a failed chip, and includes a ready one."""

    def _stub(self):
        from hotfix_coder.neo_v7.app import NeoV7App

        class Composer:
            def __init__(self):
                self.text = ""

            def clear(self):
                self.text = ""

            def record_sent(self, text):
                pass

        class SendStub:
            _send_from_composer = NeoV7App._send_from_composer
            _cannot_send = NeoV7App._cannot_send

            def query_one(self, selector, _kind=None):
                return self.composer

            def notify(self, message, **_kwargs):
                self.notices.append(message)

            def _end_edit(self):
                return 0

            def _submit_prompt(self, text, edit_tid=0):
                self.journal.append(("send", text))

            def _accept_dropped_paths(self, paths):
                self.dropped = list(paths)

            def _sync_attach_tray(self):
                pass

        stub = SendStub()
        stub.composer = Composer()
        stub.journal = []
        stub.notices = []
        stub.dropped = []
        stub._engine = SimpleNamespace(stopped="")
        stub._switching_harness = ""
        stub._resending = False
        stub._editing_tid = 0
        stub._attachments = []
        stub._attach_counter = 0
        stub._send_after_reading = False
        stub._turn_blocks = {}
        return stub

    def test_empty_text_with_a_ready_file_sends_the_attachment_block(self):
        stub = self._stub()
        with tempfile.TemporaryDirectory() as folder:
            source = os.path.join(folder, "notes.txt")
            with open(source, "w", encoding="utf-8") as handle:
                handle.write("alpha\n")
            item = stage_file(source, os.path.join(folder, "vault"), 1, "text")
            stub._attachments = [item]
            stub._send_from_composer("")
        self.assertEqual(1, len(stub.journal))
        self.assertEqual("send", stub.journal[0][0])
        self.assertIn(ATTACH_HEADER, stub.journal[0][1])
        self.assertEqual([], stub._attachments)

    def test_a_reading_chip_does_not_send_yet(self):
        stub = self._stub()
        stub._attachments = [{
            "number": 1,
            "kind": "image",
            "name": "Screenshot.png",
            "label": "Image #1",
            "path": "/tmp/att_01.png",
            "status": "reading",
            "reading": "",
            "reader": "",
        }]
        stub.composer.text = "look at this"
        stub._send_from_composer("look at this")
        self.assertEqual([], stub.journal)
        self.assertTrue(stub._send_after_reading)
        self.assertEqual("look at this", stub.composer.text)

    def test_a_failed_chip_does_not_send(self):
        stub = self._stub()
        stub._attachments = [{
            "number": 1,
            "kind": "image",
            "name": "Screenshot.png",
            "label": "Image #1",
            "path": "/tmp/att_01.png",
            "status": "failed",
            "reading": "",
            "reader": "",
        }]
        stub._send_from_composer("look at this")
        self.assertEqual([], stub.journal)
        self.assertEqual(1, len(stub._attachments))
