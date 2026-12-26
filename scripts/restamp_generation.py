"""Record the current source hash of a working generation folder.

A frozen folder under ``generations/`` never changes. The one folder whose
``GENERATION.json`` says ``"working": true`` is still being developed, so its
recorded hash has to follow its bytes. Run this after every edit to it::

    python3 scripts/restamp_generation.py neo-04a

The script refuses every folder that is not marked working. To freeze the
folder later, use ``scripts/freeze_generation.py``.
"""

import argparse
import json
from pathlib import Path
import sys


REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packages" / "hotfix-harness" / "src"))

from hotfix_harness.ext.version_forge import GENERATION_FILE_NAME, compute_source_tree_hash  # noqa: E402


def restamp(folder):
    """Write the folder's current source hash into its document and return the hash."""
    doc_path = Path(folder) / GENERATION_FILE_NAME
    doc = json.loads(doc_path.read_text(encoding="utf-8"))
    if doc.get("working") is not True:
        raise ValueError("%s is frozen. Only a folder marked working can be re-stamped." % Path(folder).name)

    package = Path(folder) / "packages" / "hotfix-harness" / "src" / "hotfix_harness"
    doc["source_hash"] = compute_source_tree_hash(str(package))
    doc_path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return doc["source_hash"]


def main():
    """Re-stamp the named generation and print its new hash."""
    parser = argparse.ArgumentParser(description="Re-stamp a working generation folder.")
    parser.add_argument("generation_id", help="for example neo-04a")
    args = parser.parse_args()
    try:
        digest = restamp(REPO / "generations" / args.generation_id)
    except (OSError, ValueError) as exc:
        sys.stderr.write("restamp: %s\n" % exc)
        return 1
    print("%s %s" % (args.generation_id, digest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
