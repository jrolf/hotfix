# Hotfix Architecture, Forensics, and Design Lineage (`docs/`)

Engineering design specifications, empirical `SAGE` benchmark forensics, and the `Hotfix V5` (`0.6.0`) roadmap for [`jrolf/hotfix`](../README.md).

The governing rule for harness generations is [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md). Read that document before creating, preserving, scoring, shipping, or switching a generation. A generation is a folder, not a git branch.

The governing rule for unit tests is [`TESTING.md`](TESTING.md). Read that document before writing, converting, deleting, or claiming coverage from a Hotfix unit test. The live three-package `unittest discover` battery must finish in under 4 minutes.

## Harness generations

A generation is a complete Hotfix harness. `develop` is the development line. Short-lived feature branches are fine for active work and merge back into `develop`. Every preserved generation lives as a frozen folder under [`generations/<id>`](../generations/README.md) on `develop`. The registry, [`hotfix_harness/data/generations.json`](../packages/hotfix-harness/src/hotfix_harness/data/generations.json), lists every generation a release ships and names the default. The full rule, including why a generation is never a long-lived branch, is [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md).

- `hfx-v7c` - **V7C**, the installed harness on `develop`. A plain launch runs this tree and reports `HFX-V7C`.
- `hfx-v7a` through `hfx-v7h`, and `hfx-v8a` through `hfx-v8f` - pinnable frozen folders. The registry lists each one. Pinning any id other than `hfx-v7c` runs that folder.
- `neo-01a` - **NEO-01A**, the first NEO family member. Certified on `SAGE-50-V1` Qwen 4 at hash `23910959`. Frozen folder `generations/neo-01a`. Family: [`NEO_FAMILY.md`](NEO_FAMILY.md). It pins and switches like any other registered generation.
- `neo-01b` through `neo-01f`, `neo-02` through `neo-02d`, and `neo-03`, `neo-03a`, `neo-03b`, `neo-03d` - later NEO members, each a frozen folder registered as experimental. They pin and switch like any other registered generation.

Later generations never land on `develop` as edits to the shared harness. They ship beside the installed tree so they can be evaluated against it on equal terms. The next promotion is two edits: set `HARNESS_ID` to the new id, and move `default` in `generations.json`. The previous id stays in the registry and launches from its frozen folder.

### The pin

Exactly one generation is pinned at a time: `default_harness` in `~/.hotfix/settings.json` holds its id, and a plain `hotfix` launch runs it. Ids are absolute (`hfx-v7b` means V7B whichever generation is asking), and every spelling of the default that older releases wrote (`latest`, `hotfix`, `default`, an empty value) reads as `hfx-v7c`. So an upgrade keeps an explicit choice, and everyone who never chose lands on V7C. All writers go through one function, `generations.save_harness_pin`, so the CLI, both TUIs, `/harness`, and RPC store the same spelling.

```text
hotfix generation list                   every generation and local build; * is the pin, > is running now
hotfix generation use hfx-v7b            pin V7B, so a plain `hotfix` runs it from now on
hotfix generation use default            pin the default (V7C) again
hotfix --harness hfx-v7a                 one launch on the frozen V7A folder; the pin is unchanged
```

Inside the TUI, the badge beside the Hotfix Coder name shows the running generation. Clicking it, typing bare `/harness`, or Settings > Model > Switch harness... opens a picker of the same rows. Choosing a row pins it, so it is also what the next launch runs. If it is not the harness running now, the session is saved and resumes in the chosen one at once, in the same window. `/harness hfx-v7b` does the same from the prompt. The classic interface's picker (`Ctrl+O`) and RPC `switch_harness` exec the chosen build instead.

### How a generation runs

V7C is the installed package. Every other generation runs from its own folder, `~/.hotfix/versions/hotfix-<gen>` (for example `hotfix-v7a`), never as an edit to the installed harness. Harness, coder, studio, and harness tests all come from one frozen generation folder (or from one git commit while a generation is still being built), so the folder is a complete, internally consistent build with its own `bin/hotfix`. Two terminals can run two generations at once.

The default full-screen `hotfix` (Neo V7) is the exception to "the folder runs itself": it stays on screen and runs the folder's harness in a child process, so every registered generation is used through the current interface. Every other surface execs the folder's `bin/hotfix`. [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md) section 3.2 has the rule.

