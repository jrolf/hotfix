"""Measure dictation prepare and encode time against the 100 ms budget.

Synthetic clips of 5, 30, and 120 seconds run at 16 kHz and 48 kHz. The
squeeze step is timed on its own line. The 30 second total must stay under
100 ms. The 120 second squeeze must stay under 5 ms.

Usage, from the repository root:

    .venv/bin/python scripts/dictation_bench.py
"""

import os
import sys
import time


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODER_SRC = os.path.join(ROOT, "packages", "hotfix-coder", "src")
if CODER_SRC not in sys.path:
    sys.path.insert(0, CODER_SRC)

import numpy

from hotfix_coder.dictation import audio
from hotfix_coder.dictation import catalog


def tone_clip(seconds, rate):
    """Return int16 mono PCM of a tone with a 2 second pause in the middle."""
    count = int(seconds * rate)
    times = numpy.arange(count, dtype=numpy.float32) / float(rate)
    samples = (0.3 * numpy.sin(2.0 * numpy.pi * 220.0 * times)).astype(numpy.float32)
    pause_start = int(1.0 * rate)
    pause_end = int(min(seconds - 0.5, 3.0) * rate)
    if pause_end > pause_start:
        samples[pause_start:pause_end] = 0.0
    pcm = numpy.clip(numpy.round(samples * 32767.0), -32768, 32767).astype("<i2")
    return pcm.tobytes()


def time_call(fn):
    """Return ``(result, milliseconds)`` for one call of ``fn``."""
    started = time.perf_counter()
    result = fn()
    elapsed = (time.perf_counter() - started) * 1000.0
    return result, elapsed


def median_ms(fn, repeats=5):
    """Return the median milliseconds of ``repeats`` calls after one warm-up."""
    fn()
    times = []
    result = None
    for _ in range(repeats):
        result, elapsed = time_call(fn)
        times.append(elapsed)
    times.sort()
    return result, times[len(times) // 2]


def main():
    """Print the bench table and return 0 when the budget holds."""
    settings = catalog.load_catalog().get("audio") or {}
    print("seconds  rate  prepare_ms  encode_ms  total_ms  squeeze_ms")
    failed = False
    squeeze_120 = None
    for seconds in (5, 30, 120):
        for rate in (16000, 48000):
            raw = tone_clip(seconds, rate)

            def prepare():
                return audio.prepare_audio(raw, rate, 1, settings)

            prepared, prepare_ms = median_ms(prepare)

            def encode():
                return audio.encode_flac(prepared["samples"])

            encoded, encode_ms = median_ms(encode)
            total = prepare_ms + encode_ms

            mono = audio.to_mono_float(raw, 1)
            resampled = audio.resample_to_16k(mono, rate)

            def squeeze():
                return audio.squeeze_silence(
                    resampled,
                    max_pause=float(settings.get("max_pause_seconds", 1.0)),
                    lead=float(settings.get("lead_seconds", 0.15)),
                    tail=float(settings.get("tail_seconds", 0.25)),
                    ratio=float(settings.get("sound_ratio", 3.0)),
                    min_frames=int(settings.get("min_sound_frames", 3)),
                )

            squeezed, squeeze_ms = median_ms(squeeze)
            print(
                "%7d  %5d  %10.2f  %9.2f  %8.2f  %10.2f"
                % (seconds, rate, prepare_ms, encode_ms, total, squeeze_ms)
            )
            if seconds == 30 and total >= 100.0:
                failed = True
            if seconds == 120:
                if squeeze_120 is None or squeeze_ms > squeeze_120:
                    squeeze_120 = squeeze_ms
    if squeeze_120 is not None and squeeze_120 >= 5.0:
        failed = True
    if failed:
        print("budget missed")
        return 1
    print("budget held")
    return 0


if __name__ == "__main__":
    sys.exit(main())
