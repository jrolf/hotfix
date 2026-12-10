# V6a certification readout (2026-12-09)

This note records what was verified in the V6a implementation pass. The `SAGE-50-V1` cell `sage50_v2_hfx-v6a_r1_qwen4_35b_a3b` was started on 2026-12-09. Preflight `sage50_v2_hfx-v6a_preflight_qwen4_35b_a3b` (`sage_bcb_001`) runs first, and the 50-task cell starts when that preflight exits cleanly.

## What was checked

- Harness version is `0.10.0` on branch `v6a`. Adapter `hfx-v6a` is registered beside `hfx-v5d`, with selection alias `hotfix-0.10`, `forged_version` `v6a`, eval enforcement, and the full token budget.
- `packages/hotfix-harness/tests/test_v6a_decisions.py` covers the decision-client slot, the doctrine first beat, `COMMIT_DRAFT` rebinding `allow` to the edit class, delegation caps, `verifier_blocked` with zero disposition calls, the scout closing handoff, a `builder_phase` replay, and Zone 1 / Zone 2 bytes that stay identical when only the decision line changes.
- The harness unit suite (`unittest discover` under `packages/hotfix-harness/tests`) ran 205 tests, 204 passed, 1 skipped.
- `evals/tests/test_adapters_hotfix.py` ran 8 tests, all passed.
- Host playtest `packages/hotfix-coder/playtests/scenarios/phased_edit.json` on `fixtures/ledger_app` used the scripted model and the eval turn loop. The trace contains `hotfix_decision` with `source` `doctrine`, `choice` `edit`, and `beat` 1, and the route is `fast_path`. No live model was called.
- `MMUAgent._process_calls` is still the harness override. ThoughtFlow was not forked.

## What a later eval cell should report

Seam health first: a decision record before tools in the beat, zero phase-model calls before the first lane A edit, V5d handoff fields on the close, `verifier_blocked` with `source` `policy` and no repair, delegation caps, and Zone 1 / Zone 2 stable across beats. Docker pre-edit token share must not regress past the V5c gate of 20%. Phase prompt tokens over 10% of actuation prompt tokens fail the readout. A cache-hit drop of more than 5 points against the V5b 81.7% band fails the readout. AP and strict pass are recorded. They are not the ship gate.

The acceptance author stays on the V5d profile split. It is off under `eval_enforcement` unless `enable_acceptance_author` or `enable_acceptance_author_eval` is set.

## Queued cell

`hfx-v6a` is running as `sage50_v2_hfx-v6a_r1_qwen4_35b_a3b` on `SAGE-50-V1`, `qwen/qwen4-35b-a3b` pinned to `primeintellect/fp8` with `allow_fallbacks` false, judged by `anthropic/claude-sonnet-5.5` pinned to `anthropic`. Same window as the V5d docket: 600s wall, 60 turns, 1,000,000 token ceiling, one trial per task, 2 trial workers, 2 judge workers. Preflight `sage_bcb_001` started at 2026-12-10T03:59:04Z on forged `hotfix-v6a` `0.10.0`. The docket is [docket_sage50_hfx_v6a_r1.json](../../sage-bench/evals/config/docket_sage50_hfx_v6a_r1.json).

## ThoughtFlow requests

These six requests are filed on ThoughtFlow as issues 70 through 75. The harness keeps working on the current ThoughtFlow release. Nothing below asks to move the MMU, path leases, the stage clock, the draft gate, or the handoff ledger into ThoughtFlow.

1. `dm` as an alias of `model` on `DECIDE`. [thoughtflow#70](https://github.com/jrolf/thoughtflow/issues/70). `DECIDE.__init__` already pops `model` into `llm`. Pop `dm` the same way. The V6a call site uses `llm=` regardless. The alias is so the next caller does not repeat the inert-keyword bug. Harness code that goes away: the comment and the regression test that exist only to lock the keyword.

2. `TOOL.concurrent_safe` and parallel batches in `AGENT._process_calls`. [thoughtflow#71](https://github.com/jrolf/thoughtflow/issues/71). Honor a boolean on the tool. A contiguous run of safe calls executes together. Results are written back in request order, every `tool_call_id` answered, write-ahead preserved. Unsafe calls stay serial. Harness code that goes away: the thread-pool half of `MMUAgent._process_calls`. The `delegate_task` coalescer stays in the harness, because coalescing contracts is product policy.

3. `closing_thought` on `AGENT`. [thoughtflow#72](https://github.com/jrolf/thoughtflow/issues/72). Optional `THOUGHT` run once when the loop would finish on `max_iterations`, `budget_exhausted`, or a tool turn with empty content. Store its result as `{name}_result` and record its outcome beside the agent outcome. Harness code that goes away: the scout-only extra synthesis chat, once the closing thought can be this hook. Until the hook exists, V6a calls `THOUGHT` directly.

4. `phased_tool_loop` helper. [thoughtflow#73](https://github.com/jrolf/thoughtflow/issues/73). Signature conceptually `phased_tool_loop(memory, llm, phase_decide, tools_by_phase, on_beat, max_beats)`. Each iteration runs the `DECIDE`, expects the caller to have set `default`, rebinds `allow`, runs one native beat, and stops on `stop` or a budget. Decisions use the existing `{name}_outcome` record. Harness code that stays even after this lands: the doctrine table, the lease caps, and Zone 4 compilation. Those are Hotfix policy. The helper only removes the beat plumbing.

5. Normalized decision event for a tool executed inside `allow`. [thoughtflow#74](https://github.com/jrolf/thoughtflow/issues/74). When `AGENT` runs a tool, append a `kind=decide` record whose choice is the tool name, whose alternatives are the current `allow` list, and whose `source` is `model`. V6a writes this record itself for phase judgments. The library record is for the actuation inside the beat, so a SAGE audit can read phase choice and tool choice as one log. Provider `tool_calls` stay the wire format.

6. `policy` ask suspends, matching approval. [thoughtflow#75](https://github.com/jrolf/thoughtflow/issues/75). The stock `policy` callable and `memory.suspend` plus `decision=` resume already exist. Document the pattern for "ask" as suspend-and-resume, and make a policy mode `ask` suspend the run instead of requiring each consumer to invent it. Harness follow-up, explicitly not in V6a: compile `PolicyEngine` ask rules down to that callable. Today ask becomes an error string. Capability approval already suspends the session memory. Unifying those is a later candidate once the library note is settled.
