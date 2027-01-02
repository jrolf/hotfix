"""Send a prepared clip to OpenRouter, ElevenLabs, or Deepgram and read the transcript.

The HTTPS connection is opened at key down so the TLS handshake happens while
the person is speaking. The request goes out on that connection at release.
A stale connection is retried once on a fresh one. A FLAC upload that the
provider rejects as a format error is retried once as WAV.

This module uses the standard library for HTTP. ``audio.encode_audio`` is the
only call that may import ``soundfile``.
"""

import http.client
import json
import os
import time
import urllib.parse
import uuid

from hotfix_coder.dictation import audio
from hotfix_coder.dictation import catalog


# Fixed coding words sent as keyterms when the catalog row asks for them.
CODING_TERMS = (
    "regex",
    "OAuth",
    "JSON",
    "localhost",
    "pytest",
    "kwargs",
    "async",
    "repo",
    "README",
    "stdout",
    "stderr",
    "API",
    "CLI",
    "YAML",
    "TOML",
    "SQL",
    "GitHub",
    "Hotfix",
    "refactor",
    "endpoint",
)
KEYTERM_CAP = 40
CONNECT_TIMEOUT = 20


def encode_multipart(fields, file_name, file_type, file_data):
    """Return ``(body, content_type)`` for a multipart form with one file part.

    ``fields`` is a list of ``(name, value)`` pairs. A name may repeat, which
    is how ``keyterms[]`` is sent once per term. ``file_data`` is raw bytes.
    """
    boundary = "----hotfix" + uuid.uuid4().hex
    chunks = []
    for name, value in fields or []:
        chunks.append(("--%s\r\n" % boundary).encode("ascii"))
        disposition = 'Content-Disposition: form-data; name="%s"\r\n\r\n' % name
        chunks.append(disposition.encode("utf-8"))
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    chunks.append(("--%s\r\n" % boundary).encode("ascii"))
    file_disposition = (
        'Content-Disposition: form-data; name="file"; filename="%s"\r\n' % file_name
    )
    chunks.append(file_disposition.encode("utf-8"))
    chunks.append(("Content-Type: %s\r\n\r\n" % file_type).encode("ascii"))
    chunks.append(file_data or b"")
    chunks.append(b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("ascii"))
    body = b"".join(chunks)
    content_type = "multipart/form-data; boundary=%s" % boundary
    return body, content_type


def build_keyterms(cwd):
    """Return up to 40 keyterms: folder name, git branch, then coding words.

    The branch is read from ``.git/HEAD``. A detached HEAD or a missing repo
    skips the branch. Duplicates are dropped, keeping the first spelling.
    """
    terms = []
    folder = os.path.basename(os.path.abspath(cwd or os.getcwd()))
    if folder:
        terms.append(folder)
    branch = _git_branch(cwd)
    if branch:
        terms.append(branch)
    for word in CODING_TERMS:
        terms.append(word)
    unique = []
    seen = set()
    for term in terms:
        clean = str(term or "").strip()
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(clean)
        if len(unique) >= KEYTERM_CAP:
            break
    return unique


def build_request(provider_id, model, key, audio_bytes, content_type, filename, language, keyterms):
    """Return ``{"host", "method", "path", "headers", "body"}`` for one provider.

    OpenRouter and ElevenLabs send multipart. Deepgram sends the raw audio
    body with query parameters. ``keyterms`` is omitted when the list is empty.
    """
    provider_id = str(provider_id or "")
    model = str(model or "")
    key = str(key or "")
    language = str(language or "")
    keyterms = list(keyterms or [])
    if provider_id == "openrouter":
        return _openrouter_request(model, key, audio_bytes, content_type, filename, language, keyterms)
    if provider_id == "elevenlabs":
        return _elevenlabs_request(model, key, audio_bytes, content_type, filename, language, keyterms)
    if provider_id == "deepgram":
        return _deepgram_request(model, key, audio_bytes, content_type, language, keyterms)
    raise ValueError("Unknown dictation provider: %s" % provider_id)


def parse_transcript(provider_id, status, body):
    """Return the transcript text from a provider response, or an empty string.

    ``body`` may be bytes or text. A non-JSON body yields an empty string.
    """
    payload = _json_body(body)
    if not isinstance(payload, dict):
        return ""
    provider_id = str(provider_id or "")
    if provider_id == "deepgram":
        try:
            channels = payload["results"]["channels"]
            alternatives = channels[0]["alternatives"]
            return str(alternatives[0].get("transcript") or "")
        except (KeyError, IndexError, TypeError):
            return ""
    return str(payload.get("text") or "")


