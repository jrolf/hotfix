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

This repository ships six frozen folders: `neo-01c`, `neo-01f`, `neo-03a`, `neo-03c`, `neo-03d`, and `neo-04a`, and three working folders: `neo-04b`, `neo-05`, which the owner allowed as a second working folder until the 05 series is decided, and `neo-06`, which the owner allowed as a third working folder until the 06 series is scored. `neo-04b` stays working. The default is `neo-06b`, the Flame variant stamped from `neo-06`. Each working folder is edited in place, re-stamped with `python3 scripts/restamp_generation.py <id>` after each edit, and scored only at a stamped hash. `scripts/freeze_generation.py` ends that state. The `neo-05` variants `neo-05a`, `neo-05b`, and `neo-05c` have no folder of their own while the series is working: forge builds them from `generations/neo-05/` and stamps the profile. The `neo-06` variants `neo-06a`, `neo-06b`, and `neo-06c` work the same way from `generations/neo-06/`. `scripts/freeze_generation.py --variant <id>` writes a frozen folder for one variant when the owner asks. Every generation from `neo-04a` onward ships the skill loader (`hotfix_harness/prompt/skills.py`), and its interactive session reads the `skill_dirs` setting. That is how Hotfix Coder layers its own skills onto whichever harness is running. `tests/test_generation_folders.py` refuses a later folder without it. A bare session loads no skills. An eval session loads only the harness skills in the profile deck: `neo-05` and `neo-06` load none, and the 05 Spark, Flame, and Blaze variants load their own decks. Earlier generations are kept outside this repository. The family, its rules, and how to add the next member are in [`docs/NEO_FAMILY.md`](../docs/NEO_FAMILY.md). Do not edit a frozen NEO folder in place.

## ThoughtFlow Coder generations

ThoughtFlow Coder generations from before HFX-V7A are kept outside this repository. `python3 scripts/freeze_generation.py tfc-v4c --tfc-from <project tree> --out-root <lab generations folder>` writes one there.
