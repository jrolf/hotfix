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

The four numbers live in `catalog.json` under `audio`. A pause of 1 second or less is never touched. A longer pause becomes exactly 1 second. Silence before the first word keeps its last 150 ms. Silence after the last word keeps its first 250 ms. `max_pause_seconds` of 0 turns the middle cuts off and leaves only the edge trim.

The pause experiment and the measured bench numbers are recorded below once those runs finish.
