# TFC V2 Test Suite (`tests/`)

Hermetic, fast unit and integration tests for ThoughtFlow Coder V2 using `unittest`, `thoughtflow.LLM.cassette`, `ReplayLLM`, `ReplayDM`, `ReplayEMBED`, and `ReplayTOOL`. Every test runs offline without network dependencies or local model servers.

## Suites

- [`test_slice1_mmu_and_index.py`](test_slice1_mmu_and_index.py): Central config scaling, model-serving policy enforcement, pre-ingestion Dual-Rep offloading across 35 files under `16k` and `50k` caps, `numpy` float32 BLAS cosine + BM25 retrieval, Zone 1 byte identity, and `80%` schema-driven epoch checkpoint rollover.
- [`test_slice2_tools_and_undo.py`](test_slice2_tools_and_undo.py): Plane B artifacts, 30 ms git tree undo, secret redaction, 3-rung forgiving `edit`, path-lease enforcement, `bash_scoped` env scrubbing, and 4k MCP Direct-vs-Gateway routing.
- [`test_slice3_specialists_gateway.py`](test_slice3_specialists_gateway.py): 7-Part Task Contracts, `<=1,200`-token Upward Verdicts, role prompts/skills, `MMUAgent`, and 3-Hop ephemeral Specialist Admission Gateway.
- [`test_slice4_strategist_and_graph.py`](test_slice4_strategist_and_graph.py): Atomic `.tfc/work_graph.json`, 100% tool-deprived `Hop 0` Strategist, parallel `scout` fan-out, `builder -> verifier -> debugger` workflow, and deterministic Fresh-Verifier completion gate.
- [`test_slice5_sovereignty_chron_worktree.py`](test_slice5_sovereignty_chron_worktree.py): Strategist-only capability gate, SHA-256 ledger, cloned-repo trust, `CHRON` + crash-safe `inbox.jsonl` suspend/resume, Mode C worktrees, CLI, and TUI state.
- [`test_slice6_studio_protocol_v2.py`](test_slice6_studio_protocol_v2.py): Studio Protocol v2 JSONL RPC commands and Layer 1 + Layer 2 event streaming.
- [`test_v4a_stage_clock.py`](test_v4a_stage_clock.py): V4a cooperative stage planning (570s split, floor deadlines, unbounded plans), registry budget_share, and verbatim task injection for builder contracts.
- [`test_v4a_call_ceiling.py`](test_v4a_call_ceiling.py): V4a per-call ceiling math, ResilientTimeoutLLM stage binding and abandon semantics, and MMUAgent ceiling recovery with tfc_call_abort events.
- [`test_v4a_green_closure.py`](test_v4a_green_closure.py): V4a green closure (_is_executable_check, offloaded exit codes, Handoff Check nudges, disable/verifier exemptions).
- [`test_v4a_verifier_verdict.py`](test_v4a_verifier_verdict.py): V4a verifier verdict normalization, partial inconclusive defaults, and run_verify_repair_rounds warm repair after a Tier-2 failure.
- [`test_v4b_conversation.py`](test_v4b_conversation.py): V4b conversation suite. A scripted fake model drives the JSONL RPC server through a repository question, a dependent follow-up, a delegated and verified edit, a "why" question, a clarifying question answered with `extension_ui_response`, an ask-mode refusal, and a save and resume in a fresh server. Also covers the ask-mode policy overlay under `bare`, the completion gate as a control record, the eval profile as the library default, and the REPL (streamed text, tool steps, `/ask`, `/sessions`).
- [`test_v4c_conversation_invariance.py`](test_v4c_conversation_invariance.py): V4c gate. Every eval-only flag resolves off under the interactive profile in agent, plan and ask modes
- [`test_v4c_draft_gate.py`](test_v4c_draft_gate.py): V4c Slice A draft lock and forced-draft decisions, tool filtering and re-entry
- [`test_v4c_ceiling_retry.py`](test_v4c_ceiling_retry.py): V4c Slice B reduced-thinking params and forced-draft handoff after ceiling aborts
- [`test_v4c_eval_guidance.py`](test_v4c_eval_guidance.py): V4c Slice C contract checkpoint and verifier probes, gated by `eval_enforced`
- [`test_v4c_token_clock.py`](test_v4c_token_clock.py): V4c Slice D trial-wide token ledger and finish-before-ceiling decision
- [`test_v4c_check_guards.py`](test_v4c_check_guards.py): V4c Slice E refusal of `go test ./...` and verifier scratch quota
- [`test_v7a_depth0_and_mcp.py`](test_v7a_depth0_and_mcp.py): V7a S1 guards. The interactive Strategist holds the single-call read-only lookups (`read_slice`, `web_search`, `web_fetch`, `mcp_call`) and no recon or mutating tools; the eval profile's tool list is unchanged. The stdlib `StreamableHTTPMCPClient` parses single-event SSE, an SSE reply whose matching id is the second event, plain JSON, and a `202` empty notification; it sends the dual `Accept` header, echoes `Mcp-Session-Id`, and turns `401` into browser-sign-in guidance. `manage_mcp` add refuses a duplicate target and leaves `mcp.json` byte-identical after a failed handshake. Cursor import fidelity: `${env:VAR}`, `${userHome}`, and `${workspaceFolder}` expansion, `$VAR` inside `sh -c` not flagged, header scrub, and `get_secret` refusing ordinary OS variables.
- [`scripted_rpc_harness.py`](scripted_rpc_harness.py): a fixture, not a test. Serves the real V4b engine over stdio JSONL RPC exactly like `bin/hotfix --mode rpc`, but with the suite's `ScriptedConversationLLM` and `CONVERSATION_SCRIPT`, so clients can run the scripted conversation offline. The Harness IDE session tests use it (`projects/harness-ide/tests/test_harness_sessions.py`).

All inherited tests construct `StrategistSession` directly, so they run in the `eval` profile (the library default) and check that V4a behavior is unchanged.
