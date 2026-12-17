# Hotfix Architecture, Forensics, and Design Lineage (`docs/`)

Engineering design specifications, empirical `SAGE` benchmark forensics, and the `Hotfix V5` (`0.6.0`) roadmap for [`jrolf/hotfix`](../README.md).

## Harness generations

The built-in harness that every new install runs is **`HFX-V7A`** (`hfx-v7a`), the generation with the clearest certified results on `SAGE-50-V1` and in interactive use. `tests/test_v7a_pinned_defaults.py` in `hotfix-harness` fails if its identity, output ceilings, or circuit breakers drift.

Later generations do not land on `develop` as edits to the shared harness. Each one lives on its own branch until it is certified against V7A:

- `v7b` - V7B (critic and ceiling unblock). Never passed certification. Parked.
- `v7c` - V7C (scope and acceleration discipline), including its merge onto the 0.14.x line. Parked, not yet certified.

### Running generations side by side

A generation other than the built-in one runs from its own folder, never as an edit to the shared harness. The version forge (`hotfix_harness/ext/version_forge.py`) builds it from its branch into `~/.hotfix/versions/hotfix-<gen>`: harness, coder, studio, and harness tests all come from that one commit, so the folder is a complete, internally consistent build with its own launcher. The built-in install is never touched, and two terminals can run two generations at the same time.

```text
hotfix generation forge hfx-v7b          build branch v7b into ~/.hotfix/versions/hotfix-v7b (--ref, --repo, --force)
hotfix generation test hfx-v7b           self-check, package imports, and the folder's own unit tests
hotfix --harness hfx-v7b                 one launch on that generation; the pin is unchanged
hotfix generation use hfx-v7b            pin it, so a plain `hotfix` launch runs it
hotfix generation use hfx-v7a            pin the built-in generation again
hotfix generation list                   built-in and forged generations, with what a plain launch runs
```

The rules that keep generations separate:

- **A folder is what it says it is.** `forge_generation` refuses a tree whose `HARNESS_ID` is not the requested name, so each branch sets its own identity (`v7b` declares `HFX-V7B`, `v7c` declares `HFX-V7C`). The banner, the Zone 2 identity block, `introspect_self`, and turn telemetry all report the generation that actually ran.
- **Only a verified build runs.** `hotfix --harness` and the `default_harness` pin both require a passing `generation test`. An explicit `--harness` that cannot run is an error; a stale or broken pin prints a warning and starts the built-in harness, so a pin can never lock anyone out. `generation` commands always run in the built-in install for the same reason.
- **No redirect chains.** A process already running from a forged folder never re-execs into another one, so launching a folder's own `bin/hotfix` always runs that folder (an explicit `--harness` there is an error).
- **The pin governs `hotfix`, the interactive client.** The headless `hotfix-harness` entry point always runs the installed harness; eval runners pick a build explicitly through the forge.
- **The built-in name means the built-in install.** `hfx-v7a` (whatever `HARNESS_ID` is), `hotfix`, and `default` resolve to the installed harness; any other `hfx-<gen>` resolves to the folder `hotfix-<gen>`.

Forging needs a Hotfix git checkout, because a generation's source lives on its branch. A parked generation is a development and evaluation build, not something a PyPI install receives. Promotion is a separate, deliberate step once a generation beats V7A on `SAGE-50-V1`: its changes land on `develop`, its identity becomes `HARNESS_ID`, and V7A in turn becomes a forgeable folder from its release tag.

Known gap: `v7c` fails one harness test of its own, `test_modes.test_eval_profile_frame_is_byte_identical`, because V7C changes the Strategist frame and never re-pinned the hash. So `generation test hfx-v7c` does not pass until that is resolved on the branch. Eval runners that build a snapshot through `ensure_forged_harness` do not require verification.

## Active Roadmap and Empirical Forensics

