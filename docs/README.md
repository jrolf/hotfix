# Hotfix Architecture, Forensics, and Design Lineage (`docs/`)

Engineering design specifications, empirical `SAGE` benchmark forensics, and the `Hotfix V5` (`0.6.0`) roadmap for [`jrolf/hotfix`](../README.md).

## Harness generations

The built-in harness that every new install runs is **`HFX-V7A`** (`hfx-v7a`), the generation with the clearest certified results on `SAGE-50-V1` and in interactive use. `tests/test_v7a_pinned_defaults.py` in `hotfix-harness` fails if its identity, output ceilings, or circuit breakers drift.

Later generations do not land on `develop` as edits to the shared harness. Each one lives on its own branch until it is certified against V7A:

- `v7b` - V7B (critic and ceiling unblock). Never passed certification. Parked.
- `v7c` - V7C (scope and acceleration discipline), including its merge onto the 0.14.x line. Parked, not yet certified.

The production goal is to ship generations side by side, each in its own folder, with V7A as the default and a newer generation selectable or promoted to default only after it beats V7A on the eval. The existing version forge (`hotfix_harness/ext/version_forge.py`, which clones a harness into `~/.hotfix/versions/hotfix-<id>` and switches sessions with `default_harness`) is the natural base for that. It is follow-up work and is not built yet.

## Active Roadmap and Empirical Forensics

- [`HOTFIX_V7B_MASTER_PLAN.md`](HOTFIX_V7B_MASTER_PLAN.md) - **V7b (`HFX-V7B` / `hfx-v7b`) [PARKED on branch `v7b`, not in production]** subtractive and critic/ceiling unblock**: raises `completion_critic` synthesis ceiling (`2048 -> 8192`) and turns (`2 -> 4`) while routing failing probe runs to repair, raises `builder`/`debugger` output ceiling (`10240 -> 32768`) clamped to model `maxTokens`, removes the Lane A `deterministic_only` warm-repair bounce, turns off `DRAFT_GATE_LOCKED` and `RECON_REDIRECT` by default, and fixes `bash_scoped.py` false positives plus per-trial `MPLCONFIGDIR`.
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
