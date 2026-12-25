"""The identity half of the V8F self-introspection report, for the Coder's ``/self`` line.

The Coder's ``/self`` command reads ``identity["harness_version"]`` and
``identity["git_state"]`` from ``build_self_introspection_report``. NEO-01A has no
introspection tool for the model, so this module keeps only that identity block.
"""

import subprocess

from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__
from hotfix_harness.tools.common import harness_package_root


def _git(root, *args):
    """Return the stripped stdout of one git command in ``root``, or ``""`` on any failure."""
    try:
        result = subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def _git_state(root):
    """Return ``"<branch>@<short sha>"`` for a source checkout, or ``""`` for an installed or forged copy."""
    sha = _git(root, "rev-parse", "--short", "HEAD")
    if not sha:
        return ""
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD") or "detached"
    return "%s@%s" % (branch, sha)


def build_self_introspection_report(session, section="summary"):
    """Return ``{"identity": {...}}`` describing which harness build is running.

    ``session`` is the live ``NeoSession``; ``section`` is accepted for the V8F
    call shape and ignored. Example identity::

        {"harness_generation": "NEO-01A", "harness_id": "neo-01a",
         "harness_version": "0.1.0", "git_state": "",
         "active_model": "qwen/qwen4-35b-a3b"}
    """
    root = harness_package_root()
    config = getattr(session, "config", None) or {}
    identity = {
        "harness_generation": HARNESS_GENERATION,
        "harness_id": HARNESS_ID,
        "harness_version": __version__,
        "active_build_source": root,
        "git_state": _git_state(root),
        "active_provider": config.get("default_provider"),
        "active_model": config.get("default_model"),
    }
    return {"identity": identity}
