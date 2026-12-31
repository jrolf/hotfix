Packaged default model provider catalog merged at runtime with ``<HOTFIX_HOME>/models.json`` and ``<cwd>/.hotfix/models.json``.

`generations.json` is the harness generation registry: `default` names the generation every install runs unless someone pins another (`hfx-v7a`), and `generations` lists every generation a release ships, each with `id`, `label`, `status` (`default`, `certified`, or `experimental`), the `branch` it is developed on, and a one-line `summary`. `hotfix_harness/generations.py` reads it, and `scripts/release.py` builds a bundle for every non-default row.
