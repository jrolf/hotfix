# Harness generation bundles

This folder ships one archive per registered harness generation that is not the default, for example `hfx-v7b.tar.gz` and `hfx-v7c.tar.gz`. The default generation (V7A) is the installed package itself and needs no bundle.

The archives are not tracked in git. `scripts/release.py` builds them for every release: for each generation in `hotfix_harness/data/generations.json` it reads the frozen folder `generations/<id>/`, verifies `GENERATION.json` and `source_hash`, checks identity and forbidden tokens, and packs `packages/hotfix-harness/src`, `packages/hotfix-harness/tests`, `packages/hotfix-coder/src`, and `packages/hotfix-studio/src` with a `generation.json` record (`id`, `release`, `git_ref`, `git_commit`, `source_hash`). The live battery already proved the tree being released. A frozen folder keeps the tests it shipped with, and the release gate does not re-run those historical suites. The wheel includes the archives through hatch `artifacts` in `packages/hotfix-coder/pyproject.toml`. Live-package unit tests follow [`docs/TESTING.md`](../../../../../docs/TESTING.md).

At runtime `hotfix_harness.generations.ensure_generation_folder` unpacks a bundle into `~/.hotfix/versions/hotfix-<generation>` the first time someone pins or switches to that generation, and again after an upgrade ships a newer bundle. The folder is only a cache: deleting it is safe, and the next use rebuilds it.

A development checkout normally has no bundles here. Generations then come from folders built with `hotfix generation forge <hfx-id>`. The governing rule for generation identity, folders, and Hotfix Coder switching is [`docs/HARNESS_VERSIONING.md`](../../../../../docs/HARNESS_VERSIONING.md).
