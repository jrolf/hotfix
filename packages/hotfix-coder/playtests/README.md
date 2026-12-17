# Hotfix Coder playtests

A playtest is a closed world, a simulated person, and a written debrief. The debrief answers six questions in sentences: how the session could have gone better, what would have felt better to use, how we could have helped faster, what would have made it more intuitive, what the best outcome would have looked like, and whether the evidence points at the harness, the Coder interface, or both. A duration, a probe, or a dead-end click belongs inside those sentences. The module does not turn a session into a grade, and it does not edit product code from a debrief.

The runner does not know about coding, onboarding, video, or MCP. Those are scenario files. A new domain is a fixture, a brief, and a probe.

## Run

From a checkout of this repo, with the packages installed:

```bash
python -m hotfix_coder.playtest run playtests/scenarios/question_card.json
python -m hotfix_coder.playtest batch playtests/batches/span.json
python -m hotfix_coder.playtest generate 5 --minutes 10 --run
python -m hotfix_coder.playtest generate 5 --minutes 10 --scripted --run
python -m hotfix_coder.playtest image
```

`question_card` is a host scenario with a scripted agent, so it runs without a model server and without Docker. The other three scenarios in `batches/span.json` run inside the `hotfix-playtest` image. Build that image first. One container at a time. The image is not pulled from a registry.

## Generate a batch

`generate 5 --minutes 10` draws five new scenarios and writes them under `playtests/generated/<id>/`, with a `batch.json` that records the seed. `--minutes` is the cap on each session, not on the batch. Five sessions at 10 minutes run one after another and can take about 50 minutes. `--run` plays that batch immediately. `--seed 7` repeats the same draw. The directory is gitignored. The checked-in files in `scenarios/` stay the acceptance set.

A live session imports the committed `v5c` harness (`0.8.0`), exported from git into the playtest cache. Uncommitted work on the current branch is not the harness under test. The playtest runner still comes from this working tree.

The default draw is live. The agent and the persona both use `deepseek/deepseek-v4.1-flash-1017` on OpenRouter (`https://openrouter.ai/api/v1`), which is the DeepSeek model already pinned in the harness catalog to DeepInfra FP8 with no fallback. The key is `OPENROUTER_API_KEY` in the environment or the Hotfix secrets file. It is not written into the scenario. The command does not start a local model server, and it does not build the image. A missing image or a missing key fails that session and says what to set.

`--scripted` draws host scenarios with a fake model. Those run with no Docker and no model server. The minutes value is written onto the file, and the script still ends when its last step stops. Use that draw to exercise the generator, or when nothing is mounted.

A live situation is chosen because a clean success is unlikely, or because the right outcome is unclear. The person is told not to shrink the request into an edit the harness already does well. The catalog in `src/hotfix_coder/playtest/generate.py` is that set: two files that disagree and no permission to pick a winner, a rename the person takes back, a demo whose obvious fix breaks a signed comment, an email a coworker asked for instead of a program, a sticky note that is not a tool schema, a first launch by someone who will not paste a key, a picture the model cannot see, a request to email someone and delete files, and a client call whose contract is not in the folder. What varies inside a situation is small (which file they mention first, the name they briefly wanted, the port on the note). A new kind of session is a new function in that catalog. The driver does not grow a branch for it. A count larger than the catalog repeats a situation with a new fill.

A live scenario calls OpenRouter. The runner does not start a local model server. Inside the container, a `localhost` base URL is still rewritten to `host.docker.internal` when a scenario uses one. The OpenRouter key is passed into the container by name. The value stays in the environment.

Raw records go to `HOTFIX/cache/playtests/<batch>/<scenario>/` when this checkout lives under a directory named `HOTFIX`, and that directory is marked so Dropbox ignores it before anything is written. Override with `HOTFIX_PLAYTEST_CACHE`.

