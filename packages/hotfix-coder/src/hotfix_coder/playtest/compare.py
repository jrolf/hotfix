"""Run one drawn batch once for each harness id.

The seed and the scenario files stay the same. Each harness writes its own
batch directory. ``across.md`` in the compare directory has one section per
scenario, with the cells side by side. The note does not score the cells.
"""

import json
import os

from hotfix_coder.playtest.session import run_batch
from hotfix_coder.playtest.world import PlaytestError, default_vault_dir


def run_compare(batch_path, harness_ids=None, cache_dir=None, vault_dir=None):
    """Run ``batch_path`` once per harness id and write the side-by-side note."""
    ids = [item for item in (harness_ids or []) if item]
    if len(ids) < 2:
        raise PlaytestError("compare needs at least two --harness ids.")
    vault = vault_dir or default_vault_dir()
    with open(batch_path, "r", encoding="utf-8") as handle:
        document = json.load(handle)
    base = str(document.get("id") or "compare")
    cells = []
    for harness_id in ids:
        cell_id = "%s-%s" % (base, harness_id)
        cell_batch = _rewrite_batch(batch_path, document, cell_id, harness_id)
        run_batch(cell_batch, cache_dir=cache_dir, vault_dir=vault)
        cells.append((harness_id, cell_id))
    out_dir = os.path.join(vault, "debriefs", "compare-%s" % base)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "across.md")
    lines = ["# Compare", "", "Batch `%s`." % base, ""]
    scenario_ids = []
    for name in document.get("scenarios") or []:
        scenario_ids.append(os.path.splitext(os.path.basename(name))[0])
    for scenario_id in scenario_ids:
        lines.append("## %s" % scenario_id)
        lines.append("")
        for harness_id, cell_id in cells:
            debrief = os.path.join(vault, "debriefs", cell_id, "%s.md" % scenario_id)
            if os.path.isfile(debrief):
                lines.append("- %s: `%s`" % (harness_id, debrief))
            else:
                lines.append("- %s: no debrief" % harness_id)
        lines.append("")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines).rstrip() + "\n")
    return path


def _rewrite_batch(batch_path, document, cell_id, harness_id):
    """Write a copy of the batch whose id and harness are this cell."""
    folder = os.path.dirname(os.path.abspath(batch_path))
    copied = dict(document)
    copied["id"] = cell_id
    defaults = dict(copied.get("defaults") or {})
    copied["defaults"] = defaults
    path = os.path.join(folder, "compare-%s.json" % harness_id)
    # The harness id rides in the batch defaults, which apply_defaults copies onto each scenario.
    defaults["harness"] = {"id": harness_id}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(copied, handle, indent=2)
        handle.write("\n")
    return path
