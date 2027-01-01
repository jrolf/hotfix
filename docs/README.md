# Hotfix Architecture, Forensics, and Design Lineage (`docs/`)

Engineering design specifications, empirical `SAGE` benchmark forensics, and the `Hotfix V5` (`0.6.0`) roadmap for [`jrolf/hotfix`](../README.md).

The governing rule for harness generations is [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md). Read that document before creating, preserving, scoring, shipping, or switching a generation. A generation is a folder, not a git branch.

The governing rule for unit tests is [`TESTING.md`](TESTING.md). Read that document before writing, converting, deleting, or claiming coverage from a Hotfix unit test. The live three-package `unittest discover` battery must finish in under 5 minutes.

The governing rule for library versions is [`DEPENDENCIES.md`](DEPENDENCIES.md). Read that document before changing a pin, a Python version, or the way a release checks an install.

The opt-in flight recorder is [`HYPERLOG.md`](HYPERLOG.md). Ordinary launches record nothing. A person turns Hyperlog on, reproduces a failure, and sends one local zip.

## Harness generations

A generation is a complete Hotfix harness. `develop` is the development line. Short-lived feature branches are fine for active work and merge back into `develop`. Every preserved generation lives as a frozen folder under [`generations/<id>`](../generations/README.md) on `develop`. The registry, [`hotfix_harness/data/generations.json`](../packages/hotfix-harness/src/hotfix_harness/data/generations.json), lists every generation a release ships and names the default. The full rule, including why a generation is never a long-lived branch, is [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md).

- `neo-04a` - **NEO-04A**. NEO-03A plus every capability in [`HARNESS_MANIFEST.md`](HARNESS_MANIFEST.md). A frozen folder.
- `neo-04b` - **NEO-04B**. A working folder: NEO-04A with the eval request frame and clone rule of NEO-03A. Scored on SAGE-50 against NEO-03A; not frozen. Not the default.
- `neo-05` - **NEO-05**. A second working folder: NEO-04B with every behavioral setting on one parameter surface. Not the default.
- `neo-05a`, `neo-05b`, and `neo-05c` - **HFX-SPARK**, **HFX-FLAME**, and **HFX-BLAZE**. Profile variants forged from `neo-05`. The tier names `hfx-spark`, `hfx-flame`, and `hfx-blaze` resolve to these ids.
- `neo-06` - **NEO-06**. A third working folder: NEO-05 with doubt-triggered branching and a blind referee. Not the default.
- `neo-06a`, `neo-06b`, and `neo-06c` - Spark, Flame, and Blaze for the 06 series. Profile variants forged from `neo-06`. `neo-06b` is the default. The tier names still resolve to the 05 variants.
- `neo-03a` - **NEO-03A**, the convergence clock generation NEO-04A is built on.
- `neo-01c`, `neo-01f`, `neo-03c`, and `neo-03d` - the other shipped generations, each a frozen folder. They pin and switch like the default.
- The installed package declares `hotfix-host`. That tree is the host library the interface imports. It is not a picker choice. Retired generations live in the private lab repository.

Later generations never land on `develop` as edits to the shared harness. They ship beside the installed tree so they can be evaluated against it on equal terms. A generation becomes the default only after it beats the current default on `SAGE-50-V1` by the North Star score.

### The pin

Exactly one generation is pinned at a time: `default_harness` in `~/.hotfix/settings.json` holds its id, and a plain `hotfix` launch runs it. Ids are absolute (`neo-01c` means NEO-01C whichever generation is asking), and every spelling of the default that older releases wrote (`latest`, `hotfix`, `default`, an empty value) reads as `neo-04a`. A pin that names a generation this release no longer ships falls back to the default. All writers go through one function, `generations.save_harness_pin`, so the CLI, both TUIs, `/harness`, and RPC store the same spelling.

