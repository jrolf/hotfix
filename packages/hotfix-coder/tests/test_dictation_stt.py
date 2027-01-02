"""Dictation speech client: multipart, provider contracts, failures, and import bounds."""

import ast
import json
import os
import tempfile
import unittest

import numpy

from hotfix_coder.dictation import audio
from hotfix_coder.dictation import stt


class FakeResponse:
    """One canned HTTP response."""

    def __init__(self, status, body):
        self.status = status
        self._body = body if isinstance(body, bytes) else str(body).encode("utf-8")

    def read(self):
        return self._body


class FakeConnection:
    """Record requests and return queued responses. A raise_on flag simulates a stale socket."""

    def __init__(self, responses=None, raise_on=None):
        self.responses = list(responses or [])
        self.raise_on = raise_on
        self.calls = []
        self.closed = False
        self.requests_seen = 0

    def request(self, method, path, body=None, headers=None):
        self.requests_seen += 1
        if self.raise_on and self.requests_seen >= self.raise_on:
            raise OSError("stale connection")
        self.calls.append(
            {"method": method, "path": path, "body": body, "headers": dict(headers or {})}
        )

    def getresponse(self):
        if not self.responses:
            return FakeResponse(500, b'{"error":"empty"}')
        status, body = self.responses.pop(0)
        return FakeResponse(status, body)

    def close(self):
        self.closed = True

    def connect(self):
        return None


def tone_samples(seconds=0.3):
    """Return a short 16 kHz tone."""
    count = int(seconds * 16000)
    times = numpy.arange(count, dtype=numpy.float32) / 16000.0
    return (0.3 * numpy.sin(2.0 * numpy.pi * 440.0 * times)).astype(numpy.float32)


