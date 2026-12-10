# Hotfix V5e (`hfx-v5e`) Master Plan

Status: R1 certified on 2026-12-10. The cell missed the ship gates (AP 37.58, strict 14/50). V5c remains the strongest V5 variant on these axes. Readout: [V5E_CERTIFICATION_READOUT.md](V5E_CERTIFICATION_READOUT.md). Base build: forged V5d (`0.9.0`, adapter `hfx-v5d`). Active build: V5e (`0.11.0`, adapter `hfx-v5e`, forged id `hotfix-v5e`). Predecessor: [HOTFIX_V5D_MASTER_PLAN.md](HOTFIX_V5D_MASTER_PLAN.md). Evidence: the V5 variant cross-diagnosis under the eval-vault historical runs for `sage50_v2` on `qwen/qwen4-35b-a3b`. V6a is paused and is not part of this release. This plan does not edit, rebase, or fold anything into V6a.

## 1. Goal

Make `hfx-v5e` the strongest Hotfix V5 variant on the fixed axes: suite `SAGE-50-V1`, window `sage50_v2`, candidate `qwen/qwen4-35b-a3b` pinned to `primeintellect/fp8`, judge `anthropic/claude-sonnet-5.5` pinned to `anthropic`. Keep every V5d product seam that helped (rich handoffs, the evidence ladder, `verify_recipe`, the session ledger, long-result spill, disposition caps, lanes, scout leases, failure-typed repair). Remove the couplings that produced V5d's net -2 strict passes and -2.68 AP versus V5c.

V5e is a corrective V5 release. It does not add roles, depth, parallel builders, or a decision spine.

## 2. What the cell showed

On one run each, the lineage scored:

| Harness | AP | Strict pass | Docker strict | BCB strict | SciCode strict |
| --- | ---: | ---: | ---: | ---: | ---: |
| `hfx-v5a` | 40.08 | 17/50 | 10/26 | 3/11 | 1/10 |
| `hfx-v5b` | 39.73 | 16/50 | 9/26 | 2/11 | 2/10 |
| `hfx-v5c` | 41.75 | 17/50 | 11/26 | 1/11 | 2/10 |
| `hfx-v5d` | 39.07 | 15/50 | 9/26 | 3/11 | 0/10 |

V5c is the Docker peak (Docker AP 43.85). V5d recovered local BCB (`sage_bcb_004` via critic partial then repair, plus `sage_bcb_009` and `sage_bcb_011`) and kept the V5c Docker gains `sage_swep_013`, `sage_swev_012`, and `sage_swep_007`. V5d lost `sage_swep_005`, `sage_bcb_013`, `sage_swev_004`, `sage_scicode_006`, and `sage_scicode_007`.

## 3. Findings this release closes

F1. A scout `test_command` was copied into Tier-1 and host-executed when it matched `_EXECUTABLE_CHECK_PREFIXES`. Witness: `sage_swep_005`, where V5d's scout emitted `pytest -q` on a JavaScript repository and the host pytest/pluggy import failed.

F2. That Tier-1 environment failure was treated as a patch failure and dispatched a debugger that could not fix the interpreter. The trial burned 60 turns.

F3. A critic `passed` labeled `deterministic_only` skipped repair on Lane A near-misses. Witness: `sage_bcb_013` (V5c critic was partial, debugger fixed the network message, 4/4; V5d critic passed, 3/4). SciCode `006` and `007` show the same early-exit shape.

F4. Any `spec_deviations` entry set `has_behavioral_gap`, which prefers a fresh debugger even for whitespace and docstring nits.

F5. An empty-evidence scout still invented spans and a test command, and the lease machinery trusted them. Witness: `sage_swep_005` scout notes that no inspect tool results were available, plus a path `app/middleware/enforcement.py` that does not exist.

F6. `verify_recipe_from_test_command` embedded the literal ladder token `verifier_blocked` in recipe prose, so string greps over-counted blocked exits. The V5d cell had zero real blocked repair exits.

F7. A green critic accepted an over-edit. Witness: `sage_swev_004`, target tests 2/2 on both V5c and V5d, regressions 18/18 on V5c and 5/18 on V5d after a second hunk rewrote `named_estimators_`.

