# V5d certification readout (2026-12-09)

This note records what was verified in the V5d implementation pass. A full `SAGE-50-V1` cell was not launched. The protocol requires a live model server and an explicit eval run, and this pass does not start one.

## What was checked

- Harness version is `0.9.0` on branch `v5d`.
- `hfx-v5d` is registered beside `hfx-v5c` and expands from `hotfix-0.9`.
- Unit tests in `packages/hotfix-harness/tests/test_v5d_seams.py` cover handoff field fill-in, the verification ladder, the acceptance-author profile split, the session ledger, and long-result spill. The V5c identity, verification, and e2e scenario tests were re-run with them.
- Long tool results over 8000 characters, when a scratch root is set, are written under that scratch tree and the tool result names the file. The MMU shaper still keeps its own `read_slice` invitation.
- Existing V5c identity tests were updated to expect `0.9.0`.
- Playtest scenario `playtests/scenarios/longer_horizon.json` is a host scripted session over `fixtures/ledger_app`. It asks for a two-file change and notes whether the second turn continued from the first handoff. It does not grade the harness and it does not edit product code.

## What a later eval cell should report

Seam health first: a handoff on every stage, a ladder value on the critic, `verifier_blocked` distinct from `verifier_failed`, and Docker pre-edit token share no worse than the V5c gate of 20%. AP and strict pass are recorded. They are not the ship gate.

The acceptance author stays off under `eval_enforcement` unless `enable_acceptance_author` or `enable_acceptance_author_eval` is set. Run the local-24 A/B before flipping the eval default.

## Queued cell

`hfx-v5d` is queued as `sage50_v2_hfx-v5d_r1_qwen4_35b_a3b` on `SAGE-50-V1`, `qwen/qwen4-35b-a3b` pinned to `primeintellect/fp8`, judged by `anthropic/claude-sonnet-5.5`. The docket is [docket_sage50_hfx_v5d_r1.json](../../sage-bench/evals/config/docket_sage50_hfx_v5d_r1.json). A one-task preflight (`sage_bcb_001`, the same local smoke the `hfx-v5c` cell used; `sage_poly_003` is not in `SAGE-50-V1`) runs first. The 50-task cell starts after the in-flight `hfx-v5c` cell exits, at 2 trial workers and 2 judge workers, with `--resume`.
