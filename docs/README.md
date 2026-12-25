# Hotfix Architecture, Forensics, and Design Lineage (`docs/`)

Engineering design specifications, empirical `SAGE` benchmark forensics, and the `Hotfix V5` (`0.6.0`) roadmap for [`jrolf/hotfix`](../README.md).

The governing rule for harness generations is [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md). Read that document before creating, preserving, scoring, shipping, or switching a generation. A generation is a folder, not a git branch.

The governing rule for unit tests is [`TESTING.md`](TESTING.md). Read that document before writing, converting, deleting, or claiming coverage from a Hotfix unit test. The live three-package `unittest discover` battery must finish in under 4 minutes.

## Harness generations

A generation is a complete Hotfix harness. `develop` is the development line. Short-lived feature branches are fine for active work and merge back into `develop`. Every preserved generation lives as a frozen folder under [`generations/<id>`](../generations/README.md) on `develop`. The registry, [`hotfix_harness/data/generations.json`](../packages/hotfix-harness/src/hotfix_harness/data/generations.json), lists every generation a release ships and names the default. The full rule, including why a generation is never a long-lived branch, is [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md).

- `hfx-v7a` - **V7A**, the default. Certified on `SAGE-50-V1`; every new install and every upgrade runs it unless someone pins another. `tests/test_v7a_pinned_defaults.py` in `hotfix-harness` fails if its identity, output ceilings, or circuit breakers drift. The built-in harness on `develop`.
- `hfx-v7b` - **V7B** (critic and ceiling unblock). Experimental, never certified. Frozen folder `generations/hfx-v7b`.
- `hfx-v7c` - **V7C** (scope and acceleration discipline, built on V7B). Experimental, not yet certified. Frozen folder `generations/hfx-v7c`.
- `hfx-v8e` - **V8E** (V8D with its clocks fixed). Built and frozen, not yet scored. Design: [`HOTFIX_V8E_MASTER_PLAN.md`](HOTFIX_V8E_MASTER_PLAN.md). Frozen folder `generations/hfx-v8e`.
- `hfx-v8f` - **V8F** (V8E with translated shell inspection, a workspace primer, and a non-blocking scout). Built and frozen, not yet scored. Design: [`HOTFIX_V8F_MASTER_PLAN.md`](HOTFIX_V8F_MASTER_PLAN.md). Frozen folder `generations/hfx-v8f`.
- `neo-01a` - **NEO-01A**, the first NEO family member. Certified on `SAGE-50-V1` Qwen 4 at hash `23910959`. Frozen folder `generations/neo-01a`. Family: [`NEO_FAMILY.md`](NEO_FAMILY.md). The pin does not take `neo-` ids yet, so it runs from its forged folder.
- `neo-02` - **NEO-02**, the promoted series base: `neo-01c` warm-spine clones plus ported `neo-01d` land-write and `neo-01f` graded-tree delivery. Frozen folder `generations/neo-02`.
- `neo-02a` - **NEO-02A**, skills loader and operating manuals on the `neo-02` base. Frozen folder `generations/neo-02a`.
- `neo-02b` - **NEO-02B**, named file-set close on the `neo-02` base. Frozen folder `generations/neo-02b`.
- `neo-02c` - **NEO-02C**, clone receipt merge on the `neo-02` base. Frozen folder `generations/neo-02c`.
- `neo-02d` - **NEO-02D**, locked definition of done on the `neo-02` base. Frozen folder `generations/neo-02d`.

Later generations never land on `develop` as edits to the shared harness. They ship beside V7A so they can be evaluated against it on equal terms, and one replaces V7A as the default only after it beats V7A on `SAGE-50-V1`.

### The pin

Exactly one generation is pinned at a time: `default_harness` in `~/.hotfix/settings.json` holds its id, and a plain `hotfix` launch runs it. Ids are absolute (`hfx-v7b` means V7B whichever generation is asking), and every spelling of the default that older releases wrote (`latest`, `hotfix`, `default`, an empty value) reads as `hfx-v7a`. So an upgrade keeps an explicit choice, and everyone who never chose lands on V7A. All writers go through one function, `generations.save_harness_pin`, so the CLI, both TUIs, `/harness`, and RPC store the same spelling.

