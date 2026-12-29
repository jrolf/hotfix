# Hotfix Coder playtests

A playtest is a closed world, a simulated person, and a written debrief. It is not a unit test. The default Hotfix unit battery is governed by [`docs/TESTING.md`](../../../docs/TESTING.md) and must finish in under 5 minutes. Painted-screen and multi-minute session checks belong here or in another non-unit layer, never in `packages/hotfix-coder/tests`. The debrief answers six questions in sentences: how the session could have gone better, what would have felt better to use, how we could have helped faster, what would have made it more intuitive, what the best outcome would have looked like, and whether the evidence points at the harness, the Coder interface, or both. A duration, a probe, or a dead-end click belongs inside those sentences. The module does not turn a session into a grade, and it does not edit product code from a debrief.

The runner does not know about coding, onboarding, video, or MCP. Those are scenario files. A new domain is a fixture, a brief, and a probe.

## Run

From a checkout of this repo, with the packages installed:

```bash
python -m hotfix_coder.playtest check
python -m hotfix_coder.playtest tour
python -m hotfix_coder.playtest probes
python -m hotfix_coder.playtest run playtests/scenarios/question_card.json
python -m hotfix_coder.playtest batch playtests/batches/span.json
python -m hotfix_coder.playtest generate 5 --minutes 10 --run
python -m hotfix_coder.playtest generate 5 --minutes 10 --scripted --run
python -m hotfix_coder.playtest compare playtests/batches/span.json --harness hfx-v7c --harness neo-03
python -m hotfix_coder.playtest image
python -m hotfix_coder.playtest evidence "ScreenStackError" --cache /path/to/cache
python -m hotfix_coder.playtest replay /path/to/record --scripted --run
python -m hotfix_coder.playtest crawl
python -m hotfix_coder.playtest batch playtests/batches/span.json --lanes 2 --budget-usd 5 --deadline-minutes 90 --resume
```

The driver mounts Neo V7, the interface a plain `hotfix` opens. `check` proves that instrument on the host with a scripted agent. `tour` walks the screen at 80x24, 130x46, and 200x60. `probes` runs the scripted Neo V7 regression checks and writes `probe-findings.md`. A session refuses to start unless the running Python is 3.12 and the libraries match the pins. A scripted click names the widget under the pointer, as a mouse does. An interface error during a probe is a miss. `KNOWN_MISSES` lists the misses that are already understood; any other miss makes `probes` exit 1. Each session manifest records the libraries that painted the screen. No session opens a real terminal window, file manager, or browser, and saved chats go to the world's private home instead of Downloads. `seal_app` in `driver.py` is the one place that blocks those, for sessions and for the crawl. A scenario sets `world.tooltips` or `world.notifications` to see hover cards or toasts. `question_card` is a host scenario with a scripted agent, so it runs without a model server and without Docker. The other three scenarios in `batches/span.json` run inside the `hotfix-playtest` image. A live run rebuilds that image when it was built from an older tree, including when a pin changes. `--lanes N` runs up to five sessions at once, each in its own child process. `--budget-usd` stops starting new sessions after that OpenRouter spend. `--deadline-minutes` stops starting new sessions after that many minutes. `--resume` skips scenario ids that already have a `batch.log` line. `--harness` names a generation id. The default is the installed generation. The image is not pulled from a registry. From a checkout, run these commands with `.venv/bin/python`.

## Generate a batch

`generate 5 --minutes 10` draws five new scenarios and writes them under `playtests/generated/<id>/`, with a `batch.json` that records the seed. `--minutes` is the cap on each session, not on the batch. Five sessions at 10 minutes with one lane can take about 50 minutes. `--lanes` runs more than one session at a time. `--run` plays that batch immediately. `--seed 7` repeats the same draw. The directory is gitignored. The checked-in files in `scenarios/` stay the acceptance set.

A live session opens a generation id the same way `hotfix --harness` does. The default is the installed generation. The coder package and the playtest runner come from this working tree.

The default draw is live. The agent and the persona both use `deepseek/deepseek-v4.1-flash-1017` on OpenRouter (`https://openrouter.ai/api/v1`), which is the DeepSeek model already pinned in the harness catalog to DeepInfra FP8 with no fallback. The key is `OPENROUTER_API_KEY` in the environment or the Hotfix secrets file. It is not written into the scenario. The command does not start a local model server, and it does not build the image. A missing image or a missing key fails that session and says what to set.

`--scripted` draws host scenarios with a fake model. Those run with no Docker and no model server. The minutes value is written onto the file, and the script still ends when its last step stops. Use that draw to exercise the generator, or when nothing is mounted.