- [`HOTFIX_V7B_MASTER_PLAN.md`](HOTFIX_V7B_MASTER_PLAN.md) - **V7b (`HFX-V7B` / `hfx-v7b`) [PARKED on branch `v7b`, not in production]** subtractive and critic/ceiling unblock**: raises `completion_critic` synthesis ceiling (`2048 -> 8192`) and turns (`2 -> 4`) while routing failing probe runs to repair, raises `builder`/`debugger` output ceiling (`10240 -> 32768`) clamped to model `maxTokens`, removes the Lane A `deterministic_only` warm-repair bounce, turns off `DRAFT_GATE_LOCKED` and `RECON_REDIRECT` by default, and fixes `bash_scoped.py` false positives plus per-trial `MPLCONFIGDIR`.
- [`HOTFIX_V7C_MASTER_PLAN.md`](HOTFIX_V7C_MASTER_PLAN.md) - **V7c (`HFX-V7C` / `hfx-v7c`) scope before search and the acceleration check**: a sibling of V7b forked from the V7A code that compiles "survey, prune, target" and the parallel-decomposition question into tools, dispatch, and handoffs (smart `find`/`grep` defaults, `ls` survey mode, enforced `exclude_paths`, split mixed waves, recon auto-split, a `waves` field, a per-turn search memo, handoffs that stick, scout saturation and post-green stop rules, refusals with replacements), identical in eval and interactive profiles apart from identity and persona.
- [`HOTFIX_V7A_MASTER_PLAN.md`](HOTFIX_V7A_MASTER_PLAN.md) - **V7a (`HFX-V7A` / `hfx-v7a`, `0.12.0`) clean rebase onto V5e and full Hotfix Coder + Harness unblock**: permanently retires V6a, rebases onto frozen `hotfix-v5e` + `hotfix-coder` IDE seams, makes `HFX-V7A` the default harness and canonical identity across CLI/TUI/Strategist, adds native Streamable HTTP MCP + direct Depth-0 `mcp_call`/`read_slice`/`web_search`/`web_fetch`/`set_workspace` (`/cd`), makes Brave Search plus Jina Reader the first-choice web stack with a one-step masked key prompt, fixes Cursor `${env:VAR}` / `${userHome}` import + masked `KeyEditModal`, unlocks `@forge/<version>/` self-evolution leases while blocking zero-diff empty fork activation, isolates `$HOME` launches, and preserves assistant prose across suspended turns.
- [`HOTFIX_V5E_MASTER_PLAN.md`](HOTFIX_V5E_MASTER_PLAN.md) - **V5e (`hfx-v5e`, `0.11.0`) grounded-scout and toolchain-block V5 variant** (base snapshot for `HFX-V7A`). Readout: [`V5E_CERTIFICATION_READOUT.md`](V5E_CERTIFICATION_READOUT.md).
- [`HOTFIX_V6A_MASTER_PLAN.md`](HOTFIX_V6A_MASTER_PLAN.md) - **V6a (`0.10.0`) [ABANDONED / RETIRED]**: experimental `DECIDE` beat spine retired after interactive postmortem (`STATE: {}` drop and Hop-0 delegation paralysis); skipped in favor of `HFX-V7A` on the V5e base. Historical readout: [`V6A_CERTIFICATION_READOUT.md`](V6A_CERTIFICATION_READOUT.md).
- [`HOTFIX_V5D_MASTER_PLAN.md`](HOTFIX_V5D_MASTER_PLAN.md) - **V5d (`0.9.0`) Cursor seams on the V5c spine**: rich stage handoffs, verification evidence ladder, `verify_recipe`, acceptance-author profile split, and a session handoff ledger for longer-horizon continuity. No new default roles or swarm fan-out.
- [`HOTFIX_V5C_MASTER_PLAN.md`](HOTFIX_V5C_MASTER_PLAN.md) - **V5c (`0.8.0`) token-economy spine**: shape lanes, scout leases, shell rewrite, failure-typed repair, frozen builds.
- [`HOTFIX_V5_MASTER_PLAN.md`](HOTFIX_V5_MASTER_PLAN.md) - **Master Architecture & Implementation Plan (`0.6.0`)**: Unifies (1) true 3-level hierarchical & parallel delegation (`Strategist -> Architect -> Parallel Worktree Builders & Scouts` + intra-turn concurrent read batching), (2) calibrated codebase reconnaissance (`~/.hotfix/bin` toolchain, upgraded `grep` + `ast_search`, pre-flight `bash_scoped` governor), (3) runtime self-awareness (`<harness_identity>`, `@self/` read-only introspection, horizontal Version Forge, live `MCPConnectionManager`, conversational `manage_mcp` / `manage_capability`), and (4) KV-cache-preserving execution physics.
- [`SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md`](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md) - **1,750-Trial `SAGE-50 v2` Forensic Audit**: Exact structural slice breakdown and root-cause analysis of the six V4c pathologies (`draft_gate` tool hiding, `828k` double token haircut & `59.9%` `0.0 s` dead repairs, `378` aborted `45 s` streams, `80.2%` KV-cache erosion, `56%` false-green cold LLM verifier + `partial` bug, and `bigcodebench` spec drift) and the V5 Warm Spine execution specification.
- [`FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md`](FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md) - **30-Command Progressive Context Acquisition Specification**: Coarse-to-fine repository discovery, syntactic AST search, structured `jq` querying, and upward specialist evidence handoff conventions.
- [`LOCAL_MODELS_AND_QWEN.md`](LOCAL_MODELS_AND_QWEN.md) - **Local Inference & Qwen 3.8 / Qwen 4 Guide**: Pre-tuned `qwen-chat-template` profiles, OpenAI-compatible local presets (`mlx-local` `:8741`, `vllm`, `sglang`, `llamacpp`, `ollama`), and opt-in `STRICT_AI_SERVER_POLICY`.

