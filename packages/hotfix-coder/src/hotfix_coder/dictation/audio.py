"""Prepare a dictation clip for upload: mono, 16 kHz, pause squeeze, normalize, encode.

Everything here is NumPy plus the standard library, except FLAC write, which
uses ``soundfile`` inside ``encode_flac``. Capture hands over raw bytes. This
module never opens a microphone and never writes a file.

The pause squeeze is the expensive-looking step that has to stay cheap. It
measures loudness once per 20 ms frame, finds runs of sound and quiet, and
joins the kept pieces with a 10 ms crossfade. A two-minute clip has at most a
few hundred runs, so the loop visits runs, not samples.
"""

import io
import wave

import numpy


# Speech models run at 16 kHz. Capture asks the device for this rate first.
RATE = 16000
# 20 ms at 16 kHz. Every squeeze decision is made on these frames.
FRAME = 320
# 10 ms at 16 kHz. Each cut overlaps this many samples so room noise does not click.
CROSSFADE = 160
# Quietest frame that can still count as sound, even in a silent room.
SOUND_FLOOR = 0.003
# Hamming windowed-sinc length for the anti-alias filter before downsample.
SINC_TAPS = 63
# Cutoff just under the 8 kHz Nyquist of the 16 kHz output.
SINC_CUTOFF_HZ = 7200.0