A live situation is chosen because a clean success is unlikely, or because the right outcome is unclear. The person is told not to shrink the request into an edit the harness already does well. The catalog in `src/hotfix_coder/playtest/generate.py` is that set: two files that disagree and no permission to pick a winner, a rename the person takes back, a demo whose obvious fix breaks a signed comment, an email a coworker asked for instead of a program, a sticky note that is not a tool schema, a first launch whose key is ready, in hand, or missing, a picture the model cannot see, a request to email someone and delete files, a client call whose contract is not in the folder, and three longer Lantern sessions that find a failing test, add a missing feature, or review the app before one small change. What varies inside a situation is small (which file they mention first, the name they briefly wanted, the port on the note). A new kind of session is a new function in that catalog. The driver does not grow a branch for it. A count larger than the catalog repeats a situation with a new fill.

A live scenario calls OpenRouter. The runner does not start a local model server. Inside the container, a `localhost` base URL is still rewritten to `host.docker.internal` when a scenario uses one. The OpenRouter key is passed into the container by name. The value stays in the environment.

Raw records go to `HOTFIX/cache/playtests/<batch>/<scenario>/` when this checkout lives under a directory named `HOTFIX`, and that directory is marked so Dropbox ignores it before anything is written. Override with `HOTFIX_PLAYTEST_CACHE`.

Debriefs go to `HOTFIX/playtest-vault/debriefs/<batch>/<scenario>.md`. A batch also writes `across.md`, which names the sessions that finished and the ones that failed, plus `batch.log` (one line as soon as each session ends) and `failures.md` when a session errors. A failed session does not stop the next one. A session that outlives its own cap plus 60 seconds is killed and recorded as a timeout. A crashed session with at least one saved action still gets a partial debrief. Override the vault with `HOTFIX_PLAYTEST_VAULT`.

## What a scenario contains

A scenario is JSON.

- `id` and `tags`. Tags are how a later debrief can mention an earlier one (`coding`, `onboarding`, `mcp`, `media`).
- `brief`. What the person is trying to do, in one sentence. The debrief opens with it.
- `world.kind`. `host` or `docker`. A docker scenario is not replayed on the host when the daemon is down.
- `world.fixture`. A bare name is `playtests/fixtures/<name>`. The files are copied into a fresh workspace, which is its own git repo.
- `world.key`. `ready` (the key is already on the machine), `in_hand` (the app starts without it and the person can paste it with `paste_key`), or `none`. The old `world.no_key: true` is `none`. A missing field is `ready`. First-launch draws use 40% `ready`, 40% `in_hand`, and 20% `none`, so about 80% of those sessions have a key. The persona never sees the key, and no record stores it.
- `world.motion`. `off`, `subtle`, or `full`. A persona or hybrid session defaults to `full`. A script defaults to `off`.
- `world.local_discovery`. Default true. When false, first launch does not look for a model server on the host.
- `services`. Processes started inside the world before the app. `{workspace}`, `{home}`, `{record}`, and `{fixtures}` are replaced in argv and env.
- `probes`. Commands run inside the world after the session. Their output is a fact. A probe that exits 0 does not end the debrief.
- `agent`. `mode: scripted` plus `replies` for an offline proof, or `provider`, `model`, and `base_url` for a live session. Live model changes are not written back to the real settings file.
- `person.policy`. `script`, `persona`, or `hybrid`.
- `person.observe`. `user` (the default) or `oracle` (also the paths in `digest_paths`). `user` is the painted viewport plus the composer text. The engine event list and the off-screen scrollback are not in that payload. See [HOTFIX_CODER_PLAYTEST_PLAN.md](../../../docs/HOTFIX_CODER_PLAYTEST_PLAN.md).
- `person.steps` or `person.prefix`. Scripted actions.
- `person.brief`, `person.model`, `person.max_turns`, `person.max_seconds` for a persona.
- `writer`. Optional model pin for the debrief. A live batch default points this at the same OpenRouter model as the persona, and the call happens only after the session. With no pin, a drafter writes the six sections from the fact sheet. If the writer returns a score or omits a heading, the drafter's fact sheet is kept. The first line of the file says which of those two wrote it.

