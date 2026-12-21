# Hotfix V8B (`HFX-V8B` / `hfx-v8b`) Master Plan: V8A Orchestration plus the V8C YOLO Layer

Status: preserved as frozen folder [`generations/hfx-v8b`](../generations/hfx-v8b/GENERATION.json) on `develop` (2026-12-19). Experimental, not certified, and not added to the shipped registry. The built-in harness on `develop` remains `HFX-V7A`. Version `0.15.1`. Source hash `1ecc6d1642f716019ea2ec9d6ebe70bfd307d722020f23581a4589c38de553f7`. Signature event `hotfix_v8a_lane`. Governing rule: [`HARNESS_VERSIONING.md`](HARNESS_VERSIONING.md). V5 execution physics still bind: [HOTFIX_V5C_MASTER_PLAN.md](HOTFIX_V5C_MASTER_PLAN.md), [HOTFIX_V5D_MASTER_PLAN.md](HOTFIX_V5D_MASTER_PLAN.md), and [SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md](SAGE50_V2_FORENSICS_AND_V5_PHYSICS.md).

## 1. What V8B is

`hfx-v8b` is V8A's orchestration plus V8C's YOLO layer. Nothing new is invented. Every V8B byte comes from V8A or from V8C's diff against V7C, except identity edits and the conflict resolutions recorded in [`generations/hfx-v8b/MERGE_NOTES.md`](../generations/hfx-v8b/MERGE_NOTES.md).

V8A contributes the warm Lane A close, the advisory Lane B lease and call-site sweep, the artifact floors, and the six platform guard repairs. V8C contributes strategy items E1-E9 from the YOLO harness engineering work: interactive ambient credential pass-through with transcript redaction, unrestricted native reach, universal advisory leases, profile-keyed prompt compilation, the stdout ring buffer and firehose kill, the interactive RSS ceiling, workspace trust inversion, and the related guard cleanups.

The shared merge base is frozen [`generations/hfx-v7c`](../generations/hfx-v7c/GENERATION.json). Ours is frozen [`generations/hfx-v8a`](../generations/hfx-v8a/GENERATION.json). Theirs is frozen [`generations/hfx-v8c`](../generations/hfx-v8c/GENERATION.json). The result lives only in `generations/hfx-v8b/`. V8A, V8C, and the V7A built-in harness are not edited.

## 2. Merge rules

One rule per overlap, so the merge has a single rationale:

- **Leases.** V8C's universal advisory lease wins. `hard_lease_required` is true only for `worktree_parallel` or `enforce_hard_path_lease`, and a mismatch emits `lease_exceeded` instead of `LEASE_DENIED`. V8A's Lane B widen-once is mostly redundant under that rule. V8A's Lane B event telemetry and Scout path seeding stay.
- **Paths.** Take V8C's interactive reach (`~`, `../`, absolute, canonical labels) and the direct `@self` / `secrets.json` checks. Keep V8A's `relpath.py` normalizer, which carries the `.lstrip("./")` fix.
- **Shell.** Keep both sides. From V8A: post-run hash revert in place of the lexical protected-write check, the 30 s exploration timeout, and root-scan rewrite. From V8C: `build_subprocess_env`, the head/tail ring buffer, the firehose kill at 16/64 MB with exit 137, and the S6/S7/S9 exemptions. If both edited the same guard regex, the effect-based version wins.
- **Draft gate and MMU.** Keep V8A's two-lock `DRAFT_GATE_LOCKED` cap and adaptive `per_call_ceiling`. Layer in V8C's `draft_gate_exhausted` flag and `runtime_ctx` argument.
- **Strategist.** V8A's control flow is the spine: Lane A close and Lane B routing. Apply V8C's exclusion-provenance rule and the G9 prose-only nudge skip inside it.
- **Providers.** V8A wins on provider routing, including the selected-provider fix that came from 0.15.1, and on the adaptive `observed_s` call ceiling. Apply V8C's removal of the `BANNED_PROVIDER_WORDS` fallback. Do not layer V8C's median-duration ceiling on top of V8A's observed-call ceiling.
- **Tests.** Merge the assertions from both sides, then retarget identity assertions to `hfx-v8b`.

The recorded conflict resolutions are in `MERGE_NOTES.md`. Clean merges include the YOLO modules, `INTERACTIVE_CONFIG` horizons, the YOLO disclosure, `test_profile_envelopes.py`, and `test_guard_false_positives.py`.

## 3. Eval hypothesis versus V8A

The comparison arm is `hfx-v8a` on the same model, provider pin, judge, and window. Primary model `qwen/qwen4-35b-a3b`, pinned to `primeintellect/fp8` with `allow_fallbacks: false`. Judge `anthropic/claude-sonnet-5.5` pinned to `anthropic`. Suite `SAGE-50-V1`. Window: 600 s wall, 60 turns, 1,000,000 token ceiling.

Eval-side behavior changes by design, which is what V8B versus V8A is meant to measure: universal advisory leases, the 16 MB firehose, and S9/S11 false-positive cleanup. `eval` Zone 1 bytes stay those of V8A, except where V8C itself changed them. Interactive YOLO changes (ambient credentials, sibling reach, test edits, YOLO disclosure) are product behavior; they should not rewrite the eval envelope.

A healthy V8B eval trial emits `hotfix_v8a_lane` and does not emit fallback events. Interactive Hotfix Coder uses `hop0_interactive` and does not emit that event; the eval and `fast_path` routes do.

The SAGE-50-V1 cell itself is out of scope for this document. The docket that describes it is `sage-bench` `evals/config/docket_sage50_v8b.json`. Until `repos/hotfix` itself sits on a `develop` checkout that contains `generations/hfx-v8b`, evals resolve the folder by setting `HOTFIX_GENERATIONS_DIR` to a `develop` checkout's `generations/` directory. Do not copy the folder by hand, and do not switch a live eval checkout off its current branch just to expose V8B.

## 4. Identity and registry

The frozen tree declares `HARNESS_GENERATION = "HFX-V8B"`, `HARNESS_ID = "hfx-v8b"`, and `__version__ = "0.15.1"`. The folder's internal `data/generations.json` carries an `hfx-v8b` row with no `branch` key. The shipped registry on `develop` is unchanged: V8B is not a release generation.

`GENERATION.json` records `source.kind` `folder` and the note `V8A + V8C YOLO layer, three-way merge over hfx-v7c`. After the folder is committed, it is immutable. A later change is a new frozen folder.

## 5. Out of scope

Running the full SAGE-50-V1 cell. Promoting V8B or shipping it in a release. Changing V8A, V8C, or the V7A built-in harness.
