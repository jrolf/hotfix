# Dictation

Hold-to-talk speech capture, local audio preparation, and speech-to-text for Hotfix Coder. The microphone is open only while `Ctrl+Space` or `Cmd+Space` is held. The transcript is ordinary composer text. Nothing is sent to the agent until Enter.

This package must not import `textual`, `rich`, or `hotfix_coder.neo_v7`. The later Hotfix server and Telegram voice path reuse `audio.py` and `stt.py` unchanged.

## Files

- [`catalog.json`](catalog.json): Providers, ranked models, and the audio numbers the pause experiment can change.
- [`catalog.py`](catalog.py): `load_catalog`, `provider_entry`, `model_entry`, `default_model`, `dictation_config`, `config_problem`.
- [`audio.py`](audio.py): Mono conversion, resample to 16 kHz, pause squeeze, normalize, FLAC and WAV encode.
- [`stt.py`](stt.py): OpenRouter, ElevenLabs, and Deepgram requests, keyterms, a pre-opened HTTPS connection, and the check clip.
- [`check.flac`](check.flac): The bundled sentence `five plus seven equals twelve`.
- [`capture.py`](capture.py): Microphone status, library warm-up, and the `Recorder`.
- [`hold.py`](hold.py): Physical key probes and the key-repeat heartbeat.

## Budget

Everything Hotfix does between key release and the first byte sent stays under 100 ms for a 30 second clip. `scripts/dictation_bench.py` measures it. The squeeze of a 120 second clip stays under 5 ms.

## Audio numbers

The four numbers live in `catalog.json` under `audio`. Silence before the first word keeps its last 150 ms. Silence after the last word keeps its first 250 ms. `sound_ratio` 3.0 and `min_sound_frames` 3 decide which 20 ms frames count as sound. `max_pause_seconds` of 0 turns the middle cuts off and leaves only the edge trim.

## Pause experiment

`scripts/dictation_pause_lab.py` spoke 12 coding phrases with macOS `say`, built 8 clips with gaps on both sides of the 1 second line, and mixed each clip three ways: digital silence, noise at 0.002 RMS, and noise at 0.01 RMS. The offline sweep covered `sound_ratio` 2, 3, 4, `min_sound_frames` 1, 3, 5, and `max_pause_seconds` 0.6, 0.8, 1.0, 1.5. Speech lost was 0 ms at every setting. The catalog defaults `sound_ratio` 3.0, `min_sound_frames` 3, and a 1.0 second pause passed the offline lines: longest pause left 1.000 s, share removed 0.341, squeeze of 120 seconds 1.9 ms.

The transcribe run sent the 8 noise-free clips and the 8 loudest-noise clips to each of the five OpenRouter models twice: edge-trimmed only, and fully squeezed. Word error rate is a fraction. Seconds are audio seconds sent across the 16 clips.

### max_pause_seconds 1.0

| Model | Trimmed WER | Squeezed WER | Marks trimmed | Marks squeezed | Median ms trimmed | Median ms squeezed | Seconds trimmed | Seconds squeezed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| elevenlabs/scribe-v3 | 0.0869 | 0.0718 | 50 | 52 | 734 | 700 | 163.2 | 98.3 |
| microsoft/mai-transcribe-2.5 | 0.0386 | 0.0490 | 54 | 54 | 760 | 696 | 163.2 | 98.3 |
| x-ai/grok-stt-2.0 | 0.0609 | 0.0609 | 43 | 39 | 738 | 675 | 163.2 | 98.3 |
| mistralai/voxtral-mini-transcribe-3-1 | 0.0427 | 0.0407 | 54 | 54 | 1277 | 1012 | 163.2 | 98.3 |
| assemblyai/universal-3-6-pro | 0.0296 | 0.0248 | 54 | 54 | 756 | 586 | 163.2 | 98.3 |

MAI-Transcribe 2.5 rose by 1.04 percentage points. On the clip `print the api response...` the squeezed take came back as `respond` on three retries, while the edge-trimmed take stayed `response`. The ship rule allows at most 0.5 percentage points, so 1.0 failed.

### max_pause_seconds 1.5

| Model | Trimmed WER | Squeezed WER | Marks trimmed | Marks squeezed | Median ms trimmed | Median ms squeezed | Seconds trimmed | Seconds squeezed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| elevenlabs/scribe-v3 | 0.0973 | 0.0969 | 50 | 52 | 792 | 720 | 163.2 | 108.7 |
| microsoft/mai-transcribe-2.5 | 0.0386 | 0.0438 | 54 | 54 | 782 | 768 | 163.2 | 108.7 |
| x-ai/grok-stt-2.0 | 0.0678 | 0.0609 | 40 | 43 | 750 | 727 | 163.2 | 108.7 |
| mistralai/voxtral-mini-transcribe-3-1 | 0.0427 | 0.0427 | 54 | 54 | 1114 | 1094 | 163.2 | 108.7 |
| assemblyai/universal-3-6-pro | 0.0296 | 0.0248 | 54 | 54 | 1070 | 996 | 163.2 | 108.7 |

MAI-Transcribe 2.5 still rose by 0.52 percentage points, and the same clip still came back as `respond` at 1.5 seconds. A 2.0 second pause on that one clip restored `response`, but the ship rule stops at 1.5 and then ships 0. `catalog.json` therefore keeps `max_pause_seconds` at 0. Leading and trailing quiet are still trimmed. Middle pauses stay as spoken. The owner bake-off can raise the number later if a real voice wants the middle cuts back.

## Bench

`scripts/dictation_bench.py` on this machine, median of five runs after one warm-up:

| Seconds | Rate | Prepare ms | Encode ms | Total ms | Squeeze ms |
| --- | --- | --- | --- | --- | --- |
| 5 | 16000 | 0.32 | 0.92 | 1.24 | 0.08 |
| 5 | 48000 | 3.28 | 0.95 | 4.23 | 0.08 |
| 30 | 16000 | 1.06 | 5.85 | 6.91 | 0.25 |
| 30 | 48000 | 20.71 | 5.72 | 26.42 | 0.36 |
| 120 | 16000 | 3.61 | 29.08 | 32.69 | 0.64 |
| 120 | 48000 | 88.57 | 23.98 | 112.55 | 0.67 |

The 30 second totals sit under the 100 ms budget. The 120 second squeeze sits under 5 ms.
