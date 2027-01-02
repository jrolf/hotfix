"""Settle the dictation pause-squeeze numbers with synthetic clips.

The script speaks short coding phrases with the macOS ``say`` command, places
them with known gaps, and measures speech lost, pauses left, and squeeze time.
``sweep`` needs no network. ``transcribe`` sends the chosen setting to the five
OpenRouter models. Clips and reports land in ``~/.hotfix/dictation-lab/``.
No audio is committed.

Usage, from the repository root, on the worktree ``.venv``:

    .venv/bin/python scripts/dictation_pause_lab.py sweep
    .venv/bin/python scripts/dictation_pause_lab.py transcribe
"""

import json
import os
import subprocess
import sys
import time
import wave


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODER_SRC = os.path.join(ROOT, "packages", "hotfix-coder", "src")
if CODER_SRC not in sys.path:
    sys.path.insert(0, CODER_SRC)

import numpy

from hotfix_coder.dictation import audio
from hotfix_coder.dictation import catalog
from hotfix_coder.dictation import stt


LAB_DIR = os.path.join(os.path.expanduser("~"), ".hotfix", "dictation-lab")
PHRASES = (
    "open the readme file",
    "run the unit tests",
    "fix the failing import",
    "commit the current branch",
    "search for the timeout error",
    "rename this function to parse",
    "add a docstring to the helper",
    "check the json catalog",
    "restart the local server",
    "print the api response",
    "delete the unused variable",
    "write a regression test",
)
# Eight clips, each a row of phrase indexes and the gaps between them.
CLIP_PLAN = (
    ((0, 1, 2), (0.3, 1.2)),
    ((3, 4, 5), (0.8, 2.5)),
    ((6, 7, 8), (1.2, 4.0)),
    ((9, 10, 11), (2.5, 7.0)),
    ((0, 4, 8, 11), (0.3, 0.8, 4.0)),
    ((1, 5, 9), (7.0, 0.3)),
    ((2, 6, 10, 3), (1.2, 2.5, 0.8)),
    ((7, 11, 0, 4), (4.0, 1.2, 7.0)),
)
NOISE_LEVELS = (0.0, 0.002, 0.01)
RATIOS = (2.0, 3.0, 4.0)
MIN_FRAMES = (1, 3, 5)
MAX_PAUSES = (0.6, 0.8, 1.0, 1.5)
OPENROUTER_MODELS = (
    "elevenlabs/scribe-v3",
    "microsoft/mai-transcribe-2.5",
    "x-ai/grok-stt-2.0",
    "mistralai/voxtral-mini-transcribe-3-1",
    "assemblyai/universal-3-6-pro",
)


def lab_dir():
    """Return the lab folder, creating it when needed."""
    os.makedirs(LAB_DIR, exist_ok=True)
    return LAB_DIR


def speak_phrase(text, path):
    """Write one 16 kHz mono WAV of ``text`` with the macOS say command."""
    subprocess.check_call(
        ["say", "-o", path, "--data-format=LEI16@16000", text],
    )