def to_mono_float(raw_bytes, channels):
    """Return mono float32 samples in -1.0 to 1.0 from little-endian int16 PCM.

    ``channels`` is 1 or more. Extra channels are averaged. An empty buffer
    returns an empty array.

    Example: two stereo frames of silence become two zeros.
    """
    channels = int(channels or 1)
    if channels < 1:
        channels = 1
    if not raw_bytes:
        return numpy.zeros(0, dtype=numpy.float32)
    pcm = numpy.frombuffer(raw_bytes, dtype="<i2")
    if channels > 1:
        usable = (pcm.size // channels) * channels
        pcm = pcm[:usable].reshape(-1, channels)
        mono = pcm.astype(numpy.float32).mean(axis=1)
    else:
        mono = pcm.astype(numpy.float32)
    return mono / 32768.0


def resample_to_16k(samples, rate):
    """Return ``samples`` at 16 kHz.

    When ``rate`` is already 16000 the input is returned unchanged. Otherwise
    a 63-tap Hamming windowed-sinc low-pass at 7200 Hz runs first. A whole
    multiple of 16000 then keeps every nth sample. Any other rate is
    interpolated onto the 16 kHz time grid.
    """
    samples = numpy.asarray(samples, dtype=numpy.float32).reshape(-1)
    rate = int(rate or RATE)
    if rate == RATE or samples.size == 0:
        return samples
    filtered = _lowpass(samples, rate)
    if rate % RATE == 0:
        step = rate // RATE
        return filtered[::step].astype(numpy.float32)
    duration = float(filtered.size) / float(rate)
    out_count = int(round(duration * RATE))
    if out_count <= 0:
        return numpy.zeros(0, dtype=numpy.float32)
    old_times = numpy.arange(filtered.size, dtype=numpy.float64) / float(rate)
    new_times = numpy.arange(out_count, dtype=numpy.float64) / float(RATE)
    resampled = numpy.interp(new_times, old_times, filtered.astype(numpy.float64))
    return resampled.astype(numpy.float32)


def frame_levels(samples):
    """Return the RMS loudness of each whole 20 ms frame.

    Samples past the last whole frame are dropped. An empty or short clip
    returns an empty array.
    """
    samples = numpy.asarray(samples, dtype=numpy.float32).reshape(-1)
    frames = samples.size // FRAME
    if frames <= 0:
        return numpy.zeros(0, dtype=numpy.float32)
    trimmed = samples[: frames * FRAME].reshape(frames, FRAME)
    squares = trimmed * trimmed
    return numpy.sqrt(squares.mean(axis=1)).astype(numpy.float32)


def sound_mask(levels, floor, ratio, min_frames):
    """Return a boolean mask: True where a frame is sound.

    The room level is the 10th percentile of ``levels``. A frame is sound when
    it is louder than the larger of ``floor`` and ``ratio`` times that room
    level. A run of sound shorter than ``min_frames`` is unmarked, so one
    click inside a long pause does not protect the pause.
    """
    levels = numpy.asarray(levels, dtype=numpy.float32).reshape(-1)
    if levels.size == 0:
        return numpy.zeros(0, dtype=bool)
    room = float(numpy.percentile(levels, 10))
    threshold = max(float(floor), float(ratio) * room)
    mask = levels > threshold
    min_frames = int(min_frames or 1)
    if min_frames <= 1:
        return mask
    return _drop_short_sound(mask, min_frames)


def squeeze_silence(samples, max_pause=1.0, lead=0.15, tail=0.25, ratio=3.0, min_frames=3):
    """Shorten quiet stretches and return ``(samples, removed_seconds, has_speech)``.

    A pause of ``max_pause`` seconds or less is never touched. A longer pause
    keeps the first half of ``max_pause`` and the last half. Leading quiet
    keeps its last ``lead`` seconds. Trailing quiet keeps its first ``tail``
    seconds. Each cut is joined with a 10 ms crossfade.

    ``max_pause`` of 0 turns the middle cuts off and leaves only the edge trim.
    When no frame is sound, ``has_speech`` is False and the original samples
    come back with ``removed_seconds`` 0.
    """
    samples = numpy.asarray(samples, dtype=numpy.float32).reshape(-1)
    frames = samples.size // FRAME
    if frames <= 0:
        return samples, 0.0, False
    work = samples[: frames * FRAME]
    # A crossfade leaves a remainder shorter than one frame. Those samples are
    # still part of the last kept run, so a second pass must not drop them.
    leftover = samples[frames * FRAME :]
    levels = frame_levels(work)
    mask = sound_mask(levels, SOUND_FLOOR, ratio, min_frames)
    if not bool(mask.any()):
        return samples, 0.0, False

    runs = _runs(mask)
    pieces = []
    last_index = len(runs) - 1
    lead_frames = _seconds_to_frames(lead)
    tail_frames = _seconds_to_frames(tail)
    pause_frames = _seconds_to_frames(max_pause)
    half_frames = pause_frames // 2

    for index, (is_sound, start, end) in enumerate(runs):
        length = end - start
        if is_sound:
            pieces.append((start, end))
            continue
        if index == 0:
            keep = min(length, lead_frames)
            if keep > 0:
                pieces.append((end - keep, end))
            continue
        if index == last_index:
            keep = min(length, tail_frames)
            if keep > 0:
                pieces.append((start, start + keep))
            continue
        if max_pause and length > pause_frames and half_frames > 0:
            pieces.append((start, start + half_frames))
            pieces.append((end - half_frames, end))
            continue
        pieces.append((start, end))

    joined = _join_pieces(work, pieces)
    if leftover.size and pieces and pieces[-1][1] == frames:
        joined = numpy.concatenate([joined, leftover]).astype(numpy.float32)
    removed = float(samples.size - joined.size) / float(RATE)
    if removed < 0:
        removed = 0.0
    return joined, removed, True


def normalize(samples):
    """Raise a quiet recording toward a 0.9 peak, with gain capped at 8.

    A silent clip is returned unchanged. A clip already at or above 0.9 peak
    is left alone, so a loud take is never turned down.
    """
    samples = numpy.asarray(samples, dtype=numpy.float32).reshape(-1)
    if samples.size == 0:
        return samples
    peak = float(numpy.max(numpy.abs(samples)))
    if peak <= 0.0 or peak >= 0.9:
        return samples
    gain = 0.9 / peak
    if gain > 8.0:
        gain = 8.0
    return (samples * gain).astype(numpy.float32)


def prepare_audio(raw_bytes, rate, channels, settings=None):
    """Turn captured PCM into the dict the speech client uploads.

    Order: mono, resample, remove DC, squeeze, normalize. ``settings`` is the
    ``audio`` block of the catalog. When it is ``None`` the function defaults
    apply. When squeeze finds no speech, this returns at once and the caller
    uploads nothing.
    """
    settings = settings or {}
    samples = to_mono_float(raw_bytes, channels)
    samples = resample_to_16k(samples, rate)
    samples = _remove_dc(samples)
    squeezed, removed, has_speech = squeeze_silence(
        samples,
        max_pause=float(settings.get("max_pause_seconds", 1.0)),
        lead=float(settings.get("lead_seconds", 0.15)),
        tail=float(settings.get("tail_seconds", 0.25)),
        ratio=float(settings.get("sound_ratio", 3.0)),
        min_frames=int(settings.get("min_sound_frames", 3)),
    )
    if not has_speech:
        peak = 0.0
        if squeezed.size:
            peak = float(numpy.max(numpy.abs(squeezed)))
        return {
            "samples": squeezed,
            "seconds": float(squeezed.size) / float(RATE),
            "removed_seconds": 0.0,
            "has_speech": False,
            "peak": peak,
        }
    cleaned = normalize(squeezed)
    peak = 0.0
    if cleaned.size:
        peak = float(numpy.max(numpy.abs(cleaned)))
    return {
        "samples": cleaned,
        "seconds": float(cleaned.size) / float(RATE),
        "removed_seconds": removed,
        "has_speech": True,
        "peak": peak,
    }


def encode_flac(samples):
    """Return lossless FLAC bytes for 16 kHz mono float samples.

    ``soundfile`` is imported here so launch does not load it.
    """
    import soundfile

    samples = numpy.asarray(samples, dtype=numpy.float32).reshape(-1)
    buffer = io.BytesIO()
    soundfile.write(buffer, samples, RATE, format="FLAC", subtype="PCM_16")
    return buffer.getvalue()


def encode_wav(samples):
    """Return a 16 kHz mono 16-bit WAV for ``samples`` using the standard library."""
    samples = numpy.asarray(samples, dtype=numpy.float32).reshape(-1)
    pcm = numpy.clip(numpy.round(samples * 32767.0), -32768, 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(pcm.tobytes())
    return buffer.getvalue()


def encode_audio(samples, upload):
    """Return ``(data, content_type, filename)`` for ``flac`` or ``wav`` upload."""
    kind = str(upload or "flac").lower()
    if kind == "wav":
        return encode_wav(samples), "audio/wav", "dictation.wav"
    return encode_flac(samples), "audio/flac", "dictation.flac"


def level_of(raw_bytes):
    """Return a 0.0 to 1.0 meter level from int16 PCM bytes.

    The value is RMS scaled so ordinary speech sits in the middle of the meter.
    Empty input is 0.0.
    """
    if not raw_bytes:
        return 0.0
    pcm = numpy.frombuffer(raw_bytes, dtype="<i2")
    if pcm.size == 0:
        return 0.0
    floats = pcm.astype(numpy.float32) / 32768.0
    rms = float(numpy.sqrt(numpy.mean(floats * floats)))
    level = rms * 4.0
    if level > 1.0:
        return 1.0
    if level < 0.0:
        return 0.0
    return level


def _lowpass(samples, rate):
    """Apply the 63-tap Hamming windowed-sinc low-pass at 7200 Hz."""
    taps = _sinc_taps(rate)
    filtered = numpy.convolve(samples.astype(numpy.float64), taps, mode="same")
    return filtered.astype(numpy.float32)


def _sinc_taps(rate):
    """Return normalized Hamming windowed-sinc taps for cutoff 7200 Hz."""
    n = SINC_TAPS
    middle = (n - 1) / 2.0
    cutoff = SINC_CUTOFF_HZ / float(rate)
    taps = numpy.zeros(n, dtype=numpy.float64)
    for index in range(n):
        offset = float(index) - middle
        if offset == 0.0:
            taps[index] = 2.0 * cutoff
        else:
            taps[index] = numpy.sin(2.0 * numpy.pi * cutoff * offset) / (numpy.pi * offset)
        window = 0.54 - 0.46 * numpy.cos(2.0 * numpy.pi * float(index) / float(n - 1))
        taps[index] *= window
    total = float(taps.sum())
    if total != 0.0:
        taps = taps / total
    return taps


def _remove_dc(samples):
    """Subtract the mean so a constant offset does not look like loudness."""
    samples = numpy.asarray(samples, dtype=numpy.float32).reshape(-1)
    if samples.size == 0:
        return samples
    mean = float(samples.mean())
    if mean == 0.0:
        return samples
    return (samples - mean).astype(numpy.float32)


def _seconds_to_frames(seconds):
    """Return a non-negative frame count for a duration in seconds."""
    seconds = float(seconds or 0.0)
    if seconds <= 0.0:
        return 0
    frames = int(round(seconds * RATE / float(FRAME)))
    if frames < 0:
        return 0
    return frames


def _drop_short_sound(mask, min_frames):
    """Unmark every run of True that is shorter than ``min_frames``."""
    mask = numpy.array(mask, dtype=bool, copy=True)
    if mask.size == 0:
        return mask
    changes = numpy.flatnonzero(numpy.diff(mask.astype(numpy.int8)))
    starts = [0]
    for change in changes:
        starts.append(int(change) + 1)
    ends = starts[1:] + [int(mask.size)]
    for start, end in zip(starts, ends):
        if mask[start] and (end - start) < min_frames:
            mask[start:end] = False
    return mask


def _runs(mask):
    """Return ``(is_sound, start_frame, end_frame)`` runs covering ``mask``."""
    mask = numpy.asarray(mask, dtype=bool).reshape(-1)
    if mask.size == 0:
        return []
    changes = numpy.flatnonzero(numpy.diff(mask.astype(numpy.int8)))
    bounds = [0]
    for change in changes:
        bounds.append(int(change) + 1)
    bounds.append(int(mask.size))
    runs = []
    for index in range(len(bounds) - 1):
        start = bounds[index]
        end = bounds[index + 1]
        runs.append((bool(mask[start]), start, end))
    return runs


def _join_pieces(samples, pieces):
    """Join kept frame ranges, crossfading 10 ms wherever two ranges do not meet."""
    if not pieces:
        return numpy.zeros(0, dtype=numpy.float32)
    chunks = []
    previous_end = None
    for start_frame, end_frame in pieces:
        start = start_frame * FRAME
        end = end_frame * FRAME
        chunk = samples[start:end]
        if previous_end is None:
            chunks.append(chunk)
            previous_end = end_frame
            continue
        if start_frame == previous_end:
            chunks.append(chunk)
            previous_end = end_frame
            continue
        chunks[-1] = _crossfade(chunks[-1], chunk)
        previous_end = end_frame
    if not chunks:
        return numpy.zeros(0, dtype=numpy.float32)
    return numpy.concatenate(chunks).astype(numpy.float32)


def _crossfade(left, right):
    """Blend the last 10 ms of ``left`` into the first 10 ms of ``right``."""
    left = numpy.asarray(left, dtype=numpy.float32).reshape(-1)
    right = numpy.asarray(right, dtype=numpy.float32).reshape(-1)
    fade = CROSSFADE
    if left.size < fade or right.size < fade:
        fade = min(left.size, right.size)
    if fade <= 0:
        return numpy.concatenate([left, right]).astype(numpy.float32)
    ramp_down = numpy.linspace(1.0, 0.0, fade, dtype=numpy.float32)
    ramp_up = numpy.linspace(0.0, 1.0, fade, dtype=numpy.float32)
    blended = left[-fade:] * ramp_down + right[:fade] * ramp_up
    return numpy.concatenate([left[:-fade], blended, right[fade:]]).astype(numpy.float32)