```text
hotfix generation list                   every generation and local build; * is the pin, > is running now
hotfix generation use neo-01c            pin NEO-01C, so a plain `hotfix` runs it from now on
hotfix generation use default            pin the default (NEO-04A) again
hotfix --harness neo-01f                 one launch on the frozen NEO-01F folder; the pin is unchanged
```

Inside the TUI, the badge beside the Hotfix Coder name shows the running generation. Clicking it, typing bare `/harness`, or Settings > Model > Switch harness... opens a picker of the same rows. Choosing a row pins it, so it is also what the next launch runs. If it is not the harness running now, the session is saved and resumes in the chosen one at once, in the same window. `/harness neo-01c` does the same from the prompt. The classic interface's picker (`Ctrl+O`) and RPC `switch_harness` exec the chosen build instead.

Before that other harness starts, Hotfix fills in the connection details a frozen folder cannot see on its own, then checks that the folder can reach the model you are using. Cerebras, Groq, and a local MLX server keep working after the switch. If the chosen harness cannot use the current model, Hotfix says so and stays on the harness that is already running.

### How a generation runs

The installed package is the host library. Every shipped generation runs from its own folder, `~/.hotfix/versions/hotfix-<gen>` (for example `hotfix-neo-03a`), never as an edit to the installed harness. Harness, coder, studio, and harness tests all come from one frozen generation folder (or from one git commit while a generation is still being built), so the folder is a complete, internally consistent build with its own `bin/hotfix`. Two terminals can run two generations at once.

The default full-screen `hotfix` (Neo V7) is the exception to "the folder runs itself": it stays on screen and runs the folder's harness in a child process, so every registered generation is used through the current interface. On that path Coder attaches a hidden environment notice when it loads a harness and again when the harness, model, or thinking level changes, so the agent can see the live configuration. The person does not see that notice. Every other surface execs the folder's `bin/hotfix`. [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md) section 3.2 has the rule.

The folder comes from one of two places:

- **A release bundle.** Every PyPI release carries every registered generation that is not the installed package. For each of those ids, `scripts/release.py` reads `generations/<id>/` on the release checkout, verifies `GENERATION.json` and `source_hash`, checks identity and forbidden tokens, and packs the tree into `hotfix_coder/generations/<id>.tar.gz` inside the `hotfix-coder` wheel (see [its README](../packages/hotfix-coder/src/hotfix_coder/generations/README.md)), and with `--tag` tags the release commit `gen/<id>/v<version>`. The live tree's suites are the release tests. A frozen folder is hash-verified, so the release does not re-run suites that cannot be edited after the folder is written. The first time someone pins or switches to that generation, Hotfix unpacks the bundle into the folder; after an upgrade it replaces a folder left by an earlier release. The folder is a cache, and deleting it is safe.
- **A git checkout.** `hotfix generation forge neo-01c --ref <commit>` builds the folder from a git ref (`--repo`, `--force`), and `hotfix generation test neo-01c` runs its self-check and unit tests. This is how a developer runs an exact commit, or a generation no release ships yet. A folder forged from git is left alone by the bundle refresh. After the generation is frozen, evals and later releases use the committed folder. Live-package unit tests follow [`TESTING.md`](TESTING.md).

The rules that keep generations separate:

- **A folder is what it says it is.** The forge and the bundle unpacker both refuse a tree whose `HARNESS_ID` is not the requested id, so each generation sets its own identity (`neo-01c` declares `NEO-01C`). The banner, the Zone 2 identity block, `introspect_self`, and turn telemetry all report the generation that actually ran.
- **Only a verified build runs.** A bundle was hash-verified by the release gate; a forged folder must pass `generation test`. An explicit `--harness` that cannot run is an error; a stale or broken pin prints a warning and starts the default, or the installed host if that default cannot start, so a pin can never lock anyone out. `generation` commands always run in the installed Hotfix for the same reason.
- **The installed Hotfix decides what runs.** A process inside a folder never re-execs into another folder. Switching from inside one execs that folder's `bin/hotfix-home`, which drops the folder from `PYTHONPATH` and runs the installed Hotfix, which then launches the new pin. One folder never runs another folder's code.
- **The pin governs `hotfix`, the interactive client.** The headless `hotfix-harness` entry point always runs the installed harness; eval runners pick a build explicitly through the forge.

