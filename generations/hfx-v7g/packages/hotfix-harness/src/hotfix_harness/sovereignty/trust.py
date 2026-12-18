"""Workspace repository trust registry gating repo-local MCP, skills, and CHRON configs."""

import json
import os
import time

from hotfix_harness.config import hotfix_home, is_unscoped_home_cwd


def _trust_file(home_dir=None):
    return os.path.join(home_dir or hotfix_home(), "trusted_repos.json")


def _load_registry(home_dir=None):
    path = _trust_file(home_dir)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_registry(reg, home_dir=None):
    path = _trust_file(home_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(reg, handle, indent=2, sort_keys=True)


def is_repo_trusted(cwd, home_dir=None):
    """Return True only when ``os.path.realpath(cwd)`` (or an ancestor) was explicitly trusted."""
    if not cwd:
        return False
    real = os.path.realpath(os.path.abspath(cwd))
    reg = _load_registry(home_dir)
    for trusted_root in reg:
        if real == trusted_root or real.startswith(trusted_root + os.sep):
            return True
    return False


def trust_repo(cwd, home_dir=None, ledger=None):
    """Mark ``cwd`` as trusted for project-local ``.tfc/mcp.json``, skills, and ``chron.json``.

    The home directory itself is refused: a home launch is not a project, ``<home>/.hotfix``
    is the Hotfix home rather than a project extension folder, and a trust entry for the
    entire home tree would silently authorize every repository beneath it.
    """
    if is_unscoped_home_cwd(cwd):
        raise ValueError(
            "The home directory is not a project and cannot be trusted. Name the repository you "
            "want to work in, or switch with /cd <path>."
        )
    real = os.path.realpath(os.path.abspath(cwd))
    reg = _load_registry(home_dir)
    reg[real] = {"trusted_at": round(time.time(), 3)}
    _save_registry(reg, home_dir)
    if ledger is not None:
        ledger.append("repo_trusted", {"cwd": real}, actor="user")
    return real


def revoke_repo_trust(cwd, home_dir=None, ledger=None):
    """Remove ``cwd`` from the trusted workspace registry."""
    real = os.path.realpath(os.path.abspath(cwd))
    reg = _load_registry(home_dir)
    removed = reg.pop(real, None) is not None
    _save_registry(reg, home_dir)
    if ledger is not None and removed:
        ledger.append("repo_trust_revoked", {"cwd": real}, actor="user")
    return removed