```text
hotfix generation list                   every generation and local build; * is the pin, > is running now
hotfix generation use hfx-v7b            pin V7B, so a plain `hotfix` runs it from now on
hotfix generation use default            pin the default (V7A) again
hotfix --harness hfx-v7c                 one launch on V7C; the pin is unchanged
```

Inside the TUI, bare `/harness` (or Settings > Model > Switch harness...) opens a picker of the same rows. Choosing a row pins it, so it is also what the next launch runs. If it is not the harness running now, the session is saved and resumes in the chosen one at once. `/harness hfx-v7b` does the same from the prompt, and the classic interface's picker (`Ctrl+O`) and RPC `switch_harness` use the same engine call.

### How a generation runs

V7A is the installed package. Every other generation runs from its own folder, `~/.hotfix/versions/hotfix-<gen>` (for example `hotfix-v7b`), never as an edit to the installed harness. Harness, coder, studio, and harness tests all come from one frozen generation folder (or from one git commit while a generation is still being built), so the folder is a complete, internally consistent build with its own `bin/hotfix`. Two terminals can run two generations at once.

The folder comes from one of two places:

- **A release bundle.** Every PyPI release carries every registered generation. For each non-default generation, `scripts/release.py` reads `generations/<id>/` on the release checkout, verifies `GENERATION.json` and `source_hash`, checks identity and forbidden tokens, and packs the tree into `hotfix_coder/generations/<id>.tar.gz` inside the `hotfix-coder` wheel (see [its README](../packages/hotfix-coder/src/hotfix_coder/generations/README.md)). The live battery already proved the tree being released. A frozen folder keeps the tests it shipped with, and the release gate does not re-run those historical suites. With `--tag` the release commit is tagged `gen/<id>/v<version>`. The first time someone pins or switches to that generation, Hotfix unpacks the bundle into the folder; after an upgrade it replaces a folder left by an earlier release. The folder is a cache, and deleting it is safe.
- **A git checkout.** `hotfix generation forge hfx-v7b --ref <commit>` builds the folder from a git ref (`--repo`, `--force`), and `hotfix generation test hfx-v7b` runs its self-check and unit tests. This is how a developer runs an exact commit, or a generation no release ships yet. A folder forged from git is left alone by the bundle refresh. After the generation is frozen, evals and later releases use the committed folder. Live-package unit tests follow [`TESTING.md`](TESTING.md).

The rules that keep generations separate:

- **A folder is what it says it is.** The forge and the bundle unpacker both refuse a tree whose `HARNESS_ID` is not the requested id, so each generation sets its own identity (`hfx-v7b` declares `HFX-V7B`). The banner, the Zone 2 identity block, `introspect_self`, and turn telemetry all report the generation that actually ran.
- **Only a verified build runs.** A bundle was hash-verified and packed by the release gate; a forged folder must pass `generation test`. An explicit `--harness` that cannot run is an error; a stale or broken pin prints a warning and starts V7A, so a pin can never lock anyone out. `generation` commands always run in the installed Hotfix for the same reason.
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

To preserve it, merge the feature branch into `develop` and write the frozen folder: `python3 scripts/freeze_generation.py hfx-v7d --ref develop`. To ship it, add a row to `data/generations.json` on `develop` (`"status": "experimental"`) and release: the bundle step packs `generations/hfx-v7d/` like the others. It becomes the default only by beating V7A on `SAGE-50-V1`; then its identity becomes the installed `HARNESS_ID`, the registry's `default` moves to it, and V7A becomes a bundled generation from its frozen folder.

## Active Roadmap and Empirical Forensics