The folder comes from one of two places:

- **A release bundle.** Every PyPI release carries every registered generation that is not the installed package. For each of those ids, `scripts/release.py` reads `generations/<id>/` on the release checkout, verifies `GENERATION.json` and `source_hash`, checks identity and forbidden tokens, and packs the tree into `hotfix_coder/generations/<id>.tar.gz` inside the `hotfix-coder` wheel (see [its README](../packages/hotfix-coder/src/hotfix_coder/generations/README.md)), and with `--tag` tags the release commit `gen/<id>/v<version>`. The live tree's suites are the release tests. A frozen folder is hash-verified, so the release does not re-run suites that cannot be edited after the folder is written. The first time someone pins or switches to that generation, Hotfix unpacks the bundle into the folder; after an upgrade it replaces a folder left by an earlier release. The folder is a cache, and deleting it is safe.
- **A git checkout.** `hotfix generation forge hfx-v7b --ref <commit>` builds the folder from a git ref (`--repo`, `--force`), and `hotfix generation test hfx-v7b` runs its self-check and unit tests. This is how a developer runs an exact commit, or a generation no release ships yet. A folder forged from git is left alone by the bundle refresh. After the generation is frozen, evals and later releases use the committed folder. Live-package unit tests follow [`TESTING.md`](TESTING.md).

The rules that keep generations separate:

- **A folder is what it says it is.** The forge and the bundle unpacker both refuse a tree whose `HARNESS_ID` is not the requested id, so each generation sets its own identity (`hfx-v7b` declares `HFX-V7B`). The banner, the Zone 2 identity block, `introspect_self`, and turn telemetry all report the generation that actually ran.
- **Only a verified build runs.** A bundle was hash-verified by the release gate; a forged folder must pass `generation test`. An explicit `--harness` that cannot run is an error; a stale or broken pin prints a warning and starts the installed V7C harness, so a pin can never lock anyone out. `generation` commands always run in the installed Hotfix for the same reason.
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

## Active Roadmap and Empirical Forensics

