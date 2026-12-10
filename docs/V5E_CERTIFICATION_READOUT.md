# V5e certification readout (2026-12-10)

`hfx-v5e` finished one primary-model R1 on the axes in [HOTFIX_V5E_MASTER_PLAN.md](HOTFIX_V5E_MASTER_PLAN.md). The witnessed corrections held. The cell missed the ship gates. V5c remains the strongest Hotfix V5 variant on these axes. No second seed and no other model were run. V6a was not modified.

## Cell

Suite `SAGE-50-V1`, window `sage50_v2` (600s wall, 60 turns, 1,000,000 token ceiling), candidate `qwen/qwen4-35b-a3b` pinned to `primeintellect/fp8`, judge `anthropic/claude-sonnet-5.5`. Run id `sage50_v2_hfx-v5e_r1_qwen4_35b_a3b`. Forged identity `hotfix-v5e` at version `0.11.0`, source hash `f9e5e5f40936c847`. Two trial workers and two judge workers. Wall clock about 1.9 hours. Candidate spend $0.638.

## Ship gates

| Gate | Bar | Observed | Result |
| --- | --- | --- | --- |
| Strict pass | at least 17/50 | 14/50 (28%) | miss |
| AP | above 41.75 | 37.58 | miss |
| BCB strict | better than V5c's 1/11 | 3/11 | hold |
| Docker | strict at least 11/26, or AP at least 43.85 | 8/26, AP 36.94 | miss |
| Docker pre-edit token share | no worse than the 20% gate | 27.4% (25.2% if the one Docker trial missing `tokens_before_first_edit` is dropped) | miss |
| Mismatched host `pytest` / `python` after scout fallback | zero trials | zero | hold |

Same-method Docker pre-edit share on the earlier cells: V5c 22.4%, V5d 19.1%. The official V5e figure counts a missing `tokens_before_first_edit` as the whole trial (`sage_tbench_013`). Dropping that trial still leaves 25.2%.

## Lineage

| Harness | AP | Strict | Local | Docker | Docker AP | BCB | SciCode | SWE-Poly | SWE-Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `hfx-v5a` | 40.08 | 17/50 | 7/24 | 10/26 | 38.80 | 3/11 | 1/10 | 4/8 | 6/14 |
| `hfx-v5b` | 39.73 | 16/50 | 7/24 | 9/26 | 39.99 | 2/11 | 2/10 | 3/8 | 6/14 |
| `hfx-v5c` | 41.75 | 17/50 | 6/24 | 11/26 | 43.85 | 1/11 | 2/10 | 5/8 | 6/14 |
| `hfx-v5d` | 39.07 | 15/50 | 6/24 | 9/26 | 38.60 | 3/11 | 0/10 | 4/8 | 5/14 |
| `hfx-v5e` | 37.58 | 14/50 | 6/24 | 8/26 | 36.94 | 3/11 | 0/10 | 3/8 | 5/14 |

LiveCodeBench stayed 3/3. Its mean trial AP fell to 76.5 from 80.9 on V5c and 82.7 on V5d. Terminal-Bench stayed 0/4, with family AP 17.2 against V5c's 27.4. Excellence 38.26, economy 29.51.

Strict flips versus V5c: gains `sage_bcb_004` and `sage_bcb_009`. Losses `sage_scicode_006`, `sage_scicode_007`, `sage_swev_012`, `sage_swep_007`, and `sage_swep_013`. Net -3 strict, -4.17 AP.

Strict flips versus V5d: gains `sage_bcb_013`, `sage_swev_004`, and `sage_swep_005`. Losses `sage_bcb_011`, `sage_swev_012`, `sage_swep_007`, and `sage_swep_013`. Net -1 strict, -1.49 AP.

## What the corrections did

The three tasks the release was built to recover all passed on this sample.

`sage_swep_005` passed 1/1 in 29 turns. Reproduce-first skipped with `no_scout_test_command`. V5d had burned the turn budget host-running `pytest -q` on a JavaScript repository.

`sage_bcb_013` passed 4/4. The Lane A gate `lane_a_requires_behavioral_evidence` fired, one repair ran, and the re-verify passed. That is the false-green exit V5d took.

`sage_swev_004` passed 2/2 with regression preservation 1.0. V5d had failed this task after an unrelated rewrite dropped regressions to 5/18.

`sage_bcb_004` and `sage_bcb_009` also passed, so the V5d BCB repair shape survived except for `sage_bcb_011` (target ratio 0.80 after the same Lane A hop). BCB strict stays 3/11 because `sage_bcb_013` replaced `sage_bcb_011`.

Scout fallback fired three times, all `ungrounded_scout_map` (`sage_swev_001`, `sage_swev_009`, `sage_swep_012`). None of those trials promoted a mismatched `pytest` into a host acceptance check. `sage_swep_012` issued no host `pytest` or `python` at all. The Python commands on `sage_swev_001` and `sage_swev_009` are builder probes inside Python repositories.

`hotfix_verifier_blocked` with reason `tier1_environment` fired on six Docker trials (`sage_swev_002`, `sage_swev_003`, `sage_swev_008`, `sage_swev_010`, `sage_swev_013`, `sage_swev_014`). Three of those still strict-passed, which is the ladder doing its job: the host interpreter was not treated as a patch failure, and the container grade stood. V5d's cell had zero real blocked events.

## Where the cell lost

The three Docker tasks that carried V5c's lead, and that V5d had kept, all failed here.

`sage_swep_013` routed Lane B, skipped reproduce because the scout emitted no test command, ran scout then builder then verifier, and stopped with no repair. V5c and V5d both passed it.

`sage_swep_007` was re-routed to Lane C (`scout_identified_disjoint_package_clusters`), then took two fresh debugger repairs and hit the 60-turn cap.

`sage_swev_012` stayed Lane B and also took two fresh debugger repairs to the turn cap.

SciCode stayed 0/10, the same hole as V5d. `sage_scicode_006` and `sage_scicode_007`, the two V5c passes, both failed again. `sage_scicode_011` produced no artifact.

Docker pre-edit token share moved the wrong direction, from V5d's 19.1% to 27.4%. That is a release-gate miss even if AP had held.

## Earlier checks, before the 50

Unit tests `tests/test_v5e_corrections.py`, the V5d seam tests, and the V5c routing and identity tests passed against the V5e tree before the forge snapshot. The scripted scout fixture is that unit module. A hotfix-coder TUI playtest was not added on this tree.

Preflight `sage_bcb_001` failed, as it has on every prior V5 cell. The four-task flip replay (`sage_swep_005`, `sage_bcb_013`, `sage_bcb_004`, `sage_swev_004`) scored 3/4. `sage_bcb_004` missed that replay at 3/6 after a warm repair and passed the full cell. One seed is not a stable estimate of that task.

## Stop line

This readout ends the V5e plan. There is no R2 and no fold into V6a.
