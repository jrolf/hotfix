"""Package-root locators shared by the version forge and the Coder interface.

Adopted from HFX-V8F ``tools/common.py`` (the three locators only). The rest of
that module served V8F's tool layer, which NEO replaces with ``neo/tools.py``.
"""

import importlib.util
import os


def harness_package_root():
    """Return the real filesystem directory of the active ``hotfix_harness`` package (``@self``)."""
    return os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _package_dir(module_name):
    """Return the real directory of ``module_name`` without importing it (``None`` when absent)."""
    spec = importlib.util.find_spec(module_name)
    origin = getattr(spec, "origin", None) if spec is not None else None
    if not origin or origin == "namespace":
        return None
    return os.path.realpath(os.path.dirname(origin))


def coder_package_root():
    """Return the directory of the ``hotfix_coder`` package on ``sys.path``, or ``None``."""
    return _package_dir("hotfix_coder")


def studio_package_root():
    """Return the directory of the ``hotfix_studio`` package, or ``None``."""
    return _package_dir("hotfix_studio")