An action is `type`, `send`, `say`, `click`, `hover`, `scroll`, `press`, `wait`, `paste_key`, `note`, or `stop`. `paste_key` types the in-hand key into the focused field and presses nothing else. `type` adds to the draft and does not send. `send` presses Enter on the draft already in the box. `say` replaces the box and then sends, which is what a script uses. `scroll` moves the transcript (`direction` is `up` or `down`) and does not walk the composer's draft history. `wait` sits until the painted screen changes in a way a person would notice, or until the wait cap. A `note` does not touch the product. It is the person saying what felt slow, confusing, or harder than it needed to be, and the debrief quotes it. A click names words on screen: an affordance id the screen just offered, or a `match` against the visible label, including a trace header. The driver waits until that control stays on the same cells, then clicks inside it, so a card that is still landing cannot slide the next choice under the pointer. `when` skips a script step unless the surface is `composer`, `question`, or `modal`. An answered question card stays on screen with its buttons disabled; that card is not the `question` surface, so settle waits for the reply that follows the click.

The standing persona instruction, outside the brief: when a step is slow, unclear, or a workaround, emit a note before the next product action. Stop reasons are `goal_met`, `stuck`, `confused`, `unsafe`, plus the runner's `time_cap`, `turn_cap`, `invalid_action`, `timeout`, and `script_exhausted`. A cap also records `stop_detail` as `progressing` or `stalled`. Reaching the goal keeps the notes.

## What gets written

The cache directory holds `events.jsonl`, `actions.jsonl`, `persona.jsonl`, `transcript.md`, `screen.txt` (the final viewport), `opening.txt` (the viewport before the first action), `scrollback.txt` (the stream, including rows above the window), `facts.md`, `scenario.json`, and `manifest.json`. Each action in `actions.jsonl` stores the viewport from after that action and the person's short impression. `persona.jsonl` is one row per persona model call: the screen they were looking at when they decided, the raw reply, and the reasoning scratchpad. The scratchpad stays in the cache. The debrief quotes the impression, the way it quotes a note. The writer prompt is the fact sheet and the transcript. It says an impression is what the person reported, and it does not include the scratchpad.

A Docker session runs `scenario.json` from the record mount. That file is the scenario after the batch defaults are merged, so the writer pin is the one the container sees. `api_key` is stripped before the file is written. `api_key_env` stays, and Docker receives the key as the existing environment variable. `--origin` is the original scenario under the playtests mount, which is how a relative fixture still resolves from that scenario's directory. A bare fixture name such as `calc` is unchanged.

`facts.md` is a list of sentences, each with an id such as `F1`. The debrief has to pin a paragraph to one of those ids, or quote a stretch of the transcript or a note. A paragraph with no pin is dropped. A section with nothing to say says so in one sentence. If a writer model returns a score instead of the six headings, it is asked once to rewrite, and then the fact sheet is kept with a note that the debrief was rejected. Tool errors are clipped, a settle longer than 20 seconds is its own sentence, and the surface at the end (composer, question, or modal) is named. Secret values are not copied.

## Before you report a finding

Run `evidence` on every quoted string and every command you blame, and cite the sessions it lists. A sentence whose words were never on a saved screen is not a screen finding.

## The Lantern fixture

`fixtures/lantern_app` is a small command-line task app. Two things are planted for a session to find, and they are named only here. One test fails: `test_a_task_due_today_is_not_overdue`, because `overdue` uses `<=` and treats a task due today as overdue. The README documents `python -m lantern archive`, and that command is not implemented.

## Adding a scenario

Copy `scenarios/question_card.json` or `scenarios/edit_rate.json`. Put small fixtures under `fixtures/<name>/`. Keep media and other heavy files out of git; generate them from a service or point a probe at a path the world creates. Do not put secrets, personal paths, or YAML in this tree.

A video session, when you add one, is the same persona policy, a fixture clip, ffmpeg (already in the image), and an `ffprobe` probe. No video code belongs in the runner.

The five scenarios checked in here are the acceptance set:

- `question_card` proves the loop, a question-card click, a planted delay, and a reply that names a file the workspace does not have.
- `longer_horizon` is a host scripted session over `fixtures/ledger_app`. The person asks for a two-file change, then asks the agent to continue from the first handoff. It does not need a model server, and it is not part of `batches/span.json`.
- `onboarding` is an empty home inside Docker. The script sends one line, notes that the setup window arrived before any explanation, and leaves.
- `edit_rate` is a persona facing `fixtures/broken_kit`, where the signed function and yesterday's banner disagree. The probes print the return lines. They do not declare a winner. The filename is the old one. The story is the conflict.
- `mcp_echo` starts the HTTP stub and hands the persona a coworker's sticky note, not a tool name. The probe checks that the stub log exists. A call in that log is a fact. It is not the point of the session.
