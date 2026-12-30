"""Stamp a working-folder build as one named variant.

A variant is not its own source tree. The forge builds from the parent
``generations/<id>/`` folder and then this script writes the profile into
the build::

    python3 scripts/stamp_variant.py <build folder> neo-05a

The script writes ``NEO_PROFILE.json`` and changes ``HARNESS_ID`` and
``HARNESS_GENERATION`` in the build's copy of ``hotfix_harness/__init__.py``.
It refuses a profile id that ``PROFILES`` does not hold, and it refuses a
base id because the base needs no stamp.
"""

import argparse
import json
import os
from pathlib import Path
import re
import sys


REPO = Path(__file__).resolve().parent.parent


def _profile_module(build_folder):
    """Return the profile module path inside a forged build or a packages tree."""
    candidates = [
        Path(build_folder) / "src" / "hotfix_harness" / "neo" / "profile.py",
        Path(build_folder) / "packages" / "hotfix-harness" / "src" / "hotfix_harness" / "neo" / "profile.py",
        Path(build_folder) / "hotfix_harness" / "neo" / "profile.py",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _init_module(build_folder):
    """Return the harness ``__init__.py`` inside a forged build or a packages tree."""
    candidates = [
        Path(build_folder) / "src" / "hotfix_harness" / "__init__.py",
        Path(build_folder) / "packages" / "hotfix-harness" / "src" / "hotfix_harness" / "__init__.py",
        Path(build_folder) / "hotfix_harness" / "__init__.py",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _stamp_path(build_folder):
    """Return where ``NEO_PROFILE.json`` belongs for this build layout."""
    init_path = _init_module(build_folder)
    if init_path is None:
        return None
    return init_path.parent / "NEO_PROFILE.json"


def load_profiles(build_folder):
    """Return ``PROFILES`` and ``VARIANT_LABELS`` from the build's own profile module."""
    path = _profile_module(build_folder)
    if path is None:
        raise SystemExit("No neo/profile.py in %s." % build_folder)
    namespace = {}
    exec(path.read_text(encoding="utf-8"), namespace)
    return namespace.get("PROFILES") or {}, namespace.get("VARIANT_LABELS") or {}


def stamp_variant(build_folder, profile_id):
    """Stamp ``build_folder`` as ``profile_id`` and return the stamp document."""
    profile_id = str(profile_id or "").strip().lower()
    profiles, labels = load_profiles(build_folder)
    if profile_id not in profiles:
        raise SystemExit("Unknown profile %r. Known profiles: %s." % (profile_id, ", ".join(sorted(profiles))))
    if profile_id not in labels:
        raise SystemExit("%s is the base and is not stamped." % profile_id)
    label = labels.get(profile_id) or profile_id.upper()
    init_path = _init_module(build_folder)
    stamp_path = _stamp_path(build_folder)
    if init_path is None or stamp_path is None:
        raise SystemExit("No hotfix_harness/__init__.py in %s." % build_folder)
    text = init_path.read_text(encoding="utf-8")
    text = re.sub(r'(?m)^HARNESS_ID\s*=\s*"[^"]*"', 'HARNESS_ID = "%s"' % profile_id, text)
    text = re.sub(r'(?m)^HARNESS_GENERATION\s*=\s*"[^"]*"', 'HARNESS_GENERATION = "%s"' % label, text)
    init_path.write_text(text, encoding="utf-8")
    doc = {"profile": profile_id, "label": label}
    stamp_path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return doc


def main(argv=None):
    """Command line: stamp one build folder as one variant."""
    parser = argparse.ArgumentParser(description="Stamp a working-folder build as one variant.")
    parser.add_argument("build_folder")
    parser.add_argument("profile_id")
    args = parser.parse_args(argv)
    doc = stamp_variant(args.build_folder, args.profile_id)
    print(json.dumps(doc, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