def read_wav(path):
    """Return float32 samples from a 16-bit WAV."""
    with wave.open(path, "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        frames = handle.readframes(handle.getnframes())
    samples = audio.to_mono_float(frames, channels)
    if rate != audio.RATE:
        samples = audio.resample_to_16k(samples, rate)
    return samples


def trim_to_sound(samples):
    """Drop leading and trailing quiet so a phrase starts and ends on speech."""
    levels = audio.frame_levels(samples)
    mask = audio.sound_mask(levels, audio.SOUND_FLOOR, 3.0, 3)
    if not bool(mask.any()):
        return samples
    indexes = numpy.flatnonzero(mask)
    start = int(indexes[0]) * audio.FRAME
    end = int(indexes[-1] + 1) * audio.FRAME
    return samples[start:end]


def write_wav(path, samples):
    """Write 16 kHz mono float samples as a WAV file."""
    data = audio.encode_wav(samples)
    with open(path, "wb") as handle:
        handle.write(data)


def make_phrases():
    """Speak and trim the twelve phrases. Return a list of sample arrays."""
    folder = os.path.join(lab_dir(), "phrases")
    os.makedirs(folder, exist_ok=True)
    phrases = []
    for index, text in enumerate(PHRASES):
        path = os.path.join(folder, "phrase-%02d.wav" % index)
        if not os.path.isfile(path):
            speak_phrase(text, path)
        samples = trim_to_sound(read_wav(path))
        phrases.append(samples)
        write_wav(path, samples)
    return phrases


def noise_like(samples, rms, seed):
    """Return Gaussian noise the same length as ``samples``."""
    if rms <= 0.0:
        return numpy.zeros(samples.size, dtype=numpy.float32)
    rng = numpy.random.RandomState(seed)
    return rng.normal(0.0, rms, samples.size).astype(numpy.float32)


def build_clip(phrases, indexes, gaps, noise_rms, seed):
    """Place phrases with the given gaps. Return samples, speech mask, text, gaps."""
    parts = []
    speech_parts = []
    words = []
    for position, phrase_index in enumerate(indexes):
        phrase = phrases[phrase_index]
        parts.append(phrase)
        speech_parts.append(numpy.ones(phrase.size, dtype=bool))
        words.append(PHRASES[phrase_index])
        if position < len(gaps):
            gap = numpy.zeros(int(round(gaps[position] * audio.RATE)), dtype=numpy.float32)
            parts.append(gap)
            speech_parts.append(numpy.zeros(gap.size, dtype=bool))
    samples = numpy.concatenate(parts).astype(numpy.float32)
    speech = numpy.concatenate(speech_parts)
    floor = noise_like(samples, noise_rms, seed)
    mixed = (samples + floor).astype(numpy.float32)
    text = " ".join(words)
    return mixed, speech, text, list(gaps)


def make_clips(phrases):
    """Build the 24 clips: 8 plans times 3 noise levels."""
    folder = os.path.join(lab_dir(), "clips")
    os.makedirs(folder, exist_ok=True)
    clips = []
    seed = 1
    for plan_index, (indexes, gaps) in enumerate(CLIP_PLAN):
        for noise_rms in NOISE_LEVELS:
            samples, speech, text, gap_list = build_clip(
                phrases, indexes, gaps, noise_rms, seed
            )
            seed += 1
            name = "clip-%02d-n%s" % (plan_index, str(noise_rms).replace(".", "p"))
            path = os.path.join(folder, name + ".wav")
            write_wav(path, samples)
            clips.append(
                {
                    "name": name,
                    "path": path,
                    "samples": samples,
                    "speech": speech,
                    "text": text,
                    "gaps": gap_list,
                    "noise": noise_rms,
                    "plan": plan_index,
                }
            )
    return clips


def kept_frame_mask(samples, max_pause, lead, tail, ratio, min_frames):
    """Return a boolean mask of frames ``squeeze_silence`` would keep.

    This mirrors the keep rules in ``audio.squeeze_silence`` so the lab can
    name which original frames survived.
    """
    frames = samples.size // audio.FRAME
    mask = numpy.zeros(frames, dtype=bool)
    if frames <= 0:
        return mask
    levels = audio.frame_levels(samples[: frames * audio.FRAME])
    sound = audio.sound_mask(levels, audio.SOUND_FLOOR, ratio, min_frames)
    if not bool(sound.any()):
        return mask
    runs = audio._runs(sound)
    last_index = len(runs) - 1
    lead_frames = audio._seconds_to_frames(lead)
    tail_frames = audio._seconds_to_frames(tail)
    pause_frames = audio._seconds_to_frames(max_pause)
    half_frames = pause_frames // 2
    for index, (is_sound, start, end) in enumerate(runs):
        length = end - start
        if is_sound:
            mask[start:end] = True
            continue
        if index == 0:
            keep = min(length, lead_frames)
            if keep > 0:
                mask[end - keep : end] = True
            continue
        if index == last_index:
            keep = min(length, tail_frames)
            if keep > 0:
                mask[start : start + keep] = True
            continue
        if max_pause and length > pause_frames and half_frames > 0:
            mask[start : start + half_frames] = True
            mask[end - half_frames : end] = True
            continue
        mask[start:end] = True
    return mask


def speech_lost_ms(original, speech_mask, max_pause, ratio, min_frames):
    """Return milliseconds of known phrase audio whose frames were not kept."""
    settings = catalog.load_catalog().get("audio") or {}
    kept = kept_frame_mask(
        original,
        max_pause,
        float(settings.get("lead_seconds", 0.15)),
        float(settings.get("tail_seconds", 0.25)),
        ratio,
        min_frames,
    )
    lost_frames = 0
    for frame in range(kept.size):
        start = frame * audio.FRAME
        end = start + audio.FRAME
        if bool(speech_mask[start:end].any()) and not bool(kept[frame]):
            lost_frames += 1
    return lost_frames * 20


def pause_lengths(samples, ratio, min_frames):
    """Return quiet-run lengths in seconds between sound runs."""
    levels = audio.frame_levels(samples)
    mask = audio.sound_mask(levels, audio.SOUND_FLOOR, ratio, min_frames)
    runs = audio._runs(mask)
    lengths = []
    for index, (is_sound, start, end) in enumerate(runs):
        if is_sound:
            continue
        if index == 0 or index == len(runs) - 1:
            continue
        lengths.append(float(end - start) * audio.FRAME / float(audio.RATE))
    return lengths


def squeeze_clip(samples, max_pause, ratio, min_frames):
    """Run squeeze_silence with the sweep settings and the catalog lead and tail."""
    settings = catalog.load_catalog().get("audio") or {}
    return audio.squeeze_silence(
        samples,
        max_pause=max_pause,
        lead=float(settings.get("lead_seconds", 0.15)),
        tail=float(settings.get("tail_seconds", 0.25)),
        ratio=ratio,
        min_frames=min_frames,
    )


def time_squeeze_120s(ratio, min_frames, max_pause):
    """Return milliseconds to squeeze a 120 second synthetic clip."""
    seconds = 120
    count = seconds * audio.RATE
    samples = numpy.zeros(count, dtype=numpy.float32)
    # A tone every two seconds so the squeeze has real work to do.
    burst = int(0.3 * audio.RATE)
    step = int(2.0 * audio.RATE)
    times = numpy.arange(burst, dtype=numpy.float32) / float(audio.RATE)
    tone = (0.3 * numpy.sin(2.0 * numpy.pi * 440.0 * times)).astype(numpy.float32)
    position = 0
    while position + burst < count:
        samples[position : position + burst] = tone
        position += step
    squeeze_clip(samples, max_pause, ratio, min_frames)
    times = []
    for _ in range(5):
        started = time.perf_counter()
        squeeze_clip(samples, max_pause, ratio, min_frames)
        times.append((time.perf_counter() - started) * 1000.0)
    times.sort()
    return times[len(times) // 2]


def run_sweep():
    """Sweep the three settings over all 24 clips and write a report."""
    phrases = make_phrases()
    clips = make_clips(phrases)
    rows = []
    for ratio in RATIOS:
        for min_frames in MIN_FRAMES:
            for max_pause in MAX_PAUSES:
                lost = 0
                shortened_below = 0
                longest_left = 0.0
                removed_share = []
                for clip in clips:
                    squeezed, removed, has_speech = squeeze_clip(
                        clip["samples"], max_pause, ratio, min_frames
                    )
                    lost += speech_lost_ms(
                        clip["samples"], clip["speech"], max_pause, ratio, min_frames
                    )
                    pauses = pause_lengths(squeezed, ratio, min_frames)
                    for pause in pauses:
                        if pause > longest_left:
                            longest_left = pause
                    # A long original gap must not come out shorter than max_pause.
                    long_gaps = [gap for gap in clip["gaps"] if gap > max_pause + 0.001]
                    remaining = list(pauses)
                    remaining.sort()
                    for gap in long_gaps:
                        matched = False
                        for pause in remaining:
                            if pause + 0.03 >= max_pause:
                                matched = True
                                remaining.remove(pause)
                                break
                        if not matched:
                            shortened_below += 1
                    share = 0.0
                    if clip["samples"].size:
                        share = float(removed) / (float(clip["samples"].size) / float(audio.RATE))
                    removed_share.append(share)
                timing = time_squeeze_120s(ratio, min_frames, max_pause)
                mean_share = 0.0
                if removed_share:
                    mean_share = sum(removed_share) / float(len(removed_share))
                passed = lost == 0 and shortened_below == 0 and timing < 5.0
                if longest_left > max_pause + 0.03:
                    passed = False
                rows.append(
                    {
                        "sound_ratio": ratio,
                        "min_sound_frames": min_frames,
                        "max_pause_seconds": max_pause,
                        "speech_lost_ms": lost,
                        "pauses_shortened_below": shortened_below,
                        "longest_pause_left": round(longest_left, 3),
                        "share_removed": round(mean_share, 3),
                        "squeeze_120s_ms": round(timing, 3),
                        "passed": passed,
                    }
                )
    report = {"clips": len(clips), "rows": rows}
    path = os.path.join(lab_dir(), "sweep.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")
    print_sweep(rows)
    print("wrote", path)
    return report


def print_sweep(rows):
    """Print the sweep table."""
    print(
        "ratio  frames  pause  lost_ms  below  longest  removed  squeeze_ms  pass"
    )
    for row in rows:
        print(
            "%5.1f  %6d  %5.1f  %7d  %5d  %7.3f  %7.3f  %10.3f  %s"
            % (
                row["sound_ratio"],
                row["min_sound_frames"],
                row["max_pause_seconds"],
                row["speech_lost_ms"],
                row["pauses_shortened_below"],
                row["longest_pause_left"],
                row["share_removed"],
                row["squeeze_120s_ms"],
                "yes" if row["passed"] else "no",
            )
        )


def choose_setting(report):
    """Return the passing row with max_pause 1.0, ratio 3, frames 3, if it passed.

    Among passing rows at max_pause 1.0, prefer the catalog defaults when they
    pass. Otherwise take the passing 1.0 row that removes the largest share.
    """
    rows = report.get("rows") or []
    preferred = None
    best = None
    for row in rows:
        if not row.get("passed"):
            continue
        if abs(float(row["max_pause_seconds"]) - 1.0) > 0.001:
            continue
        if (
            abs(float(row["sound_ratio"]) - 3.0) < 0.001
            and int(row["min_sound_frames"]) == 3
        ):
            preferred = row
        if best is None or float(row["share_removed"]) > float(best["share_removed"]):
            best = row
    if preferred is not None:
        return preferred
    return best


def load_openrouter_key():
    """Load OPENROUTER_API_KEY from the workspace .env into the environment.

    The value is never printed. The workspace file sits two folders above the
    hotfix worktree: HOTFIX/.env.
    """
    if os.environ.get("OPENROUTER_API_KEY"):
        return True
    candidates = [
        os.path.join(ROOT, ".env"),
        os.path.join(os.path.dirname(ROOT), ".env"),
        os.path.join(os.path.dirname(os.path.dirname(ROOT)), ".env"),
        os.path.join(os.path.expanduser("~"), "Dropbox", "AI-EMPIRE", "HOTFIX", ".env"),
    ]
    for path in candidates:
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("OPENROUTER_API_KEY="):
                    value = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if value:
                        os.environ["OPENROUTER_API_KEY"] = value
                        return True
    return False


def words(text):
    """Return lowercased word tokens."""
    cleaned = []
    for raw in str(text or "").lower().replace("-", " ").split():
        token = "".join(ch for ch in raw if ch.isalnum())
        if token:
            cleaned.append(token)
    return cleaned


def word_error_rate(reference, hypothesis):
    """Return word error rate as a fraction, using Levenshtein distance."""
    ref = words(reference)
    hyp = words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    rows = len(ref) + 1
    cols = len(hyp) + 1
    table = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        table[i][0] = i
    for j in range(cols):
        table[0][j] = j
    for i in range(1, rows):
        for j in range(1, cols):
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            delete = table[i - 1][j] + 1
            insert = table[i][j - 1] + 1
            replace = table[i - 1][j - 1] + cost
            table[i][j] = min(delete, insert, replace)
    return float(table[-1][-1]) / float(len(ref))


def sentence_marks(text):
    """Return the count of sentence-ending marks in ``text``."""
    count = 0
    for char in str(text or ""):
        if char in ".!?":
            count += 1
    return count


def edge_trim_only(samples):
    """Return the clip with only leading and trailing quiet trimmed."""
    squeezed, removed, has_speech = audio.squeeze_silence(samples, max_pause=0)
    return squeezed


def transcribe_samples(model_id, samples, key):
    """Send one clip to one OpenRouter model and return the result dict.

    A rate-limit reply is retried up to four times with a short wait, so a
    burst of requests does not turn into a false word-error of 1.0.
    """
    config = {
        "enabled": True,
        "provider": "openrouter",
        "model": model_id,
        "language": "en",
    }
    result = stt.transcribe(config, key, samples, keyterms=None)
    waits = (1.0, 2.0, 4.0, 8.0)
    for wait in waits:
        if result.get("ok") or result.get("kind") != "rate":
            return result
        time.sleep(wait)
        result = stt.transcribe(config, key, samples, keyterms=None)
    return result


def run_transcribe(max_pause=None):
    """Send noise-free and loud-noise clips, edge-trimmed and squeezed, to five models.

    ``max_pause`` overrides the setting chosen from the sweep, so the 1.5
    second fallback in the ship rule can be measured the same way.
    """
    if not load_openrouter_key():
        print("OPENROUTER_API_KEY is missing.")
        return 1
    key = os.environ.get("OPENROUTER_API_KEY")
    sweep_path = os.path.join(lab_dir(), "sweep.json")
    if os.path.isfile(sweep_path):
        with open(sweep_path, "r", encoding="utf-8") as handle:
            sweep = json.load(handle)
        chosen = choose_setting(sweep)
    else:
        chosen = {
            "sound_ratio": 3.0,
            "min_sound_frames": 3,
            "max_pause_seconds": 1.0,
        }
    if chosen is None:
        chosen = {
            "sound_ratio": 3.0,
            "min_sound_frames": 3,
            "max_pause_seconds": 1.0,
        }
    if max_pause is not None:
        chosen = dict(chosen)
        chosen["max_pause_seconds"] = float(max_pause)
    phrases = make_phrases()
    clips = make_clips(phrases)
    selected = [clip for clip in clips if clip["noise"] in (0.0, 0.01)]
    rows = []
    for model_id in OPENROUTER_MODELS:
        for clip in selected:
            trimmed = edge_trim_only(clip["samples"])
            squeezed, removed, has_speech = squeeze_clip(
                clip["samples"],
                float(chosen["max_pause_seconds"]),
                float(chosen["sound_ratio"]),
                int(chosen["min_sound_frames"]),
            )
            for kind, samples in (("trimmed", trimmed), ("squeezed", squeezed)):
                result = transcribe_samples(model_id, samples, key)
                text = result.get("text") or ""
                rows.append(
                    {
                        "model": model_id,
                        "clip": clip["name"],
                        "kind": kind,
                        "ok": bool(result.get("ok")),
                        "text": text,
                        "wer": round(word_error_rate(clip["text"], text), 4),
                        "marks": sentence_marks(text),
                        "latency_ms": result.get("latency_ms") or 0,
                        "seconds": round(float(samples.size) / float(audio.RATE), 3),
                        "error": result.get("error") or "",
                        "kind_fail": result.get("kind") or "",
                    }
                )
                print(
                    model_id,
                    clip["name"],
                    kind,
                    "ok" if result.get("ok") else result.get("kind"),
                    "wer",
                    rows[-1]["wer"],
                    "ms",
                    rows[-1]["latency_ms"],
                )
                if model_id.startswith("x-ai/"):
                    time.sleep(0.4)
    summary = summarize_transcribe(rows, chosen)
    pause_tag = str(chosen.get("max_pause_seconds")).replace(".", "p")
    path = os.path.join(lab_dir(), "transcribe-%s.json" % pause_tag)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"chosen": chosen, "rows": rows, "summary": summary}, handle, indent=2)
        handle.write("\n")
    print_summary(summary)
    print("wrote", path)
    return 0