def classify_failure(status, body, error):
    """Return one failure kind: auth, credits, rate, format, network, server, empty.

    ``error`` is an exception or a short string from the HTTP layer. A 2xx
    with no transcript is ``empty``.
    """
    if error:
        text = str(error).lower()
        if "timed out" in text or "timeout" in text:
            return "network"
        return "network"
    status = int(status or 0)
    payload_text = _body_text(body).lower()
    if status in (401, 403):
        return "auth"
    if status == 402 or "credit" in payload_text or "quota" in payload_text or "balance" in payload_text:
        return "credits"
    if status == 429:
        return "rate"
    if status in (400, 415, 422) or "format" in payload_text or "unsupported" in payload_text:
        return "format"
    if status >= 500:
        return "server"
    if status >= 400:
        return "server"
    return "empty"


def open_connection(provider_id):
    """Open an HTTPS connection to the provider host and return it.

    The caller keeps the connection and passes it to ``transcribe``. A failure
    raises, and ``transcribe`` then opens a fresh connection of its own.
    """
    provider = catalog.provider_entry(provider_id)
    if provider is None:
        raise ValueError("Unknown dictation provider: %s" % provider_id)
    host = str(provider.get("host") or "")
    connection = http.client.HTTPSConnection(host, timeout=CONNECT_TIMEOUT)
    connection.connect()
    return connection


def transcribe(config, key, samples, keyterms=None, connection=None, connect=None):
    """Encode ``samples``, send one request, and return the result dict.

    ``config`` is the dict from ``catalog.dictation_config``. ``connect`` is
    an optional callable ``connect(provider_id)`` used by tests. On a format
    failure with a FLAC upload, the clip is sent once more as WAV. On a stale
    connection, the request is retried once on a fresh connection.
    """
    started = time.time()
    config = config or {}
    provider_id = str(config.get("provider") or "")
    model_id = str(config.get("model") or "")
    language = str(config.get("language") or "")
    model = catalog.model_entry(provider_id, model_id) or {
        "id": model_id,
        "upload": "flac",
        "keyterms": True,
    }
    upload = str(model.get("upload") or "flac")
    use_keyterms = bool(model.get("keyterms"))
    terms = list(keyterms or []) if use_keyterms else []

    encode_started = time.time()
    data, content_type, filename = audio.encode_audio(samples, upload)
    prep_ms = int(round((time.time() - encode_started) * 1000.0))

    result = _send_once(
        provider_id,
        model_id,
        key,
        data,
        content_type,
        filename,
        language,
        terms,
        connection,
        connect,
        started,
        prep_ms,
        samples,
    )
    if result.get("ok"):
        return result
    if result.get("kind") == "format" and upload == "flac":
        wav_data, wav_type, wav_name = audio.encode_audio(samples, "wav")
        retry = _send_once(
            provider_id,
            model_id,
            key,
            wav_data,
            wav_type,
            wav_name,
            language,
            terms,
            None,
            connect,
            started,
            prep_ms,
            samples,
        )
        return retry
    return result


def check_provider(provider_id, model, key, connect=None):
    """Send the bundled check clip and pass when the transcript contains twelve or 12.

    Returns the same dict shape as ``transcribe``. The check clip is
    ``check.flac`` next to this module.
    """
    import soundfile

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check.flac")
    samples, rate = soundfile.read(path, dtype="float32")
    if getattr(samples, "ndim", 1) > 1:
        samples = samples.mean(axis=1)
    if int(rate) != audio.RATE:
        samples = audio.resample_to_16k(samples, rate)
    config = {
        "enabled": True,
        "provider": provider_id,
        "model": model,
        "language": "",
    }
    result = transcribe(config, key, samples, keyterms=None, connection=None, connect=connect)
    if not result.get("ok"):
        return result
    text = str(result.get("text") or "").lower()
    if "twelve" in text or "12" in text:
        return result
    result = dict(result)
    result["ok"] = False
    result["kind"] = "empty"
    result["error"] = "The check clip did not come back as twelve."
    return result


def _openrouter_request(model, key, audio_bytes, content_type, filename, language, keyterms):
    """Build the OpenRouter multipart transcription request."""
    fields = [("model", model)]
    if language:
        fields.append(("language", language))
    for term in keyterms:
        fields.append(("keyterms[]", term))
    body, multipart_type = encode_multipart(fields, filename, content_type, audio_bytes)
    headers = {
        "Authorization": "Bearer %s" % key,
        "Content-Type": multipart_type,
    }
    return {
        "host": "openrouter.ai",
        "method": "POST",
        "path": "/api/v1/audio/transcriptions",
        "headers": headers,
        "body": body,
    }


def _elevenlabs_request(model, key, audio_bytes, content_type, filename, language, keyterms):
    """Build the ElevenLabs multipart speech-to-text request."""
    fields = [
        ("model_id", model),
        ("tag_audio_events", "false"),
        ("diarize", "false"),
        ("timestamps_granularity", "none"),
    ]
    if language:
        fields.append(("language_code", language))
    for term in keyterms:
        fields.append(("keyterms", term))
    body, multipart_type = encode_multipart(fields, filename, content_type, audio_bytes)
    headers = {
        "xi-api-key": key,
        "Content-Type": multipart_type,
    }
    return {
        "host": "api.elevenlabs.io",
        "method": "POST",
        "path": "/v1/speech-to-text",
        "headers": headers,
        "body": body,
    }