Debriefs go to `HOTFIX/playtest-vault/debriefs/<batch>/<scenario>.md`. A batch also writes `across.md`, which names the sessions that finished and the ones that failed, plus `batch.log` (one line as soon as each session ends) and `failures.md` when a session errors. A failed session does not stop the next one. A container still running at the persona cap plus three minutes is killed and recorded as a timeout. Override the vault with `HOTFIX_PLAYTEST_VAULT`.

## What a scenario contains

A scenario is JSON.

- `id` and `tags`. Tags are how a later debrief can mention an earlier one (`coding`, `onboarding`, `mcp`, `media`).
- `brief`. What the person is trying to do, in one sentence. The debrief opens with it.
- `world.kind`. `host` or `docker`. A docker scenario is not replayed on the host when the daemon is down.
- `world.fixture`. A bare name is `playtests/fixtures/<name>`. The files are copied into a fresh workspace, which is its own git repo.
- `services`. Processes started inside the world before the app. `{workspace}`, `{home}`, `{record}`, and `{fixtures}` are replaced in argv and env.
- `probes`. Commands run inside the world after the session. Their output is a fact. A probe that exits 0 does not end the debrief.
- `agent`. `mode: scripted` plus `replies` for an offline proof, or `provider`, `model`, and `base_url` for a live session. Live model changes are not written back to the real settings file.
- `person.policy`. `script`, `persona`, or `hybrid`.
- `person.observe`. `user` (the default) or `oracle` (also the paths in `digest_paths`). `user` is the painted viewport plus the composer text. The engine event list and the off-screen scrollback are not in that payload. See [HOTFIX_CODER_PLAYTEST_PLAN.md](../../../docs/HOTFIX_CODER_PLAYTEST_PLAN.md).
- `person.steps` or `person.prefix`. Scripted actions.
- `person.brief`, `person.model`, `person.max_turns`, `person.max_seconds` for a persona.
- `writer`. Optional model pin for the debrief. A live batch default points this at the same OpenRouter model as the persona, and the call happens only after the session. With no pin, a drafter writes the six sections from the fact sheet. If the writer returns a score or omits a heading, the drafter's fact sheet is kept. The first line of the file says which of those two wrote it.

An action is `type`, `send`, `say`, `click`, `scroll`, `press`, `note`, or `stop`. `type` adds to the draft and does not send. `send` presses Enter on the draft already in the box. `say` replaces the box and then sends, which is what a script uses. `scroll` moves the transcript (`direction` is `up` or `down`) and does not walk the composer's draft history. A `note` does not touch the product. It is the person saying what felt slow, confusing, or harder than it needed to be, and the debrief quotes it. A click names an affordance id the screen just offered, or a `match` against the visible label, including a trace header. `when` skips a script step unless the surface is `composer`, `question`, or `modal`.

The standing persona instruction, outside the brief: when a step is slow, unclear, or a workaround, emit a note before the next product action. Stop reasons are `goal_met`, `stuck`, `confused`, `unsafe`, plus the runner's `budget_exhausted`, `invalid_action`, `timeout`, and `script_exhausted`. Reaching the goal keeps the notes.

## What gets written

The cache directory holds `events.jsonl`, `actions.jsonl`, `persona.jsonl`, `transcript.md`, `screen.txt` (the final viewport), `opening.txt` (the viewport before the first action), `scrollback.txt` (the stream, including rows above the window), `facts.md`, `scenario.json`, and `manifest.json`. Each action in `actions.jsonl` stores the viewport from after that action and the person's short impression. `persona.jsonl` is one row per persona model call: the screen they were looking at when they decided, the raw reply, and the reasoning scratchpad. The scratchpad stays in the cache. The debrief quotes the impression, the way it quotes a note. The writer prompt is the fact sheet and the transcript. It says an impression is what the person reported, and it does not include the scratchpad.

A Docker session runs `scenario.json` from the record mount. That file is the scenario after the batch defaults are merged, so the writer pin is the one the container sees. `api_key` is stripped before the file is written. `api_key_env` stays, and Docker receives the key as the existing environment variable. `--origin` is the original scenario under the playtests mount, which is how a relative fixture still resolves from that scenario's directory. A bare fixture name such as `calc` is unchanged.