def summarize_transcribe(rows, chosen):
    """Return per-model WER, marks, latency, and seconds for both versions."""
    summary = []
    for model_id in OPENROUTER_MODELS:
        trimmed = [row for row in rows if row["model"] == model_id and row["kind"] == "trimmed"]
        squeezed = [row for row in rows if row["model"] == model_id and row["kind"] == "squeezed"]
        summary.append(
            {
                "model": model_id,
                "trimmed_wer": mean_field(trimmed, "wer"),
                "squeezed_wer": mean_field(squeezed, "wer"),
                "trimmed_marks": sum(row["marks"] for row in trimmed),
                "squeezed_marks": sum(row["marks"] for row in squeezed),
                "trimmed_latency_ms": median_field(trimmed, "latency_ms"),
                "squeezed_latency_ms": median_field(squeezed, "latency_ms"),
                "trimmed_seconds": sum(row["seconds"] for row in trimmed),
                "squeezed_seconds": sum(row["seconds"] for row in squeezed),
                "failures": sum(1 for row in trimmed + squeezed if not row["ok"]),
            }
        )
    rule_ok = True
    for row in summary:
        delta = (row["squeezed_wer"] - row["trimmed_wer"]) * 100.0
        if delta > 0.5:
            rule_ok = False
        # At most one sentence-ending mark of difference per clip, 16 clips.
        mark_delta = abs(row["squeezed_marks"] - row["trimmed_marks"])
        if mark_delta > 16:
            rule_ok = False
        if row.get("failures"):
            rule_ok = False
    return {"chosen": chosen, "models": summary, "rule_ok": rule_ok}