## Coder interface

- [`HOTFIX_CODER_IDE_PLAN.md`](HOTFIX_CODER_IDE_PLAN.md) - **Coder interface**, from the 2026-12-10 ten-session playtest, now in the working tree: draft and send, a fact strip, presence, artifact cards, collapsible traces, and a self-account of the engine and interface source with forge and revert. Harness physics stay in the V6a plan. Studio stays in its own vision doc.
- [`HOTFIX_CODER_PLAYTEST_PLAN.md`](HOTFIX_CODER_PLAYTEST_PLAN.md) - **Playtest observer**. The simulated person currently receives the button list and the transcript, not the painted screen, and a `say` after a `type` sends the joined draft. The plan makes the viewport the observation, makes send submit the draft that is already there, and makes the fact sheet separate keystroke time from the app working.

## Baseline Architecture and Historical Evolution (`V2a -> V3 -> V4a -> V4b -> V4c / 0.5.0a0`)

- [`V4C_DESIGN.md`](V4C_DESIGN.md) - **`0.5.0a0` (`V4c`) Eval-Enforcement Baseline**: Documents the `eval_enforcement` guardrail and the five V4c slices (`draft_gate`, ceiling retry, contract guidance, shared token clock, check scratch quota) alongside their `SAGE-50 v2` post-mortem outcomes.
- [`V4B_CONVERSATION.md`](V4B_CONVERSATION.md) - **`V4b` Conversational `SessionEngine` & Slate/Paper Interface**: Multi-turn `SessionEngine` (`agent`, `plan`, `auto`, `ask`), `interactive` vs `eval` profiles, plan-then-build & `ask_user` suspension, and Studio Protocol v2 JSONL RPC.
- [`V4A_STAGE_CLOCK.md`](V4A_STAGE_CLOCK.md) and [`ARCHITECTURE.md`](ARCHITECTURE.md) - **`V4a` Stage Clock & Contract-Literal Green Closure**: Stage reservation math, per-call ceilings, stream-cancel telemetry findings, and Tier-1/Tier-2 verification loop.
- [`V3_EXTENSIBILITY_MASTER_PLAN.md`](V3_EXTENSIBILITY_MASTER_PLAN.md) - **`V3` Five-Primitive Extensibility Kernel**: `.hotfix/` skills, rules, agents, tools, hooks, `team.json` constitutions, and sovereignty rings.
- [`V2A_TRADEOFF_REPORT.md`](V2A_TRADEOFF_REPORT.md) and [`COST_AND_LATENCY_DEEP_DIVE.md`](COST_AND_LATENCY_DEEP_DIVE.md) - **`V2` / `V2a` Cost, Latency, and 4-Zone Context MMU Foundations**: Empirical studies (`11.06x` median speedup, `6.5x` cost reduction) behind the 4-Zone MMU and single-specialist fast-path.
