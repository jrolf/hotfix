"""Open the microphone only while the hold-to-talk key is down.

``sounddevice`` is imported inside functions, never at module top, so launch
time and resting memory stay unchanged. ``warm`` imports the library and
queries the default device. It never opens a stream. ``Recorder`` opens the
stream at ``start`` and closes it at ``stop`` or ``cancel``.

Audio stays in memory. Nothing is written to disk.
"""

import sys
import threading


TARGET_RATE = 16000
PORTAUDIO_HINT = "Install PortAudio to use dictation: sudo apt install libportaudio2"
DENIED_HINT = "Allow microphone access for this terminal in System Settings, Privacy, Microphone."


def microphone_status():
    """Return ``{"ok", "name", "problem"}`` for the default input device.

    ``ok`` is True when a device can be queried. ``problem`` is an empty
    string on success, or one sentence the person can act on.
    """
    try:
        sounddevice = _sounddevice()
    except Exception as exc:
        return {"ok": False, "name": "", "problem": _import_problem(exc)}
    try:
        device = sounddevice.query_devices(kind="input")
    except Exception as exc:
        return {"ok": False, "name": "", "problem": _device_problem(exc)}
    name = ""
    if isinstance(device, dict):
        name = str(device.get("name") or "")
    if not name:
        return {"ok": False, "name": "", "problem": "No microphone found."}
    return {"ok": True, "name": name, "problem": ""}


def warm():
    """Import ``sounddevice`` and query the default device. Never open a stream.

    Failures are swallowed. The next ``microphone_status`` call reports them.
    """
    try:
        microphone_status()
    except Exception:
        return


class Recorder:
    """Capture mono PCM from the default input until ``stop`` or ``cancel``.

    The device is asked for 16 kHz. If it refuses, capture uses the native
    rate and the caller downsamples. ``stop`` returns ``(raw_bytes, rate,
    channels)`` of little-endian int16.
    """

    def __init__(self):
        """Start idle. The stream opens only in ``start``."""
        self._stream = None
        self._chunks = []
        self._rate = TARGET_RATE
        self._channels = 1
        self._started = 0.0
        self._lock = threading.Lock()
        self._level = 0.0

    def start(self):
        """Open the input stream and begin appending chunks."""
        import time

        sounddevice = _sounddevice()
        self._chunks = []
        self._level = 0.0
        self._started = time.time()
        rate = TARGET_RATE
        try:
            stream = sounddevice.InputStream(
                samplerate=rate,
                channels=1,
                dtype="int16",
                callback=self._on_audio,
            )
            stream.start()
        except Exception:
            device = sounddevice.query_devices(kind="input")
            native = TARGET_RATE
            if isinstance(device, dict) and device.get("default_samplerate"):
                native = int(device.get("default_samplerate"))
            rate = native or TARGET_RATE
            stream = sounddevice.InputStream(
                samplerate=rate,
                channels=1,
                dtype="int16",
                callback=self._on_audio,
            )
            stream.start()
        self._rate = rate
        self._channels = 1
        self._stream = stream

    def stop(self):
        """Close the stream and return ``(raw_bytes, rate, channels)``."""
        self._close_stream()
        with self._lock:
            raw = b"".join(self._chunks)
            self._chunks = []
        return raw, self._rate, self._channels

    def cancel(self):
        """Close the stream and drop the captured audio."""
        self._close_stream()
        with self._lock:
            self._chunks = []
            self._level = 0.0

    def level(self):
        """Return the latest 0.0 to 1.0 meter level."""
        with self._lock:
            return float(self._level)

    def seconds(self):
        """Return seconds since ``start``, or 0 when idle."""
        import time

        if not self._started:
            return 0.0
        return max(0.0, time.time() - self._started)

    def _on_audio(self, indata, frames, time_info, status):
        """Append one callback buffer and refresh the meter."""
        from hotfix_coder.dictation.audio import level_of

        raw = bytes(indata)
        level = level_of(raw)
        with self._lock:
            self._chunks.append(raw)
            self._level = level

    def _close_stream(self):
        """Stop and close the stream if it is open."""
        stream = self._stream
        self._stream = None
        if stream is None:
            return
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass


def _sounddevice():
    """Import and return the ``sounddevice`` module."""
    import sounddevice

    return sounddevice


def _import_problem(exc):
    """Return one sentence for a failed ``sounddevice`` import."""
    text = str(exc or "")
    if sys.platform.startswith("linux") or "PortAudio" in text or "portaudio" in text.lower():
        return PORTAUDIO_HINT
    return "The microphone library could not be loaded."


def _device_problem(exc):
    """Return one sentence for a failed device query or open."""
    text = str(exc or "").lower()
    if "denied" in text or "permission" in text or "not authorized" in text:
        return DENIED_HINT
    if sys.platform == "darwin":
        return DENIED_HINT
    return "No microphone found."
