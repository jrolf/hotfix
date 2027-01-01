"""Owner-run dictation bake-off on a real voice.

``record`` shows 20 coding prompts and records each clip, then 8 think-aloud
prompts with ``[pause]`` marks. Clips land in ``~/.hotfix/dictation-bakeoff/``.
``run`` sends every clip to every catalog model and prints word error rate,
median latency, and cost. Think-aloud clips are sent twice: as recorded, and
after the squeeze.

This needs a human voice and a microphone. It is not part of the unit battery.

Usage:

    .venv/bin/python scripts/dictation_bakeoff.py record
    .venv/bin/python scripts/dictation_bakeoff.py run
"""

import json
import os
import sys
import time


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODER_SRC = os.path.join(ROOT, "packages", "hotfix-coder", "src")
if CODER_SRC not in sys.path:
    sys.path.insert(0, CODER_SRC)

from hotfix_coder.dictation import audio
from hotfix_coder.dictation import capture
from hotfix_coder.dictation import catalog
from hotfix_coder.dictation import stt


BAKEOFF_DIR = os.path.join(os.path.expanduser("~"), ".hotfix", "dictation-bakeoff")
CODING_PROMPTS = (
    "Open the README and summarize the install steps.",
    "Run the unit tests and tell me which ones failed.",
    "Find the timeout error in the logs.",
    "Rename this function to parse catalog.",
    "Add a docstring to the helper that loads settings.",
    "Commit the current branch with a one sentence message.",
    "Search the repo for unused imports.",
    "Write a regression test for the empty composer.",
    "Explain what this stack trace means.",
    "Move the dictation catalog into its own folder.",
    "Check whether the OpenRouter key is saved.",
    "Print the current git branch.",
    "Delete the unused variable in audio.py.",
    "Refactor the hold probe so SSH returns none.",
    "Show me the last twenty lines of the changelog.",
    "Add Deepgram to the service registry.",
    "Why did the locale test fail?",
    "Make the mic chip hide when dictation is off.",
    "Compare the five OpenRouter speech models.",
    "Stop the recording and insert the transcript.",
)
THINK_PROMPTS = (
    "Open the README [pause] and summarize the install steps.",
    "Run the unit tests [pause] and tell me which ones failed.",
    "Find the timeout error [pause] in the logs.",
    "Rename this function [pause] to parse catalog.",
    "Add a docstring [pause] to the helper that loads settings.",
    "Commit the current branch [pause] with a one sentence message.",
    "Search the repo [pause] for unused imports.",
    "Write a regression test [pause] for the empty composer.",
)


def bakeoff_dir():
    """Return the bake-off folder, creating it when needed."""
    os.makedirs(BAKEOFF_DIR, exist_ok=True)
    return BAKEOFF_DIR


def record_one(path, prompt):
    """Show ``prompt``, wait for Enter, record until Enter again, and write a WAV."""
    print()
    print(prompt)
    input("Press Enter to start recording, speak, then press Enter to stop. ")
    recorder = capture.Recorder()
    recorder.start()
    input("Recording. Press Enter to stop. ")
    raw, rate, channels = recorder.stop()
    samples = audio.to_mono_float(raw, channels)
    samples = audio.resample_to_16k(samples, rate)
    data = audio.encode_wav(samples)
    with open(path, "wb") as handle:
        handle.write(data)
    print("wrote", path)