### Frozen folders for evals and releases

Every generation that is scored or shipped has a frozen copy under [`generations/<id>`](../generations/README.md): the full `packages/` tree plus a `GENERATION.json` that records the version, identity, source commit, and `source_hash`. `forge_from_generation_folder` verifies a folder and builds the same side-by-side build from it on any machine, and `scripts/freeze_generation.py` writes one from a git ref or from an older build folder. The eval harness and `scripts/release.py` build from these folders and never from the working tree or a version branch, so a refresh rebuilds identical bytes and cannot swap in another generation's code. A frozen folder is never edited in place; a change is a new frozen folder.

### Adding a generation (the V7D recipe)

```text
git checkout -b feat/hfx-v7d             short-lived feature branch from develop, or work on develop
edit hotfix_harness/__init__.py          HARNESS_GENERATION = "HFX-V7D", HARNESS_ID = "hfx-v7d"
hotfix generation forge hfx-v7d          build the folder from the working ref
hotfix generation test hfx-v7d           must pass before it can run
hotfix --harness hfx-v7d                 try it; an unregistered generation shows as "local" in the picker
```

To preserve it, merge the feature branch into `develop` and write the frozen folder: `python3 scripts/freeze_generation.py hfx-v7d --ref develop`. To ship it, add a row to `data/generations.json` on `develop` (`"status": "experimental"`) and release: the bundle step packs `generations/hfx-v7d/` like the others. It becomes the default only by beating the installed generation on `SAGE-50-V1`; then its identity becomes the installed `HARNESS_ID`, the registry's `default` moves to it, and the previous id stays in the registry and launches from its frozen folder.

## Current guides

- [`ARCHITECTURE.md`](ARCHITECTURE.md) - The live harness design: stage clock, context zones, verification, and how a turn runs.
- [`LOCAL_MODELS_AND_QWEN.md`](LOCAL_MODELS_AND_QWEN.md) - Local inference and Qwen presets.
- [`MODEL_CERTIFICATION.md`](MODEL_CERTIFICATION.md) - A provider is connected only after a model answers the wake question.
- [`MODES.md`](MODES.md) - The interactive modes.
- [`ROUTINES.md`](ROUTINES.md) - Saved agent work that runs on demand, on a schedule, or after another routine.
- [`SERVER.md`](SERVER.md) - The opt-in Hotfix server: Telegram text chat, limits, and the `hotfix server` command.
- [`NEO_FAMILY.md`](NEO_FAMILY.md) - The NEO harness family and its frozen folders.
- [`TERMINOLOGY.md`](TERMINOLOGY.md) - What family, series, cell, slice, auto-clone, and stage mean, and which older window, wave, and width phrases they replace.
- [`HARNESS_MANIFEST.md`](HARNESS_MANIFEST.md) - What every default harness must do, and how one is approved.
- [`TESTING.md`](TESTING.md) - Unit-test doctrine. The live three-package battery must finish in under 5 minutes.
- [`HYPERLOG.md`](HYPERLOG.md) - Opt-in flight recorder. A person reproduces a failure and sends one local zip.
- [`LEAN_INSTALL.md`](LEAN_INSTALL.md) - One-generation install for serverless and other small runtimes. `hotfix generation pack` wrote a layer zip for all 29 registered generations on 2026-12-24. The `neo-03a` wheel installed in a clean Python 3.12 container and passed `--self-check --bare`.

Historical plans, certification readouts, and the earlier conversation and cost studies are kept outside this repository. The frozen folders under `generations/` are the runnable record of each generation from HFX-V7A onward.
