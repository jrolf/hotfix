"""Workspace repository trust registry gating repo-local MCP, skills, and CHRON configs."""

import json
import os
import time

from hotfix_harness.config import hotfix_home, is_unscoped_home_cwd


def _trust_file(home_dir=None):
    return os.path.join(home_dir or hotfix_home(), "trusted_repos.json")


def _untrusted_file(home_dir=None):
    return os.path.join(home_dir or hotfix_home(), "untrusted_repos.json")


def _load_json_dict(path):
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_json_dict(path, reg):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(reg, handle, indent=2, sort_keys=True)


def is_repo_trusted(cwd, home_dir=None, profile="interactive"):
    """Return True when ``cwd`` is trusted under ``profile``.

    In ``eval`` profile (and on unscoped ``~``), returns False so benchmark trials stay
    hermetic and ``~`` never double-loads ``~/.hotfix`` as project extensions. In
    ``interactive`` profile, workspaces are trusted by default unless explicitly revoked
    in ``<HOTFIX_HOME>/untrusted_repos.json``.
    """
    if not cwd or is_unscoped_home_cwd(cwd):
        return False
    if str(profile or "interactive").strip().lower() == "eval":
        return False
    real = os.path.realpath(os.path.abspath(cwd))
    untrusted = _load_json_dict(_untrusted_file(home_dir))
    for revoked_root in untrusted:
        if real == revoked_root or real.startswith(revoked_root + os.sep):
            return False
    return True


def trust_repo(cwd, home_dir=None, ledger=None):
    """Mark ``cwd`` as trusted for project-local ``.hotfix/mcp.json``, skills, and ``chron.json``.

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
    untrusted = _load_json_dict(_untrusted_file(home_dir))
    if real in untrusted:
        untrusted.pop(real, None)
        _save_json_dict(_untrusted_file(home_dir), untrusted)
    reg = _load_json_dict(_trust_file(home_dir))
    reg[real] = {"trusted_at": round(time.time(), 3)}
    _save_json_dict(_trust_file(home_dir), reg)
    if ledger is not None:
        ledger.append("repo_trusted", {"cwd": real}, actor="user")
    return real


def revoke_repo_trust(cwd, home_dir=None, ledger=None):
    """Record ``cwd`` in ``untrusted_repos.json`` and remove it from ``trusted_repos.json``."""
    real = os.path.realpath(os.path.abspath(cwd))
    reg = _load_json_dict(_trust_file(home_dir))
    removed_trusted = reg.pop(real, None) is not None
    _save_json_dict(_trust_file(home_dir), reg)

    untrusted = _load_json_dict(_untrusted_file(home_dir))
    already_revoked = real in untrusted
    untrusted[real] = {"revoked_at": round(time.time(), 3)}
    _save_json_dict(_untrusted_file(home_dir), untrusted)
    if ledger is not None and (removed_trusted or not already_revoked):
        ledger.append("repo_trust_revoked", {"cwd": real}, actor="user")
    return True