def run_record():
    """Record the 20 coding prompts and the 8 think-aloud prompts."""
    folder = bakeoff_dir()
    manifest = {"coding": [], "think": []}
    print("Twenty coding prompts.")
    for index, prompt in enumerate(CODING_PROMPTS):
        name = "coding-%02d.wav" % index
        path = os.path.join(folder, name)
        record_one(path, prompt)
        manifest["coding"].append({"file": name, "text": prompt})
    print("Eight think-aloud prompts. Stop for a few seconds at each [pause].")
    for index, prompt in enumerate(THINK_PROMPTS):
        name = "think-%02d.wav" % index
        path = os.path.join(folder, name)
        record_one(path, prompt)
        spoken = prompt.replace("[pause]", " ")
        manifest["think"].append({"file": name, "text": spoken, "prompt": prompt})
    path = os.path.join(folder, "manifest.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
    print("wrote", path)
    return 0


def words(text):
    """Return lowercased word tokens."""
    cleaned = []
    for raw in str(text or "").lower().replace("-", " ").split():
        token = "".join(ch for ch in raw if ch.isalnum())
        if token:
            cleaned.append(token)
    return cleaned


def word_error_rate(reference, hypothesis):
    """Return word error rate as a fraction."""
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
            table[i][j] = min(table[i - 1][j] + 1, table[i][j - 1] + 1, table[i - 1][j - 1] + cost)
    return float(table[-1][-1]) / float(len(ref))


def load_wav(path):
    """Return 16 kHz mono samples from a WAV written by ``record``."""
    import wave
    import numpy

    with wave.open(path, "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        frames = handle.readframes(handle.getnframes())
    samples = audio.to_mono_float(frames, channels)
    return audio.resample_to_16k(samples, rate)


def secret_for(provider_id):
    """Return the saved key for ``provider_id``, or an empty string."""
    from hotfix_harness.sovereignty.secrets import get_secret

    provider = catalog.provider_entry(provider_id) or {}
    return get_secret(provider.get("secret") or "") or ""


def transcribe_clip(provider_id, model_id, samples):
    """Send one clip and return the result dict."""
    config = {
        "enabled": True,
        "provider": provider_id,
        "model": model_id,
        "language": "en",
    }
    return stt.transcribe(config, secret_for(provider_id), samples)


def run_models():
    """Send every recorded clip to every catalog model and print the table."""
    folder = bakeoff_dir()
    manifest_path = os.path.join(folder, "manifest.json")
    if not os.path.isfile(manifest_path):
        print("No manifest. Run record first.")
        return 1
    with open(manifest_path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    settings = catalog.load_catalog().get("audio") or {}
    rows = []
    for provider in catalog.load_catalog().get("providers") or []:
        provider_id = provider["id"]
        if not secret_for(provider_id):
            print("skip", provider_id, "no key")
            continue
        for model in provider.get("models") or []:
            model_id = model["id"]
            wers = []
            latencies = []
            costs = []
            for item in manifest.get("coding") or []:
                samples = load_wav(os.path.join(folder, item["file"]))
                squeezed, removed, has_speech = audio.squeeze_silence(
                    samples,
                    max_pause=float(settings.get("max_pause_seconds", 0)),
                    lead=float(settings.get("lead_seconds", 0.15)),
                    tail=float(settings.get("tail_seconds", 0.25)),
                    ratio=float(settings.get("sound_ratio", 3.0)),
                    min_frames=int(settings.get("min_sound_frames", 3)),
                )
                use = squeezed if has_speech else samples
                result = transcribe_clip(provider_id, model_id, use)
                wers.append(word_error_rate(item["text"], result.get("text") or ""))
                latencies.append(float(result.get("latency_ms") or 0))
                costs.append(float(result.get("cost") or 0))
                print(provider_id, model_id, item["file"], "wer", round(wers[-1], 3), result.get("text"))
            for item in manifest.get("think") or []:
                samples = load_wav(os.path.join(folder, item["file"]))
                squeezed, removed, has_speech = audio.squeeze_silence(
                    samples,
                    max_pause=float(settings.get("max_pause_seconds", 0)),
                    lead=float(settings.get("lead_seconds", 0.15)),
                    tail=float(settings.get("tail_seconds", 0.25)),
                    ratio=float(settings.get("sound_ratio", 3.0)),
                    min_frames=int(settings.get("min_sound_frames", 3)),
                )
                for kind, clip in (("as-recorded", samples), ("squeezed", squeezed if has_speech else samples)):
                    result = transcribe_clip(provider_id, model_id, clip)
                    wer = word_error_rate(item["text"], result.get("text") or "")
                    print(provider_id, model_id, item["file"], kind, "wer", round(wer, 3), result.get("text"))
                    wers.append(wer)
                    latencies.append(float(result.get("latency_ms") or 0))
                    costs.append(float(result.get("cost") or 0))
            latencies.sort()
            median = 0.0
            if latencies:
                median = latencies[len(latencies) // 2]
            mean_wer = 0.0
            if wers:
                mean_wer = sum(wers) / float(len(wers))
            rows.append(
                {
                    "provider": provider_id,
                    "model": model_id,
                    "wer": round(mean_wer, 4),
                    "median_latency_ms": median,
                    "cost": round(sum(costs), 6),
                }
            )
    print("provider  model  wer  median_ms  cost")
    for row in rows:
        print(
            "%s  %s  %.4f  %.0f  %.6f"
            % (row["provider"], row["model"], row["wer"], row["median_latency_ms"], row["cost"])
        )
    path = os.path.join(folder, "results.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, indent=2)
        handle.write("\n")
    print("wrote", path)
    return 0


def main(argv):
    """Run ``record`` or ``run``."""
    command = argv[0] if argv else ""
    if command == "record":
        return run_record()
    if command == "run":
        return run_models()
    print("usage: dictation_bakeoff.py record|run")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