- [`HOTFIX_V8F_MASTER_PLAN.md`](HOTFIX_V8F_MASTER_PLAN.md) - **V8F (`HFX-V8F` / `hfx-v8f`, `0.15.1`) [PARKED as frozen folder `generations/hfx-v8f`, not in production]**: V8E that translates a shell inspection it used to refuse, primes the builder with the workspace, and runs the stall scout without blocking it. Experimental, not scored.
- [`HOTFIX_V8E_MASTER_PLAN.md`](HOTFIX_V8E_MASTER_PLAN.md) - **V8E (`HFX-V8E` / `hfx-v8e`, `0.15.1`) [PARKED as frozen folder `generations/hfx-v8e`, not in production]**: V8D with budget-aware clocks and evidence-based latches. Experimental, not scored.
- **V8D (`HFX-V8D` / `hfx-v8d`, `0.15.1`) [PARKED as frozen folder `generations/hfx-v8d`, not in production]**: universal warm direct spine with friction-triggered escalation. Latch A fires one clean-room Scout on a localization stall, Latch B escalates to the Critic after a tool-ledger or call-site sweep hit, and Latch C escalates to the Debugger after a failed warm repair. Experimental, not certified, and pinnable from its frozen folder. Built beside frozen `hfx-v8b`.
- [`HOTFIX_V8B_MASTER_PLAN.md`](HOTFIX_V8B_MASTER_PLAN.md) - **V8B (`HFX-V8B` / `hfx-v8b`, `0.15.1`) [PARKED as frozen folder `generations/hfx-v8b`, not in production]**: V8A orchestration plus the V8C YOLO layer, built as a three-way merge over V7C. Experimental, not certified, and pinnable from its frozen folder. The comparison arm is V8A.
- [`HOTFIX_V7B_MASTER_PLAN.md`](HOTFIX_V7B_MASTER_PLAN.md) - **V7b (`HFX-V7B` / `hfx-v7b`) [PARKED as frozen folder `generations/hfx-v7b`, not in production]** subtractive and critic/ceiling unblock**: raises `completion_critic` synthesis ceiling (`2048 -> 8192`) and turns (`2 -> 4`) while routing failing probe runs to repair, raises `builder`/`debugger` output ceiling (`10240 -> 32768`) clamped to model `maxTokens`, removes the Lane A `deterministic_only` warm-repair bounce, turns off `DRAFT_GATE_LOCKED` and `RECON_REDIRECT` by default, and fixes `bash_scoped.py` false positives plus per-trial `MPLCONFIGDIR`.
- [`HOTFIX_V7A_MASTER_PLAN.md`](HOTFIX_V7A_MASTER_PLAN.md) - **V7a (`HFX-V7A` / `hfx-v7a`, `0.12.0`) clean rebase onto V5e and full Hotfix Coder + Harness unblock**: permanently retires V6a, rebases onto frozen `hotfix-v5e` + `hotfix-coder` IDE seams, makes `HFX-V7A` the default harness and canonical identity across CLI/TUI/Strategist, adds native Streamable HTTP MCP + direct Depth-0 `mcp_call`/`read_slice`/`web_search`/`web_fetch`/`set_workspace` (`/cd`), makes Brave Search plus Jina Reader the first-choice web stack with a one-step masked key prompt, fixes Cursor `${env:VAR}` / `${userHome}` import + masked `KeyEditModal`, unlocks `@forge/<version>/` self-evolution leases while blocking zero-diff empty fork activation, isolates `$HOME` launches, and preserves assistant prose across suspended turns.
- [`HOTFIX_V5E_MASTER_PLAN.md`](HOTFIX_V5E_MASTER_PLAN.md) - **V5e (`hfx-v5e`, `0.11.0`) grounded-scout and toolchain-block V5 variant** (base frozen folder for `HFX-V7A`). Readout: [`V5E_CERTIFICATION_READOUT.md`](V5E_CERTIFICATION_READOUT.md).
- [`HOTFIX_V6A_MASTER_PLAN.md`](HOTFIX_V6A_MASTER_PLAN.md) - **V6a (`0.10.0`) [ABANDONED / RETIRED]**: experimental `DECIDE` beat spine retired after interactive postmortem (`STATE: {}` drop and Hop-0 delegation paralysis); skipped in favor of `HFX-V7A` on the V5e base. Historical readout: [`V6A_CERTIFICATION_READOUT.md`](V6A_CERTIFICATION_READOUT.md).
- [`HOTFIX_V5D_MASTER_PLAN.md`](HOTFIX_V5D_MASTER_PLAN.md) - **V5d (`0.9.0`) Cursor seams on the V5c spine**: rich stage handoffs, verification evidence ladder, `verify_recipe`, acceptance-author profile split, and a session handoff ledger for longer-horizon continuity. No new default roles or swarm fan-out.
- [`HOTFIX_V5C_MASTER_PLAN.md`](HOTFIX_V5C_MASTER_PLAN.md) - **V5c (`0.8.0`) token-economy spine**: shape lanes, scout leases, shell rewrite, failure-typed repair, frozen builds.
- [`HOTFIX_V5_MASTER_PLAN.md`](HOTFIX_V5_MASTER_PLAN.md) - **Master Architecture & Implementation Plan (`0.6.0`)**: Unifies (1) true 3-level hierarchical & parallel delegation (`Strategist -> Architect -> Parallel Worktree Builders & Scouts` + intra-turn concurrent read batching), (2) calibrated codebase reconnaissance (`~/.hotfix/bin` toolchain, upgraded `grep` + `ast_search`, pre-flight `bash_scoped` governor), (3) runtime self-awareness (`<harness_identity>`, `@self/` read-only introspection, horizontal Version Forge, live `MCPConnectionManager`, conversational `manage_mcp` / `manage_capability`), and (4) KV-cache-preserving execution physics.
- [`SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md`](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md) - **1,750-Trial `SAGE-50 v2` Forensic Audit**: Exact structural slice breakdown and root-cause analysis of the six V4c pathologies (`draft_gate` tool hiding, `828k` double token haircut & `59.9%` `0.0 s` dead repairs, `378` aborted `45 s` streams, `80.2%` KV-cache erosion, `56%` false-green cold LLM verifier + `partial` bug, and `bigcodebench` spec drift) and the V5 Warm Spine execution specification.
- [`FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md`](FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md) - **30-Command Progressive Context Acquisition Specification**: Coarse-to-fine repository discovery, syntactic AST search, structured `jq` querying, and upward specialist evidence handoff conventions.
- [`LOCAL_MODELS_AND_QWEN.md`](LOCAL_MODELS_AND_QWEN.md) - **Local Inference & Qwen 3.8 / Qwen 4 Guide**: Pre-tuned `qwen-chat-template` profiles, OpenAI-compatible local presets (`mlx-local` `:8080`, `vllm`, `sglang`, `llamacpp`, `ollama`), and opt-in `STRICT_LOCAL_POLICY`.
- [`MODEL_CERTIFICATION.md`](MODEL_CERTIFICATION.md) - **Model certification**: a provider is connected only after a model answers the wake question and its thinking levels are resolved by live calls. The record, the three wire rules, and `/connections`.