F8 and F9 are keepers. Honest partial-then-repair (`sage_bcb_004`) stays. The V5c Docker scout and lease spine stays.

## 4. Design stance

Untrusted scout text is a hint until a path exists on disk and the command family matches the workspace. Host execution of `pytest` or `python` is refused when the ecosystem is not Python, when `./tb_exec` is present, when a native extension is unbuilt, or when the host import probe already failed. Those cases become a descriptive acceptance sentence.

A Tier-1 defect whose text matches toolchain markers (`ImportError`, `ModuleNotFoundError`, `pluggy`, `docutils`, `pytest-xdist`, `command not found`) sets `verification_level` to `verifier_blocked` and emits `hotfix_verifier_blocked`. The repair loop already stops on that ladder value, so no debugger is dispatched.

On Lane A, a first-round critic pass of `deterministic_only` with no behavioral probe and no passing executable check is downgraded to one repair hop. A later round may accept. This preserves the V5d win on honest `partial` verdicts and closes the false-green exit.

Cosmetic spec notes do not set `has_behavioral_gap`. Behavioral notes still do.

Builder and debugger dispositions, and the critic prompt, tell the model to keep the diff to the lines the failure requires and to flag unrelated symbol rewrites.

## 5. Workstreams

W0. Identity. Version `0.11.0`. Adapter `hfx-v5e` expands from `hotfix-0.11` and `hotfix-v5e`, forged slug `v5e`, same eval enforcement and full token budget as `hfx-v5d`. The forge snapshot is built from the V5d source plus these corrections, not from the V6a working tree. `run_manifest` hash and resume guard are unchanged.

W1. Scout trust. `scout_map_grounded` requires one on-disk span or pointer. `host_can_execute_command` checks ecosystem and host facts from `probe_workspace_environment` (`has_package_json`, `has_pyproject`, `primary_ecosystem`). `_derive_builder_lease_from_scout_map` returns a full lease and descriptive checks when the map is ungrounded, and emits `hotfix_scout_fallback` with reason `ungrounded_scout_map`. Reproduce-first skips with `scout_command_not_host_executable` in the same cases.

W2. Environment block. `classify_tier1_env_blocked` marks the Tier-1 outcome and emits `hotfix_verifier_blocked` with field `verification_level`. Recipe prose no longer contains the ladder token.

W3. Lane A exit. `run_verify_repair_rounds` takes `lane`. The fast path passes the selected lane. Only lane `A` on round 1 forces the extra hop.

W4. Spec split. `split_spec_deviations` separates cosmetic markers (newline, whitespace, docstring, import order, formatting) from behavioral notes.

W5. Over-edit pressure. Builder rule 13, debugger rule 3, and critic item 5. No new role and no regression-suite oracle.

W6. Measurement. Unit tests in `tests/test_v5e_corrections.py`. Docket `docket_sage50_hfx_v5e_r1.json`. Preflight `sage_bcb_001`, then the flip tasks `sage_swep_005`, `sage_bcb_013`, `sage_bcb_004`, `sage_swev_004`, then the full 50-task cell `sage50_v2_hfx-v5e_r1_qwen4_35b_a3b` at 2 trial workers and 2 judge workers with `--resume`. Ship gates: strict pass at least 17/50, AP above 41.75, BCB strict better than V5c's 1/11, Docker strict at least 11/26 or Docker AP at least 43.85, pre-edit token share no worse than the V5c Docker 20% gate, and zero trials that host-execute a mismatched pytest or python command after scout fallback. Stop after R1.

## 6. Non-goals

Any edit to V6a. Beating peer harnesses in this pass. A Terminal-Bench breakthrough. Enabling the acceptance author under eval by default. Multi-seed full 50. New roles, depth above 2, swarms, or a planner. Reclaiming the V5a-only Docker solos `sage_swev_013`, `sage_swev_014`, and `sage_swep_002` by weakening leases.

## 7. Implementation order

W0, then W1 through W5, then unit tests, then the forged snapshot, then preflight and the flip tasks, then the full R1, then the certification readout. W1 and W2 are expected to neutralize the `sage_swep_005` class. W3 protects `sage_bcb_013` without discarding `sage_bcb_004`. W4 and W5 reduce repair noise and over-edits; they remain partly stochastic on a single seed.