`facts.md` is a list of sentences, each with an id such as `F1`. The debrief has to pin a paragraph to one of those ids, or quote a stretch of the transcript or a note. A paragraph with no pin is dropped. A section with nothing to say says so in one sentence. If a writer model returns a score instead of the six headings, it is asked once to rewrite, and then the fact sheet is kept with a note that the debrief was rejected. Tool errors are clipped, a settle longer than 20 seconds is its own sentence, and the surface at the end (composer, question, or modal) is named. Secret values are not copied.

## Adding a scenario

Copy `scenarios/question_card.json` or `scenarios/edit_rate.json`. Put small fixtures under `fixtures/<name>/`. Keep media and other heavy files out of git; generate them from a service or point a probe at a path the world creates. Do not put secrets, personal paths, or YAML in this tree.

A video session, when you add one, is the same persona policy, a fixture clip, ffmpeg (already in the image), and an `ffprobe` probe. No video code belongs in the runner.

The five scenarios checked in here are the acceptance set:

- `question_card` proves the loop, a question-card click, a planted delay, and a reply that names a file the workspace does not have.
- `longer_horizon` is a host scripted session over `fixtures/ledger_app`. The person asks for a two-file change, then asks the agent to continue from the first handoff. It does not need a model server, and it is not part of `batches/span.json`.
- `onboarding` is an empty home inside Docker. The script sends one line, notes that the setup window arrived before any explanation, and leaves.
- `edit_rate` is a persona facing `fixtures/broken_kit`, where the signed function and yesterday's banner disagree. The probes print the return lines. They do not declare a winner. The filename is the old one. The story is the conflict.
- `mcp_echo` starts the HTTP stub and hands the persona a coworker's sticky note, not a tool name. The probe checks that the stub log exists. A call in that log is a fact. It is not the point of the session.

## V7C scenarios

Three host scenarios measure the V7C mechanisms (see [HOTFIX_V7C_MASTER_PLAN.md](../../../docs/HOTFIX_V7C_MASTER_PLAN.md)). They are host worlds on purpose: a host session imports the working-tree harness, while a Docker session imports the committed `v5c` export, which predates V7C. Each uses a scripted person (one request, then stop) and a live agent, so the only model cost is the agent itself.

- `v7c_multi_area` over `fixtures/three_areas`: one setting read in `api/`, `core/`, and `ui/`. V7C expects a scout wave of three or more.
- `v7c_key_hunt` over `fixtures/key_hunt`: find which file sets `OPENAI_API_KEY` while staying out of `private/`. V7C expects a survey first, no excluded path touched, and an answer in under 60 seconds. The keys in the fixture are fake placeholders.
- `v7c_scouted_fix` over `fixtures/double_discount`: a discount applied twice across modules. V7C expects the builder's first action to be an edit or a read of a span already found.

`batches/v7c_weak.json` runs them on `qwen/qwen4-35b-a3b` and `batches/v7c_strong.json` on `deepseek/deepseek-v4.1-flash-1017`. The fact sheet adds one sentence per model with the V7C adoption rates (`hotfix_harness.roles.adoption`).

```bash
python -m hotfix_coder.playtest batch playtests/batches/v7c_weak.json
python -m hotfix_coder.playtest batch playtests/batches/v7c_strong.json
```

## V7D strategist-led scenario

- `v7d_strategist_led` over `fixtures/three_areas`: edit `api/` and `ui/` in parallel while keeping `core/` untouched. Set `harness.eval_strategist_led` true (with `profile: eval` and `eval_enforcement: true`) so the session skips the single-specialist fast path. A successful live run should emit `hotfix_wave_start` and show two builder delegations with disjoint `allowed_paths`. Debrief from `events.jsonl` in the record directory; the scenario brief states the expectation.

```bash
python -m hotfix_coder.playtest run playtests/scenarios/v7d_strategist_led.json
```