def _deepgram_request(model, key, audio_bytes, content_type, language, keyterms):
    """Build the Deepgram listen request with a raw audio body."""
    encoded_model = urllib.parse.quote(str(model or ""), safe="")
    query = ["model=%s" % encoded_model, "smart_format=true"]
    if language:
        query.append("language=%s" % urllib.parse.quote(str(language), safe=""))
    for term in keyterms:
        query.append("keyterm=%s" % urllib.parse.quote(str(term), safe=""))
    path = "/v1/listen?" + "&".join(query)
    headers = {
        "Authorization": "Token %s" % key,
        "Content-Type": content_type or "audio/flac",
    }
    return {
        "host": "api.deepgram.com",
        "method": "POST",
        "path": path,
        "headers": headers,
        "body": audio_bytes,
    }


def _send_once(provider_id, model, key, data, content_type, filename, language, keyterms, connection, connect, started, prep_ms, samples):
    """Send one request, retrying once when the kept connection is stale."""
    request = build_request(provider_id, model, key, data, content_type, filename, language, keyterms)
    owned = False
    try:
        status, body, error, connection, owned = _perform(request, provider_id, connection, connect)
    except Exception as exc:
        return _fail_result("network", str(exc), started, prep_ms, samples)
    if error and connection is not None and not owned:
        # The pre-opened connection went stale. Try once on a fresh one.
        try:
            status, body, error, connection, owned = _perform(request, provider_id, None, connect)
        except Exception as exc:
            return _fail_result("network", str(exc), started, prep_ms, samples)
    if owned and connection is not None:
        try:
            connection.close()
        except Exception:
            pass
    if error:
        kind = classify_failure(status, body, error)
        return _fail_result(kind, str(error), started, prep_ms, samples)
    text = parse_transcript(provider_id, status, body).strip()
    if status < 200 or status >= 300 or not text:
        kind = classify_failure(status, body, "")
        if status >= 200 and status < 300 and not text:
            kind = "empty"
        message = _body_text(body) or ("HTTP %s" % status)
        return _fail_result(kind, message, started, prep_ms, samples)
    payload = _json_body(body) or {}
    usage = payload.get("usage") if isinstance(payload, dict) else None
    seconds = float(len(samples) if samples is not None else 0) / float(audio.RATE)
    cost = 0.0
    if isinstance(usage, dict):
        if usage.get("seconds") is not None:
            try:
                seconds = float(usage.get("seconds"))
            except (TypeError, ValueError):
                pass
        if usage.get("cost") is not None:
            try:
                cost = float(usage.get("cost"))
            except (TypeError, ValueError):
                pass
    latency_ms = int(round((time.time() - started) * 1000.0))
    return {
        "ok": True,
        "text": text,
        "seconds": seconds,
        "latency_ms": latency_ms,
        "prep_ms": prep_ms,
        "cost": cost,
        "error": "",
        "kind": "",
    }


def _perform(request, provider_id, connection, connect):
    """Send ``request`` and return ``(status, body, error, connection, owned)``."""
    owned = False
    if connection is None:
        opener = connect or open_connection
        connection = opener(provider_id)
        owned = True
    try:
        connection.request(
            request["method"],
            request["path"],
            body=request["body"],
            headers=request["headers"],
        )
        response = connection.getresponse()
        status = int(response.status)
        body = response.read()
        return status, body, "", connection, owned
    except Exception as exc:
        return 0, b"", exc, connection, owned


def _fail_result(kind, error, started, prep_ms, samples):
    """Return a failed transcribe dict."""
    seconds = 0.0
    if samples is not None:
        seconds = float(len(samples)) / float(audio.RATE)
    return {
        "ok": False,
        "text": "",
        "seconds": seconds,
        "latency_ms": int(round((time.time() - started) * 1000.0)),
        "prep_ms": prep_ms,
        "cost": 0.0,
        "error": str(error or ""),
        "kind": kind,
    }


def _git_branch(cwd):
    """Return the current branch name from ``.git/HEAD``, or an empty string."""
    root = os.path.abspath(cwd or os.getcwd())
    head_path = os.path.join(root, ".git", "HEAD")
    if not os.path.isfile(head_path):
        return ""
    try:
        with open(head_path, "r", encoding="utf-8") as handle:
            text = handle.read().strip()
    except OSError:
        return ""
    prefix = "ref: refs/heads/"
    if text.startswith(prefix):
        return text[len(prefix) :]
    return ""


def _json_body(body):
    """Parse JSON from bytes or text, or return None."""
    text = _body_text(body)
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _body_text(body):
    """Return response body as text."""
    if body is None:
        return ""
    if isinstance(body, bytes):
        return body.decode("utf-8", "replace")
    return str(body)