def mean_field(rows, name):
    """Return the mean of ``name`` across ``rows``."""
    if not rows:
        return 0.0
    total = 0.0
    for row in rows:
        total += float(row.get(name) or 0.0)
    return round(total / float(len(rows)), 4)


def median_field(rows, name):
    """Return the median of ``name`` across ``rows``."""
    values = sorted(float(row.get(name) or 0.0) for row in rows)
    if not values:
        return 0.0
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return (values[middle - 1] + values[middle]) / 2.0


def print_summary(summary):
    """Print the per-model transcribe table."""
    print("model  trimmed_wer  squeezed_wer  marks_t  marks_s  lat_t  lat_s  sec_t  sec_s  fail")
    for row in summary.get("models") or []:
        print(
            "%s  %.4f  %.4f  %d  %d  %.0f  %.0f  %.1f  %.1f  %d"
            % (
                row["model"],
                row["trimmed_wer"],
                row["squeezed_wer"],
                row["trimmed_marks"],
                row["squeezed_marks"],
                row["trimmed_latency_ms"],
                row["squeezed_latency_ms"],
                row["trimmed_seconds"],
                row["squeezed_seconds"],
                row["failures"],
            )
        )
    print("rule_ok", summary.get("rule_ok"))


def main(argv):
    """Run ``sweep`` or ``transcribe``."""
    command = ""
    if argv:
        command = argv[0]
    if command == "sweep":
        run_sweep()
        return 0
    if command == "transcribe":
        pause = None
        if len(argv) > 1:
            pause = float(argv[1])
        return run_transcribe(pause)
    print("usage: dictation_pause_lab.py sweep|transcribe [max_pause_seconds]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