- [`HOTFIX_V7B_MASTER_PLAN.md`](HOTFIX_V7B_MASTER_PLAN.md) - **V7b (`HFX-V7B` / `hfx-v7b`) [PARKED as frozen folder `generations/hfx-v7b`, not in production]** subtractive and critic/ceiling unblock**: raises `completion_critic` synthesis ceiling (`2048 -> 8192`) and turns (`2 -> 4`) while routing failing probe runs to repair, raises `builder`/`debugger` output ceiling (`10240 -> 32768`) clamped to model `maxTokens`, removes the Lane A `deterministic_only` warm-repair bounce, turns off `DRAFT_GATE_LOCKED` and `RECON_REDIRECT` by default, and fixes `bash_scoped.py` false positives plus per-trial `MPLCONFIGDIR`.
- [`HOTFIX_V7A_MASTER_PLAN.md`](HOTFIX_V7A_MASTER_PLAN.md) - **V7a (`HFX-V7A` / `hfx-v7a`, `0.12.0`) clean rebase onto V5e and full Hotfix Coder + Harness unblock**: permanently retires V6a, rebases onto frozen `hotfix-v5e` + `hotfix-coder` IDE seams, makes `HFX-V7A` the default harness and canonical identity across CLI/TUI/Strategist, adds native Streamable HTTP MCP + direct Depth-0 `mcp_call`/`read_slice`/`web_search`/`web_fetch`/`set_workspace` (`/cd`), makes Brave Search plus Jina Reader the first-choice web stack with a one-step masked key prompt, fixes Cursor `${env:VAR}` / `${userHome}` import + masked `KeyEditModal`, unlocks `@forge/<version>/` self-evolution leases while blocking zero-diff empty fork activation, isolates `$HOME` launches, and preserves assistant prose across suspended turns.
- [`HOTFIX_V5E_MASTER_PLAN.md`](HOTFIX_V5E_MASTER_PLAN.md) - **V5e (`hfx-v5e`, `0.11.0`) grounded-scout and toolchain-block V5 variant** (base frozen folder for `HFX-V7A`). Readout: [`V5E_CERTIFICATION_READOUT.md`](V5E_CERTIFICATION_READOUT.md).
- [`HOTFIX_V6A_MASTER_PLAN.md`](HOTFIX_V6A_MASTER_PLAN.md) - **V6a (`0.10.0`) [ABANDONED / RETIRED]**: experimental `DECIDE` beat spine retired after interactive postmortem (`STATE: {}` drop and Hop-0 delegation paralysis); skipped in favor of `HFX-V7A` on the V5e base. Historical readout: [`V6A_CERTIFICATION_READOUT.md`](V6A_CERTIFICATION_READOUT.md).
- [`HOTFIX_V5D_MASTER_PLAN.md`](HOTFIX_V5D_MASTER_PLAN.md) - **V5d (`0.9.0`) Cursor seams on the V5c spine**: rich stage handoffs, verification evidence ladder, `verify_recipe`, acceptance-author profile split, and a session handoff ledger for longer-horizon continuity. No new default roles or swarm fan-out.
- [`HOTFIX_V5C_MASTER_PLAN.md`](HOTFIX_V5C_MASTER_PLAN.md) - **V5c (`0.8.0`) token-economy spine**: shape lanes, scout leases, shell rewrite, failure-typed repair, frozen builds.
- [`HOTFIX_V5_MASTER_PLAN.md`](HOTFIX_V5_MASTER_PLAN.md) - **Master Architecture & Implementation Plan (`0.6.0`)**: Unifies (1) true 3-level hierarchical & parallel delegation (`Strategist -> Architect -> Parallel Worktree Builders & Scouts` + intra-turn concurrent read batching), (2) calibrated codebase reconnaissance (`~/.hotfix/bin` toolchain, upgraded `grep` + `ast_search`, pre-flight `bash_scoped` governor), (3) runtime self-awareness (`<harness_identity>`, `@self/` read-only introspection, horizontal Version Forge, live `MCPConnectionManager`, conversational `manage_mcp` / `manage_capability`), and (4) KV-cache-preserving execution physics.
- [`SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md`](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md) - **1,750-Trial `SAGE-50 v2` Forensic Audit**: Exact structural slice breakdown and root-cause analysis of the six V4c pathologies (`draft_gate` tool hiding, `828k` double token haircut & `59.9%` `0.0 s` dead repairs, `378` aborted `45 s` streams, `80.2%` KV-cache erosion, `56%` false-green cold LLM verifier + `partial` bug, and `bigcodebench` spec drift) and the V5 Warm Spine execution specification.
- [`FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md`](FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md) - **30-Command Progressive Context Acquisition Specification**: Coarse-to-fine repository discovery, syntactic AST search, structured `jq` querying, and upward specialist evidence handoff conventions.
- [`LOCAL_MODELS_AND_QWEN.md`](LOCAL_MODELS_AND_QWEN.md) - **Local Inference & Qwen 3.8 / Qwen 4 Guide**: Pre-tuned `qwen-chat-template` profiles, OpenAI-compatible local presets (`mlx-local` `:8741`, `vllm`, `sglang`, `llamacpp`, `ollama`), and opt-in `STRICT_AI_SERVER_POLICY`.

## Testing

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
