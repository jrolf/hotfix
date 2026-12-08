# Hotfix Design and Performance Notes (`docs/`)

Engineering design documents and empirical reports for Hotfix. The current design is V4a; the older documents are kept because V4a inherits their architecture and their measurements explain earlier decisions.

## Documents

- [`V4A_DESIGN.md`](V4A_DESIGN.md): The V4a design. Fixed decisions (unchanged topology, 20% verifier floor, 600s wall), each mechanism slice in Pseudo (Stage Clock, per-call ceiling, contract-literal doctrine, green closure with a structured verifier verdict, legacy governors off), config keys, telemetry events, the stream-cancel spike result and its cost trade-off, the dead Craft Audit finding, the offloaded exit-code bug, the HARNESS proxy telemetry hole, and the ablation-overlay plan.
- [`V3_EXTENSIBILITY_MASTER_PLAN.md`](V3_EXTENSIBILITY_MASTER_PLAN.md): The V3 extensibility kernel (agents, skills, rules, team constitution, evolution rings) that V4a inherits unchanged.
- [`V2A_TRADEOFF_REPORT.md`](V2A_TRADEOFF_REPORT.md): 4-Axis empirical evaluation of `tfc-v2a` (`33` live trials on `openrouter/z-ai/glm-5.3`) head-to-head against `tfc-v2` base and 6 additional coding harnesses across Functional Reliability (`33/33`, `100.0%`), Project Work & Code Quality, User-Facing Response Quality, and Stratified Speed/Token/Cache/USD Economics (`11.06x` median speedup, `6.5x` Tier A+B cost reduction, and honest root-cause forensics on Tier C `verifier` output-cap retries).
- [`COST_AND_LATENCY_DEEP_DIVE.md`](COST_AND_LATENCY_DEEP_DIVE.md): Original V2 baseline forensic decomposition of the 231-trial cost (`$4.04` vs `$0.52`) and latency (`347.9s` vs `23.9s`) multipliers that motivated the six V2a proposals (`P1`-`P6`).

The V4a certification report will live in HARNESS at `docs/research/tfc-v4a-certification.md` once Phase 4 completes.