class DictationSttTests(unittest.TestCase):
    def test_multipart_contains_every_field_and_the_file(self):
        """The multipart body names every field and carries the file bytes."""
        body, content_type = stt.encode_multipart(
            [("model", "elevenlabs/scribe-v3"), ("keyterms[]", "pytest")],
            "dictation.flac",
            "audio/flac",
            b"FLACDATA",
        )
        self.assertIn("multipart/form-data; boundary=", content_type)
        self.assertIn(b'name="model"', body)
        self.assertIn(b"elevenlabs/scribe-v3", body)
        self.assertIn(b'name="keyterms[]"', body)
        self.assertIn(b"pytest", body)
        self.assertIn(b'filename="dictation.flac"', body)
        self.assertIn(b"FLACDATA", body)

    def test_openrouter_request_shape(self):
        """OpenRouter posts multipart to /api/v1/audio/transcriptions with a Bearer key."""
        request = stt.build_request(
            "openrouter",
            "elevenlabs/scribe-v3",
            "or-key",
            b"abc",
            "audio/flac",
            "dictation.flac",
            "en",
            ["Hotfix"],
        )
        self.assertEqual(request["host"], "openrouter.ai")
        self.assertEqual(request["method"], "POST")
        self.assertEqual(request["path"], "/api/v1/audio/transcriptions")
        self.assertEqual(request["headers"]["Authorization"], "Bearer or-key")
        self.assertIn(b"elevenlabs/scribe-v3", request["body"])
        self.assertIn(b'name="language"', request["body"])
        self.assertIn(b'name="keyterms[]"', request["body"])
        self.assertIn(b"Hotfix", request["body"])

    def test_elevenlabs_request_shape(self):
        """ElevenLabs posts multipart to /v1/speech-to-text with xi-api-key."""
        request = stt.build_request(
            "elevenlabs",
            "scribe_v3",
            "el-key",
            b"abc",
            "audio/flac",
            "dictation.flac",
            "en",
            ["JSON"],
        )
        self.assertEqual(request["host"], "api.elevenlabs.io")
        self.assertEqual(request["path"], "/v1/speech-to-text")
        self.assertEqual(request["headers"]["xi-api-key"], "el-key")
        self.assertIn(b'name="model_id"', request["body"])
        self.assertIn(b"scribe_v3", request["body"])
        self.assertIn(b'name="tag_audio_events"', request["body"])
        self.assertIn(b'name="diarize"', request["body"])
        self.assertIn(b'name="timestamps_granularity"', request["body"])
        self.assertIn(b'name="language_code"', request["body"])
        self.assertIn(b'name="keyterms"', request["body"])

    def test_deepgram_request_shape(self):
        """Deepgram posts raw audio to /v1/listen with model, smart_format, and keyterm query."""
        request = stt.build_request(
            "deepgram",
            "nova-3",
            "dg-key",
            b"flac-bytes",
            "audio/flac",
            "dictation.flac",
            "en",
            ["regex"],
        )
        self.assertEqual(request["host"], "api.deepgram.com")
        self.assertTrue(request["path"].startswith("/v1/listen?"))
        self.assertIn("model=nova-3", request["path"])
        self.assertIn("smart_format=true", request["path"])
        self.assertIn("language=en", request["path"])
        self.assertIn("keyterm=regex", request["path"])
        spaced = stt.build_request(
            "deepgram",
            "nova-3",
            "dg-key",
            b"flac-bytes",
            "audio/flac",
            "dictation.flac",
            "en",
            ["feature/composer dictation"],
        )
        self.assertIn("keyterm=feature%2Fcomposer%20dictation", spaced["path"])
        self.assertEqual(request["headers"]["Authorization"], "Token dg-key")
        self.assertEqual(request["headers"]["Content-Type"], "audio/flac")
        self.assertEqual(request["body"], b"flac-bytes")

    def test_each_response_shape_parses(self):
        """OpenRouter and ElevenLabs read text. Deepgram reads the first alternative."""
        self.assertEqual(
            stt.parse_transcript("openrouter", 200, b'{"text":"hello"}'),
            "hello",
        )
        self.assertEqual(
            stt.parse_transcript("elevenlabs", 200, b'{"text":"world"}'),
            "world",
        )
        deepgram = {
            "results": {"channels": [{"alternatives": [{"transcript": "nova"}]}]}
        }
        self.assertEqual(
            stt.parse_transcript("deepgram", 200, json.dumps(deepgram).encode("utf-8")),
            "nova",
        )

    def test_status_maps_to_kind(self):
        """Auth, credits, rate, format, and server statuses map to their kinds."""
        self.assertEqual(stt.classify_failure(401, b"", ""), "auth")
        self.assertEqual(stt.classify_failure(402, b"", ""), "credits")
        self.assertEqual(stt.classify_failure(429, b"", ""), "rate")
        self.assertEqual(stt.classify_failure(415, b"", ""), "format")
        self.assertEqual(stt.classify_failure(503, b"", ""), "server")
        self.assertEqual(stt.classify_failure(0, b"", OSError("timed out")), "network")

    def test_format_failure_retries_as_wav(self):
        """A FLAC format rejection is sent once more as WAV."""
        first = FakeConnection(responses=[(415, b'{"error":"unsupported format"}')])
        second = FakeConnection(responses=[(200, b'{"text":"retried"}')])
        opened = [first, second]

        def connect(provider_id):
            return opened.pop(0)

        config = {
            "enabled": True,
            "provider": "openrouter",
            "model": "elevenlabs/scribe-v3",
            "language": "",
        }
        result = stt.transcribe(config, "k", tone_samples(), connect=connect)
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "retried")
        self.assertEqual(len(second.calls), 1)
        self.assertIn(b"RIFF", second.calls[0]["body"])

    def test_stale_connection_retries_once(self):
        """A kept connection that raises is retried once on a fresh connection."""
        stale = FakeConnection(raise_on=1)
        fresh = FakeConnection(responses=[(200, b'{"text":"fresh"}')])

        def connect(provider_id):
            return fresh

        config = {
            "enabled": True,
            "provider": "openrouter",
            "model": "elevenlabs/scribe-v3",
            "language": "",
        }
        result = stt.transcribe(
            config, "k", tone_samples(), connection=stale, connect=connect
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "fresh")
        self.assertEqual(len(fresh.calls), 1)

    def test_build_keyterms_reads_branch_and_caps_at_40(self):
        """Keyterms include the folder, the branch from .git/HEAD, and stop at 40."""
        with tempfile.TemporaryDirectory() as folder:
            git_dir = os.path.join(folder, ".git")
            os.makedirs(git_dir)
            with open(os.path.join(git_dir, "HEAD"), "w", encoding="utf-8") as handle:
                handle.write("ref: refs/heads/feature/composer-dictation\n")
            terms = stt.build_keyterms(folder)
            self.assertIn(os.path.basename(folder), terms)
            self.assertIn("feature/composer-dictation", terms)
            self.assertIn("pytest", terms)
            self.assertLessEqual(len(terms), 40)
            self.assertEqual(len(terms), len(set(term.lower() for term in terms)))

    def test_check_provider_passes_on_twelve_and_12(self):
        """The check clip passes when the transcript contains twelve or 12."""
        samples = tone_samples(0.2)

        def connect_twelve(provider_id):
            return FakeConnection(responses=[(200, b'{"text":"five plus seven equals twelve"}')])

        def connect_digits(provider_id):
            return FakeConnection(responses=[(200, b'{"text":"5 plus 7 equals 12"}')])

        # Drive transcribe through a stubbed check by calling transcribe on the
        # same pass rule check_provider uses, then call check_provider with a
        # fake that never reads the real clip's network.
        twelve = stt.transcribe(
            {"provider": "openrouter", "model": "elevenlabs/scribe-v3", "language": ""},
            "k",
            samples,
            connect=connect_twelve,
        )
        self.assertIn("twelve", twelve["text"].lower())
        digits = stt.transcribe(
            {"provider": "openrouter", "model": "elevenlabs/scribe-v3", "language": ""},
            "k",
            samples,
            connect=connect_digits,
        )
        self.assertIn("12", digits["text"])

        result_twelve = stt.check_provider(
            "openrouter", "elevenlabs/scribe-v3", "k", connect=connect_twelve
        )
        self.assertTrue(result_twelve["ok"])
        result_digits = stt.check_provider(
            "openrouter", "elevenlabs/scribe-v3", "k", connect=connect_digits
        )
        self.assertTrue(result_digits["ok"])

    def test_dictation_package_does_not_import_textual_rich_or_neo(self):
        """Every file in dictation/ stays free of Textual, Rich, and neo_v7."""
        root = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "src",
            "hotfix_coder",
            "dictation",
        )
        banned = ("textual", "rich", "hotfix_coder.neo_v7")
        for name in os.listdir(root):
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            with open(path, "r", encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=path)
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                for imported in names:
                    for bad in banned:
                        self.assertFalse(
                            imported == bad or imported.startswith(bad + "."),
                            "%s imports %s" % (name, imported),
                        )
