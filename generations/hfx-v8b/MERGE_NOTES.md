# HFX-V8B merge notes

V8B is V8A plus the V8C YOLO layer. The shared base is `generations/hfx-v7c/`. Ours is `generations/hfx-v8a/`. Theirs is `generations/hfx-v8c/`.

The merge is rerunnable. Copy V8A to `generations/hfx-v8b/`, then for every path V8C changed relative to V7C run `git merge-file` with V8B as ours, V7C as base, and V8C as theirs. Resolve the conflicts below the same way if V8C's bytes change before this folder is frozen.

## Conflict resolutions

- `hotfix_harness/__init__.py`: identity rewritten to `HFX-V8B` / `hfx-v8b` at package version `0.15.1`.
- `data/generations.json`: kept V8A's rows and added an `hfx-v8b` row with no `branch` key.
- `llm_factory.py`: kept V8A's adaptive `per_call_ceiling` (`observed_s`, decayed slowest successful call). V8C's median-duration ceiling was a second adaptive scheme on the same function and was not layered on top.
- `prompt/roles/strategist_interactive.md`: identity examples set to `HFX-V8B`.
- `roles/contracts.py` and `roles/strategist.py`: took V8C's `normalize_rel_or_workspace_path` at the conflicted call sites. V8A's `relpath.normalize_rel_path` stays imported for the call sites V8C did not change.
- `roles/draft_gate.py` and `roles/mmu_agent.py`: kept V8A's two-lock cap (`prior_locks`, `v8a_draft_gate_max_locks`, `enable_v8a_guard_repairs`). Layered V8C's `draft_gate_exhausted` flag and `runtime_ctx` argument onto that cap.
- `tools/bash_scoped.py`: took V8C's site-packages mutation regex, which also catches a write whose path comes before the mutating verb. Kept V8A's `_NULL_REDIRECT_RE.sub("", ...)` call.
- `tools/common.py`: took V8C's helper functions, interactive declarative `.hotfix` writes, universal advisory lease, and `normalize_rel_or_workspace_path`. V8A's `relpath.py` remains the shared lstrip fix.
- `tests/test_v3b_warm_spine_and_shell_guard.py`: kept V8A's comment that the post-command hash check reverts the write.
- `tests/test_v5_slice4_self_awareness.py` and `tests/test_v7a_launch_anywhere.py`: identity assertions retargeted to `HFX-V8B` / `hfx-v8b`.

## Clean merges

Every other V8C path applied without a conflict, including the YOLO modules, `INTERACTIVE_CONFIG` horizons, the YOLO disclosure, `test_profile_envelopes.py`, and `test_guard_false_positives.py`.
