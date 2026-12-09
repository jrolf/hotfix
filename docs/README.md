# Hotfix Architecture, Forensics, and Design Lineage (`docs/`)

Engineering design specifications, empirical `SAGE` benchmark forensics, and the `Hotfix V5` (`0.6.0`) roadmap for [`jrolf/hotfix`](../README.md).

## Active V5 Roadmap and Empirical Forensics

- [`HOTFIX_V5_MASTER_PLAN.md`](HOTFIX_V5_MASTER_PLAN.md) - **Active Master Architecture & Implementation Plan (`0.6.0`)**: Unifies (1) true 3-level hierarchical & parallel delegation (`Strategist -> Architect -> Parallel Worktree Builders & Scouts` + intra-turn concurrent read batching), (2) calibrated codebase reconnaissance (`~/.hotfix/bin` toolchain, upgraded `grep` + `ast_search`, pre-flight `bash_scoped` governor), (3) runtime self-awareness (`<harness_identity>`, `@self/` read-only introspection, horizontal Version Forge, live `MCPConnectionManager`, conversational `manage_mcp` / `manage_capability`), and (4) KV-cache-preserving execution physics.
- [`SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md`](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md) - **1,750-Trial `SAGE-50 v2` Forensic Audit**: Exact structural slice breakdown and root-cause analysis of the six V4c pathologies (`draft_gate` tool hiding, `828k` double token haircut & `59.9%` `0.0 s` dead repairs, `378` aborted `45 s` streams, `80.2%` KV-cache erosion, `56%` false-green cold LLM verifier + `partial` bug, and `bigcodebench` spec drift) and the V5 Warm Spine execution specification.
- [`FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md`](FILESYSTEM_RECONNAISSANCE_PLAYBOOK.md) - **30-Command Progressive Context Acquisition Specification**: Coarse-to-fine repository discovery, syntactic AST search, structured `jq` querying, and upward specialist evidence handoff conventions.
- [`LOCAL_MODELS_AND_QWEN.md`](LOCAL_MODELS_AND_QWEN.md) - **Local Inference & Qwen 3.8 / Qwen 4 Guide**: Pre-tuned `qwen-chat-template` profiles, OpenAI-compatible local presets (`mlx-local` `:8741`, `vllm`, `sglang`, `llamacpp`, `ollama`), and opt-in `STRICT_AI_SERVER_POLICY`.

## Baseline Architecture and Historical Evolution (`V2a -> V3 -> V4a -> V4b -> V4c / 0.5.0a0`)

- [`V4C_DESIGN.md`](V4C_DESIGN.md) - **`0.5.0a0` (`V4c`) Eval-Enforcement Baseline**: Documents the `eval_enforcement` guardrail and the five V4c slices (`draft_gate`, ceiling retry, contract guidance, shared token clock, check scratch quota) alongside their `SAGE-50 v2` post-mortem outcomes.
- [`V4B_CONVERSATION.md`](V4B_CONVERSATION.md) - **`V4b` Conversational `SessionEngine` & Slate/Paper Interface**: Multi-turn `SessionEngine` (`agent`, `plan`, `auto`, `ask`), `interactive` vs `eval` profiles, plan-then-build & `ask_user` suspension, and Studio Protocol v2 JSONL RPC.
- [`V4A_STAGE_CLOCK.md`](V4A_STAGE_CLOCK.md) and [`ARCHITECTURE.md`](ARCHITECTURE.md) - **`V4a` Stage Clock & Contract-Literal Green Closure**: Stage reservation math, per-call ceilings, stream-cancel telemetry findings, and Tier-1/Tier-2 verification loop.
- [`V3_EXTENSIBILITY_MASTER_PLAN.md`](V3_EXTENSIBILITY_MASTER_PLAN.md) - **`V3` Five-Primitive Extensibility Kernel**: `.hotfix/` skills, rules, agents, tools, hooks, `team.json` constitutions, and sovereignty rings.
- [`V2A_TRADEOFF_REPORT.md`](V2A_TRADEOFF_REPORT.md) and [`COST_AND_LATENCY_DEEP_DIVE.md`](COST_AND_LATENCY_DEEP_DIVE.md) - **`V2` / `V2a` Cost, Latency, and 4-Zone Context MMU Foundations**: Empirical studies (`11.06x` median speedup, `6.5x` cost reduction) behind the 4-Zone MMU and single-specialist fast-path.
