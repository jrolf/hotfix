# Harness generation bundles

This folder ships one archive per registered harness generation that is not the installed package, for example `hfx-v7a.tar.gz` and `hfx-v8d.tar.gz`. The installed package is V7C and needs no bundle. Pinning any other 7-series or 8-series id unpacks that archive.

The archives are not tracked in git. `scripts/release.py` builds them for every release: for each generation in `hotfix_harness/data/generations.json` it reads the frozen folder `generations/<id>/`, verifies `GENERATION.json`, and packs `packages/hotfix-harness/src`, `packages/hotfix-harness/tests`, `packages/hotfix-coder/src`, and `packages/hotfix-studio/src` with a `generation.json` record (`id`, `release`, `git_ref`, `git_commit`). The live tree's harness, coder, and studio suites are the release tests. A frozen folder is a hash-verified snapshot, so the release does not re-run suites that cannot be edited after the folder is written. `hotfix generation test` is the check to run before a generation is preserved. The wheel includes the archives through hatch `artifacts` in `packages/hotfix-coder/pyproject.toml`.

At runtime `hotfix_harness.generations.ensure_generation_folder` unpacks a bundle into `~/.hotfix/versions/hotfix-<generation>` the first time someone pins or switches to that generation, and again after an upgrade ships a newer bundle. The folder is only a cache: deleting it is safe, and the next use rebuilds it.

A development checkout normally has no bundles here. Generations then come from folders built with `hotfix generation forge <hfx-id>`. The governing rule for generation identity, folders, and Hotfix Coder switching is [`docs/HARNESS_VERSIONING.md`](../../../../../docs/HARNESS_VERSIONING.md).
