# Frozen harness generations (`generations/`)

One folder per harness generation that has ever been scored, each holding the complete source of that generation as it ran. An eval cell, a bug hunt, or a comparison against an old design runs from this folder. Nobody has to check out an old commit or keep a version branch. The governing rule for why generations are folders, and how Hotfix Coder switches among them, is [`docs/HARNESS_VERSIONING.md`](../docs/HARNESS_VERSIONING.md). Live-package unit tests follow [`docs/TESTING.md`](../docs/TESTING.md). A frozen folder keeps the tests it shipped with and is never edited to match a later live cut.

## Layout

```text
generations/<id>/
    GENERATION.json
    packages/
        hotfix-harness/{src,tests,pyproject.toml}
        hotfix-coder/{src,tests,pyproject.toml}      when the generation had a coder
        hotfix-studio/{src,tests,pyproject.toml}     when the generation had a studio
```

The `packages/` shape is the same shape `git archive packages` gives, so `fork_harness_version(checkout_root=...)` builds it unchanged.

`GENERATION.json` fields:

- `id`, `label`, `version`: the generation id (`hfx-v7b`), its badge, and the `__version__` the tree declares.
- `harness_id`: the `HARNESS_ID` the tree declares. Empty for a tree that predates the constant (V5C).
- `source`: where the bytes came from. `kind` is `git` or `folder`; `ref` and `commit` for git sources; `dirty` when the source tree had uncommitted changes; `note` in words.
- `source_hash`: the digest `compute_source_tree_hash` gives `packages/hotfix-harness/src/hotfix_harness`. It is the number recorded in every eval trial's `build_identity`, so a result can be matched to a folder.
- `signature_events`: event types a healthy trial of this generation contains. `fallback_events`: event types a healthy trial never contains, because they mean the generation fell back to older behavior. An eval smoke check fails a generation whose signature events never appear or whose fallback events do, which is how a quiet fallback to V7A gets caught.
- `eval_settings`: settings an eval adapter layers on top of the build.

## Rules

- **A folder is never edited in place.** `read_generation_folder` refuses a tree whose bytes no longer hash to `source_hash`, and `tests/test_frozen_generations.py` checks every committed folder. A change is a new frozen folder with a new hash.
- **Folders hold only what ran.** No `.env`, no home-directory paths, no caches. `scripts/freeze_generation.py` refuses a tree that has any.
- **The speech word list scan skips this folder.** Old trees keep the wording they shipped with.
- **`develop` is the development line.** A folder is a frozen copy of a commit on `develop` (or of a build no single commit describes). Do not merge a folder back into the shared harness. Do not keep a version-specific branch as the source of truth for a generation.
- **Name a preserved generation a frozen folder.** Write it with `scripts/freeze_generation.py`. Never give that folder, or any other live object, a second name.

## Making and using a folder

```bash
python3 scripts/freeze_generation.py hfx-v7b --ref develop
python3 scripts/freeze_generation.py hfx-v7a --from-folder ~/.hotfix/versions/hotfix-v7a --note "..."
python3 scripts/freeze_generation.py hfx-v8d --from-packages /path/to/staging --note "..."
```

The eval resolver in `sage-bench` builds a runnable side-by-side folder from here with `forge_from_generation_folder(generations/<id>)`. The same call works by hand from a Python shell to run an old generation. A release packs every registered generation that is not the installed package from these same folders.

`hfx-v8b` is the frozen V8A-plus-YOLO generation. Its design, merge rules, and eval hypothesis versus V8A are in [`docs/HOTFIX_V8B_MASTER_PLAN.md`](../docs/HOTFIX_V8B_MASTER_PLAN.md).

`hfx-v8d` is the frozen V8D generation: a universal warm direct spine with friction-triggered escalation, built beside `hfx-v8b`. Signature event `hotfix_v8d_adaptive_spine`.

`hfx-v8e` is V8D with budget-aware clocks and evidence-based latches, built beside `hfx-v8d`. Signature events are `hotfix_v8e_route` and `hotfix_v8e_adaptive_spine`. See [`docs/HOTFIX_V8E_MASTER_PLAN.md`](../docs/HOTFIX_V8E_MASTER_PLAN.md).

`hfx-v8f` is V8E with translated shell inspection, a workspace primer, and a non-blocking scout, built beside `hfx-v8e`. Signature events are `hotfix_v8f_route` and `hotfix_v8f_adaptive_spine`. See [`docs/HOTFIX_V8F_MASTER_PLAN.md`](../docs/HOTFIX_V8F_MASTER_PLAN.md).

`neo-01a` is the first frozen folder of the NEO family: a new elemental kernel (one agent loop, a job table, a notice queue, and a status render) inside a compatibility shell adopted from the V8 line. Its signature events are `hotfix_neo_route` and `hotfix_neo_close`. The certified Qwen 4 cell is hash `23910959`. Later registered members are `neo-01b` through `neo-01f`, `neo-02` through `neo-02d`, and `neo-03`, `neo-03a`, `neo-03b`, `neo-03d`. The family, its rules, and how to add the next member are in [`docs/NEO_FAMILY.md`](../docs/NEO_FAMILY.md). Do not edit a NEO folder in place.

## ThoughtFlow Coder generations

`generations/tfc-v4c/` is the frozen ThoughtFlow Coder V4c (`0.4.2a0`, commit `19785c0`). It is not a Hotfix tree: the package is `tfc/` (plus `tests/` and `pyproject.toml`), it needs only `thoughtflow` and `numpy`, and evals run it directly with `PYTHONPATH=generations/tfc-v4c`. `source_hash` is the hash of `tfc/` under the same rule Hotfix trees use. Write one with `python3 scripts/freeze_generation.py tfc-v4c --tfc-from <project tree>`; absolute home paths in docstrings are rewritten to `/home/user` and the change is noted in `GENERATION.json`.
