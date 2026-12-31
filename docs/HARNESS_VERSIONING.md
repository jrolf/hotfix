# Harness Versioning

Status: governing rule for every Hotfix harness generation.
Scope: development, preservation, evaluation, release, and interactive switching.
Read this before creating a generation, scoring one, shipping one, or changing how Hotfix chooses which harness runs.

A harness generation is a complete, named Hotfix tree that can be summoned, tested, compared, and run beside every other generation. The durable home of a preserved generation is a folder. Git records history. Git branches carry unfinished work. They are not the identity of a harness, and they are not how a person or an eval chooses which harness runs.

This document exists so that distinction stays intact. The rest of the generation machinery is described operationally in [Harness generations](README.md#harness-generations), [`generations/README.md`](../generations/README.md), and [`hotfix_harness/generations.py`](../packages/hotfix-harness/src/hotfix_harness/generations.py). Those pages tell you which command to run. This page tells you what must remain true after the command finishes.

## 1. Three names that must never be collapsed

Hotfix uses three different versioning axes. Collapsing any two of them is how the repository loses coherence.

| Axis | What it names | Example | Where it lives | What it is allowed to move |
| --- | --- | --- | --- | --- |
| Package version | The release of the three Python packages | `0.15.1` | `pyproject.toml` and `__version__` | By the smallest step. `0.18.1` becomes `0.18.2`, and `0.18.9` becomes `0.19.0`. |
| Harness generation | The complete agent design a person or an eval is running | `hfx-v7a`, `HFX-V7A` | `HARNESS_ID` / `HARNESS_GENERATION` in `hotfix_harness/__init__.py` | Only when that generation's own tree changes |
| Git ref | A commit, tag, or short-lived branch used while work is in flight | `develop`, `feat/hfx-v8b` | Git | Continuously, until the work lands |

A package version can ship several generations at once. NEO-03A is the default, and the other four shipped NEO generations run from pinnable frozen folders. The installed package remains the host library the interface imports. A generation can keep the package version it was preserved with after `develop` has moved on. A git branch can contain unfinished work for a generation that does not yet have a frozen folder. None of those facts makes the branch the generation.

The pin in Hotfix Coder stores a generation id, such as `neo-01c`. It does not store a branch name, a worktree path, or a package version. That is the user-facing proof that generations are identities, not git locations.

## 2. Why a preserved generation is a folder

A generation has to satisfy four requirements at once.

1. **Summonable.** A person, a test, or an eval must be able to run V7B next year without reconstructing a vanished branch tip.
2. **Comparable.** A SAGE cell that claims to measure `hfx-v7b` must run the same bytes on every machine. A moving branch cannot promise that.
3. **Side by side.** Two terminals, or two eval cells, must be able to run two generations at the same time. A checkout can occupy only one branch.
4. **Switchable.** Hotfix Coder must be able to pin or launch a generation from settings, `/harness`, or `--harness`, without asking anyone to change git state.

A folder is the object that satisfies all four. A branch satisfies none of them cleanly. A branch moves when someone commits. A branch cannot be executed by a settings pin. A branch cannot sit beside another branch inside one process. A branch that is deleted, renamed, or left behind on a laptop takes the generation with it.

The frozen folder is therefore the preserved generation. The runnable folder under `~/.hotfix/versions/` is a cache of that generation for one install. The git commit is provenance recorded in `GENERATION.json`. Provenance is useful. It is not the artifact.

This is the same distinction evaluation already depends on. A scored cell is evidence about a generation only when the bytes that ran are the bytes the folder records. `source_hash` in `GENERATION.json` is that claim. A branch name cannot be that claim, because a branch name does not name bytes.

## 3. The folder kinds

There are three folders in this design. They look similar and they do different jobs.

### 3.1 The frozen generation folder

`generations/<id>/` on `develop` is the preserved generation. It holds the complete `packages/` tree that generation ran, plus `GENERATION.json`.

Current preserved folders on `develop` are the six frozen generations: `neo-01c`, `neo-01f`, `neo-03a`, `neo-03c`, `neo-03d`, and `neo-04a`. At most one folder may carry `"working": true` in its `GENERATION.json`, marking a generation still under active change, except that the owner ruled on 2026-12-29 that `neo-05` may be a second working folder until the 05 series is decided, and on 2026-12-30 that `neo-06` may be a third working folder until the 06 series is scored. `neo-04b` stays working. The default is `neo-06b`. Each working folder is edited in place and re-stamped with `python3 scripts/restamp_generation.py <id>` after each edit. A working folder may be scored only at a stamped hash, and a later freeze with `--from-packages` keeps that hash, so the score stays valid. `scripts/freeze_generation.py` ends that state. Every earlier frozen folder is kept outside this repository. The registry names `neo-06b` as the default and lists the frozen folders, the three working folders, the three `neo-05` variants, and the three `neo-06` variants as pinnable. A tier name (`hfx-spark`, `hfx-flame`, `hfx-blaze`) is a pointer the pin may store; launch resolves it to the generation the registry names. A generation can be preserved and scored without being shipped in the picker of every install. Shipping is a registry decision. Preservation is a folder.

Rules for a frozen folder:

- Write it with `python3 scripts/freeze_generation.py <id> --ref <commit-or-develop>`, `--from-folder` for a forged build, or `--from-packages` for a `packages/` staging tree.
- Never edit it in place. `read_generation_folder` refuses a tree whose bytes no longer match `source_hash`.
- A change is a new frozen folder with a new hash, written only after the new bytes exist on a commit or in a forged build.
- Do not merge a frozen folder back into the shared harness. The folder is a copy of a generation, not a second development line.
- Evals and releases read this folder. They do not read a working tree, and they do not check out a generation branch.

### 3.2 The runnable side-by-side folder

`~/.hotfix/versions/hotfix-<gen>` is the folder a launch actually executes. Every shipped generation runs from its own folder, with its own `bin/hotfix`, harness, coder, studio, and tests. The installed package is the host library. It runs in process only when the registry lists its id, or as the last resort when the default folder cannot start.

That folder is filled from one of two sources:

- a release bundle unpacked from the installed `hotfix-coder` wheel, which `scripts/release.py` packed from `generations/<id>/`;
- a local forge, `hotfix generation forge <id> --ref <commit>`, used while a generation is still being built or when a developer wants one exact commit.

One surface runs a folder's harness without running its interface. The installed Neo V7 TUI, the default full-screen `hotfix`, keeps itself on screen and hosts the chosen generation's harness in a child process: the same Python, with the folder's source first on `PYTHONPATH`, running `hotfix_coder/engine_host.py`. The child imports only that folder's `hotfix_harness`, so two trees never share a process, and it must report the requested `HARNESS_ID` in its `hello` reply or the launch or switch is refused. A forged experiment build reports its parent's id, so it is exempt from that one check. On that Neo V7 path, Coder attaches a hidden environment notice to the first user turn, and again when the harness, model, or thinking level changes, so the hosted agent can see the live configuration without a prefix rewrite. The person does not see that notice. Headless, `--mode json`, `--mode rpc`, `--repl`, `--classic`, `--tui`, and `--team` runs still exec the folder's own tree, interface included, and so does a process that is already inside a folder. SAGE evals do not use this Coder host path.

The runnable folder is a cache. Deleting it is safe. The next pin or launch rebuilds it from the bundle or from the frozen folder. A folder forged from git is left alone by the bundle refresh, because it may be a development build that no release ships yet.

### 3.3 The eval build folder

`sage-bench` forges a runnable build from the frozen folder into its own forge home, then launches that build. The eval resolver verifies `GENERATION.json`, rebuilds when the cached hash differs, and records `generation_id` and `generation_source_hash` on the trial. A refresh can only rebuild the same bytes. That is what makes a generation sweep a comparison of harnesses rather than a comparison of whatever happened to be checked out.

## 4. What git is for

`develop` is the development line and the only source of truth for the shared repository. `main` is production. A release is cut from that line.

Short-lived feature branches are allowed. They exist so unfinished work can be reviewed and tested. They merge back into `develop`. After the merge, the branch has done its job.

A generation may be developed on such a branch. The branch is scaffolding. When the generation is worth keeping, its bytes are written into `generations/<id>/` on `develop`. After that, the generation can be deleted from every branch list and still be summoned.

Do not keep `v7b`, `v7c`, `v7d`, `v8a`, or any later variant as a long-lived home for a generation. Do not tell a later agent to park a generation on its own branch, to merge `develop` into that branch forever, or to refuse merging generation work into `develop`. Those instructions were a temporary parking scheme. They split the repository into several moving truths, made releases depend on branch ancestry, and taught tools to look for a generation in git rather than in a folder. The frozen folders already hold those generations. The branches are retired.

Git tags of the form `gen/<id>/v<version>` may still be written at release time. A tag is a bookmark on the release commit. It is not the generation, and it is not a substitute for the folder.

## 5. Identity, the pin, and Hotfix Coder

Every generation tree declares its own identity:

```text
HARNESS_GENERATION = "HFX-V7B"
HARNESS_ID = "hfx-v7b"
```

Ids are absolute. `hfx-v7b` means V7B whichever tree is asking. That is what lets a session running inside the V7B folder switch back to V7A. The forge and the bundle unpacker both refuse a tree whose `HARNESS_ID` is not the requested id, so a folder named for one generation cannot quietly run another.

Exactly one generation is pinned. `default_harness` in `~/.hotfix/settings.json` holds that id. A plain `hotfix` launch runs the pin. Older spellings of the default (`latest`, `hotfix`, `default`, empty) read as `neo-04a`. Every registered id runs from its frozen folder. A pin that names a generation this release no longer ships falls back to the default. An id is a generation when it starts with `hfx-` or is a registry row (`generations.is_generation_id`), which is how `neo-01a` pins and launches like any other. `generations.save_harness_pin` is the only writer, so the CLI, both TUIs, `/harness`, Settings, and RPC store the same spelling.

A person changes the running harness in Hotfix Coder without touching git:

```text
hotfix generation list                   every generation and local build; * is the pin, > is running now
hotfix generation use neo-01c            pin NEO-01C, so a plain hotfix runs it from now on
hotfix generation use default            pin the default (NEO-03A) again
hotfix --harness neo-01f                 one launch on the frozen NEO-01F folder; the pin is unchanged
```

Inside the TUI, bare `/harness` or Settings > Model > Switch harness... opens the same rows. The badge beside the Hotfix Coder name shows the running generation and opens the same rows. Choosing a row pins it. If that row is not the harness running now, the session is saved and resumes in the chosen generation. In Neo V7 that happens in the open window: the new harness starts while the old one stays in use, the pin moves only after it has started, and a harness that cannot start leaves everything as it was. `/harness hfx-v7b` does the same from the prompt. The classic interface picker and RPC `switch_harness` use `engine.switch_harness`, which saves the session and execs the chosen build.

A switch carries the saved conversation, the model, the mode, and the thinking level. The transcript is redrawn from the saved messages, so tool rows and diff cards from earlier turns are not redrawn, and a pasted key that was never saved stays with the harness that received it. A tree older than the current mode names takes the older name for the same intent (`coder` is `agent`, `planner` is `plan`); a mode with no older name becomes the read-only `ask`.

Before a folder starts, the installed Hotfix completes the shared catalog and checks the route. `complete_saved_providers` copies the packaged endpoint, protocol, key slot, name, and compat into `~/.hotfix/models.json` for providers the person already saved, because a frozen folder reads that file and not the installed catalog. `prepare_generation_route` then asks whether that folder can reach the current provider. A harness that cannot is refused with the reason, and the current harness stays in use. The switch carries the raw provider and model ids from the session config, not a rewritten display id.

Launch resolution is deliberately strict:

- The installed Hotfix decides what runs. A process already inside a generation folder never re-execs into another folder and never hosts one. Switching from inside one returns through that folder's `bin/hotfix-home` to the installed Hotfix, which then launches the new pin.
- An explicit `--harness` that cannot run is an error. A stale pin prints a notice and starts the default. If that default cannot start, the installed host runs, so a pin cannot lock anyone out.
- A registry row lists in `host_modes` the launch modes its frozen tree refuses. The five NEO folders list `rpc` and `team`. When the pin decides the launch, those modes run on the installed host with a notice. An explicit `--harness` is never redirected.
- Only a verified build runs. A release bundle was hash-verified and packed by the release gate. A forged folder must pass `hotfix generation test`. Live-package unit tests follow [`TESTING.md`](TESTING.md). A frozen folder keeps the tests it shipped with. The release gate does not re-run those historical suites. The live `hotfix generation test` hang ceiling is 12 minutes.
- The headless `hotfix-harness` entry point always runs the installed harness. Eval runners pick a build explicitly through the forge.

The pin is a product setting. It is how a person chooses a generation. It is not a git operation.

## 6. How a new generation is made, kept, shipped, and promoted

Develop the generation on `develop` or on a short-lived feature branch. Give it its own identity. Build a runnable folder and test it. Try it from Hotfix Coder. Preserve it as a frozen folder. Ship it only if the registry should offer it. Promote it to default only if it beats the installed generation on `SAGE-50-V1`.

```text
# MAKE AND TRY
Start from develop, or from a short-lived feature branch that will merge back.
Set HARNESS_GENERATION and HARNESS_ID in hotfix_harness/__init__.py.
Build a runnable folder with hotfix generation forge <id>.
Require hotfix generation test <id> to pass.
Launch it with hotfix --harness <id>. An unregistered generation appears as local in the picker.

# KEEP
Merge the feature branch into develop.
Write the frozen folder with python3 scripts/freeze_generation.py <id> --ref develop.
Confirm tests/test_frozen_generations.py accepts the folder.

# SHIP
Add a registry row on develop with status experimental.
Require python3 scripts/check_hosted_generations.py --build-bundles to pass for it.
Release. scripts/release.py packs generations/<id>/ into the hotfix-coder wheel.

# PROMOTE
Keep the installed generation as the default until the new generation beats it on SAGE-50-V1 by the North Star score.
Then set HARNESS_ID to the new id and move the registry default to it. The previous id stays in the registry and launches from its frozen folder.
```

A registry row is a promise that the current interface can run that generation. The engine contract is the set of `SessionEngine` members in `engine_host.ENGINE_MEMBERS`, plus `session_factory.build_session`. `tests/test_frozen_generations.py` refuses a registered folder that lacks the required core of that contract, and `scripts/check_hosted_generations.py` opens every registered generation for real. A new member the interface needs from a harness is guarded with `hasattr` so older folders keep working; frozen folders are never edited to add it.

Later generations do not land on `develop` as edits to the shared built-in harness while they are still experimental. They live beside the installed host so they can be evaluated against it on equal terms. The registry default is `neo-04a`.

## 7. Invariants an agent must keep

1. Read this document before creating, parking, scoring, shipping, or switching a harness generation.
2. Treat `develop` as the development line. Use a short-lived feature branch only for unfinished work, and merge that work back.
3. Preserve every generation that must remain runnable as `generations/<id>/` on `develop`.
4. Resolve a scored or shipped generation from that frozen folder, never from a branch tip, a worktree, or a dirty working tree.
5. Never edit a frozen folder in place. Write a new frozen folder when the bytes change.
6. Never give a generation its own long-lived git branch, worktree policy, or merge rule.
7. Never change Hotfix Coder's harness by checking out git. Change the pin, the `--harness` flag, or the `/harness` picker.
8. Keep package version, generation id, and git ref as separate names in docs, commands, telemetry, and eval records.
9. Keep the registry default on the generation a fresh install runs, currently `neo-04a`. A generation becomes that default only after it beats the current default on `SAGE-50-V1`. `neo-04a` is the one exception, made by the owner on 2026-12-26: it is `neo-03a` plus the manifest capabilities. Its eval prompt, tool names and order, collect-before-reply rule, and instruction cap differ from `neo-03a`, so earlier scores do not carry over; it is scored right after it is frozen.

A generation whose `GENERATION.json` names `eval_frame_parent` must send a scored session the same prompt, tool declarations, and clone rule as that parent, except for parts listed in `eval_frame_changes`; `scripts/check_manifest.py` renders both with `scripts/render_eval_frame.py` and refuses a drift. A generation whose `GENERATION.json` names `interactive_frame_parent` must keep every parent interactive tool, and any interactive setting that differs from the parent must be listed in `interactive_settings_changes`; `scripts/check_manifest.py` renders both with `scripts/render_interactive_frame.py`. Interactive posture belongs in the interactive frame, never in the shared eval frame. A `neo-05` variant is forged from `generations/neo-05/` and stamped with `scripts/stamp_variant.py`. `scripts/freeze_generation.py --variant <id>` writes a frozen folder for one variant when the owner asks; it is not a second source tree.

No generation from `neo-04a` onward may be the default or be frozen without a complete `MANIFEST_RECORD.json` in its folder; `scripts/release.py` and `scripts/freeze_generation.py` run `scripts/check_manifest.py`. The installed package may stay an unlisted host until a later change rebases it.
10. If an older document, comment, or script still says a generation lives on branch `v7b` or `v7c`, that text is stale. Follow this document, then correct the stale text.
11. Call a preserved generation a frozen folder. Write it with `scripts/freeze_generation.py`. Never give that folder a second name. Live names, docs, comments, and commands use frozen-folder language only, in every spelling. If an older document, comment, or script still uses a retired copy-name, that text is stale. Follow this document, then correct the stale text. Frozen folders keep the bytes they shipped with and are never edited in place to rewrite old wording.
12. Keep live-package unit tests inside the doctrine in [`TESTING.md`](TESTING.md). A generation self-check may run that generation's own battery. It does not authorize Textual pilots, scripted RPC conversations, or other expensive checks in the live default gate.
13. Register only a generation the current interface can host, and never give the interface or `engine_client.py` a special case for one generation id.
14. Every generation from `neo-04a` onward ships the skill loader (`hotfix_harness/prompt/skills.py`), and its interactive session reads the `skill_dirs` setting. That is how Hotfix Coder layers its own skills onto whichever harness is running. `tests/test_generation_folders.py` refuses a later folder without it. Bare sessions load no skills. An eval session loads only the skills shipped inside the harness that are not marked `interactive_only`, never the client's, the person's, or a project's; changing one of those skills changes the eval prompt and needs a new SAGE run.

## 8. Mistakes this design is built to prevent

These are the failure modes that made the folder model necessary. An agent that recreates any of them has left the path.

- Parking V7B on branch `v7b` and treating that branch as the generation.
- Checking out a generation branch in order to score it, then discovering later that the branch moved.
- Editing `generations/hfx-v7b/` to "just fix one file" and thereby changing the bytes a published cell already measured.
- Trying a new generation by editing the built-in V7A harness in place, so the default and the experiment become the same tree.
- Asking a person to switch harnesses by changing git branches.
- Recording an eval result against a generation id while the process actually imported another tree.
- Keeping a worktree per generation as the way to compare them, instead of forging each frozen folder into its own runnable directory.

The coherent future state is one development line, many preserved folders, one pin, and a Hotfix Coder setting that chooses among those folders. Anything that makes a generation depend on a branch name is a step backward.

## 9. Where the machinery lives

- Registry: [`packages/hotfix-harness/src/hotfix_harness/data/generations.json`](../packages/hotfix-harness/src/hotfix_harness/data/generations.json)
- Pin, listing, launch, bundle unpack, and the route check before a folder starts: [`packages/hotfix-harness/src/hotfix_harness/generations.py`](../packages/hotfix-harness/src/hotfix_harness/generations.py) (`prepare_generation_route`)
- Completing the shared catalog a frozen folder reads: [`packages/hotfix-harness/src/hotfix_harness/llm_factory.py`](../packages/hotfix-harness/src/hotfix_harness/llm_factory.py) (`complete_saved_providers`)
- Frozen-folder read and forge: [`packages/hotfix-harness/src/hotfix_harness/ext/version_forge.py`](../packages/hotfix-harness/src/hotfix_harness/ext/version_forge.py)
- Hosting another generation under the installed interface: [`packages/hotfix-coder/src/hotfix_coder/engine_host.py`](../packages/hotfix-coder/src/hotfix_coder/engine_host.py) (child process) and [`engine_client.py`](../packages/hotfix-coder/src/hotfix_coder/engine_client.py) (`open_engine`, `RemoteEngine`)
- Open every registered generation: [`scripts/check_hosted_generations.py`](../scripts/check_hosted_generations.py)
- Write a frozen folder: [`scripts/freeze_generation.py`](../scripts/freeze_generation.py)
- Pack release bundles from frozen folders: [`scripts/release.py`](../scripts/release.py)
- Folder layout and `GENERATION.json`: [`generations/README.md`](../generations/README.md)
- Release bundle layout: [`packages/hotfix-coder/src/hotfix_coder/generations/README.md`](../packages/hotfix-coder/src/hotfix_coder/generations/README.md)
- Operational commands and picker behavior: [Harness generations](README.md#harness-generations)
- Eval consumption of frozen folders: the companion `sage-bench` document `evals/EVAL_EXECUTION_PROTOCOL.md`, section 4c

When those pages and this one ever disagree, this page is the rule for what a generation is and where it lives. Then repair the other page.