## Unit tests

- [`TESTING.md`](TESTING.md) - **Unit-test doctrine**. The live three-package `unittest discover` battery must finish in under 4 minutes. Default-gate tests are `unittest.TestCase` methods. Textual pilots, scripted RPC conversations, child-process driver roundtrips, per-test forge copies, and performance benchmarks stay out of that battery. SAGE, playtests, and generation self-checks are different layers.

## Coder interface

- [`HOTFIX_CODER_IDE_PLAN.md`](HOTFIX_CODER_IDE_PLAN.md) - **Coder interface**, from the 2026-12-10 ten-session playtest, now in the working tree: draft and send, a fact strip, presence, artifact cards, collapsible traces, and a self-account of the engine and interface source with forge and revert. Harness physics stay in the V6a plan. Studio stays in its own vision doc.
- [`HOTFIX_CODER_PLAYTEST_PLAN.md`](HOTFIX_CODER_PLAYTEST_PLAN.md) - **Playtest observer**. The simulated person currently receives the button list and the transcript, not the painted screen, and a `say` after a `type` sends the joined draft. The plan makes the viewport the observation, makes send submit the draft that is already there, and makes the fact sheet separate keystroke time from the app working.

## Baseline Architecture and Historical Evolution (`V2a -> V3 -> V4a -> V4b -> V4c / 0.5.0a0`)

- [`V4C_DESIGN.md`](V4C_DESIGN.md) - **`0.5.0a0` (`V4c`) Eval-Enforcement Baseline**: Documents the `eval_enforcement` guardrail and the five V4c slices (`draft_gate`, ceiling retry, contract guidance, shared token clock, check scratch quota) alongside their `SAGE-50 v2` post-mortem outcomes.
- [`V4B_CONVERSATION.md`](V4B_CONVERSATION.md) - **`V4b` Conversational `SessionEngine` & Slate/Paper Interface**: Multi-turn `SessionEngine` (`agent`, `plan`, `auto`, `ask`), `interactive` vs `eval` profiles, plan-then-build & `ask_user` suspension, and Studio Protocol v2 JSONL RPC.
- [`V4A_STAGE_CLOCK.md`](V4A_STAGE_CLOCK.md) and [`ARCHITECTURE.md`](ARCHITECTURE.md) - **`V4a` Stage Clock & Contract-Literal Green Closure**: Stage reservation math, per-call ceilings, stream-cancel telemetry findings, and Tier-1/Tier-2 verification loop.
- [`V3_EXTENSIBILITY_MASTER_PLAN.md`](V3_EXTENSIBILITY_MASTER_PLAN.md) - **`V3` Five-Primitive Extensibility Kernel**: `.hotfix/` skills, rules, agents, tools, hooks, `team.json` constitutions, and sovereignty rings.
- [`V2A_TRADEOFF_REPORT.md`](V2A_TRADEOFF_REPORT.md) and [`COST_AND_LATENCY_DEEP_DIVE.md`](COST_AND_LATENCY_DEEP_DIVE.md) - **`V2` / `V2a` Cost, Latency, and 4-Zone Context MMU Foundations**: Empirical studies (`11.06x` median speedup, `6.5x` cost reduction) behind the 4-Zone MMU and single-specialist fast-path.
