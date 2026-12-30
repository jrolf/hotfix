"""Read the profile stamp written into a forged or packed variant build.

``NEO_PROFILE.json`` sits beside the ``hotfix_harness`` package root and
holds ``{"profile": "<id>", "label": "<label>"}``. An unstamped tree is the
base profile ``neo-06``.
"""

import json
import os


def _stamp_path():
    """Return the stamp path next to the package root, or ``""`` when missing."""
    here = os.path.dirname(os.path.abspath(__file__))
    package_root = os.path.dirname(here)
    return os.path.join(package_root, "NEO_PROFILE.json")


def stamped_profile():
    """Return the stamped profile id, or ``neo-06`` when the stamp is absent."""
    path = _stamp_path()
    if not os.path.isfile(path):
        return "neo-06"
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return "neo-06"
    named = str((doc or {}).get("profile") or "").strip()
    if named:
        return named
    return "neo-06"
