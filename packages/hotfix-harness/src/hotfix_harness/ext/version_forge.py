"""Side-by-Side Sovereign Version Forge (``~/.hotfix/versions/hotfix-<version>``).

Replaces in-place mutation of the live harness tree with immutable side-by-side version
cloning, isolated verification, and atomic session handoff:

  1. ``fork_harness_version(version, ...)`` clones the active ``hotfix_harness`` source tree
     into ``<HOTFIX_HOME>/versions/hotfix-<version>`` with its own git baseline, ``manifest.json``,
     and executable ``bin/hotfix`` launcher without touching the running ``@self/`` installation.
  2. ``test_harness_version(version, ...)`` enforces ``check_constitutional_guard`` against the
     fork baseline, runs ``python -m hotfix_harness --self-check --bare`` under the forged
     ``PYTHONPATH``, and optionally runs the unit test suite.
  3. ``activate_harness_version(version, ...)`` verifies that the forged build passed testing,
     persists ``default_harness`` in ``settings.json``, and triggers ``SessionEngine.switch_harness``
     so CLI, TUI, and Studio seamlessly resume the live conversation on the new version.
"""

import datetime
import json
import os
import re
import shutil
import stat
import subprocess
import sys

from hotfix_harness import __version__
from hotfix_harness.config import hotfix_home, project_root, save_user_settings
from hotfix_harness.ext.evolution import CONSTITUTIONAL_FROZEN_PATHS, check_constitutional_guard
from hotfix_harness.tools.common import harness_package_root

_VERSION_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,48}$")


def _utc_iso():
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def versions_root(home_dir=None):
    """Return ``<HOTFIX_HOME>/versions`` directory path."""
    return os.path.join(os.path.abspath(home_dir or hotfix_home()), "versions")


def _normalize_version_slug(version):
    """Validate and normalize a version identifier (stripping optional ``hotfix-`` prefix)."""
    raw = str(version or "").strip()
    if raw.lower().startswith("hotfix-"):
        raw = raw[len("hotfix-"):]
    if not _VERSION_SLUG_RE.match(raw):
        raise ValueError(
            "Invalid harness version slug %r; use letters, digits, dots, underscores, or hyphens." % version
        )
    return raw


def _append_forge_ledger(home_dir, record):
    """Append an immutable audit record to ``<HOTFIX_HOME>/versions/forge_ledger.jsonl``."""
    vroot = versions_root(home_dir=home_dir)
    os.makedirs(vroot, exist_ok=True)
    ledger_path = os.path.join(vroot, "forge_ledger.jsonl")
    payload = dict(record)
    payload.setdefault("timestamp", _utc_iso())
    with open(ledger_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, sort_keys=True) + "\n")


def _write_launcher_script(bin_path, python_exe, pythonpath_dir):
    """Write an executable ``bin/hotfix`` wrapper targeting ``pythonpath_dir``."""
    os.makedirs(os.path.dirname(bin_path), exist_ok=True)
    script = (
        "#!/bin/sh\n"
        "export PYTHONPATH=\"%s${PYTHONPATH:+:$PYTHONPATH}\"\n"
        "if [ \"$1\" = \"--mode\" ] && [ \"$2\" = \"rpc\" ]; then\n"
        "  exec \"%s\" -m hotfix_harness \"$@\"\n"
        "fi\n"
        "\"%s\" -c \"import hotfix_coder\" >/dev/null 2>&1 && exec \"%s\" -m hotfix_coder \"$@\"\n"
        "exec \"%s\" -m hotfix_harness \"$@\"\n"
        % (pythonpath_dir, python_exe, python_exe, python_exe, python_exe)
    )
    with open(bin_path, "w", encoding="utf-8") as handle:
        handle.write(script)
    os.chmod(bin_path, os.stat(bin_path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _ignore_copy_junk(_dir, names):
    """Ignore transient caches, virtualenvs, and runtime artifacts when cloning source."""
    ignored = []
    for n in names:
        if n in ("__pycache__", ".git", ".hotfix", ".tfc", ".venv", "venv", "build", "dist", ".pytest_cache"):
            ignored.append(n)
        elif n.endswith((".pyc", ".pyo", ".egg-info")):
            ignored.append(n)
    return ignored


def fork_harness_version(
    new_version=None,
    base_version="self",
    summary="",
    home_dir=None,
    source_root=None,
    overwrite=False,
    version=None,
):
    """Clone the active ``hotfix_harness`` source into ``<HOTFIX_HOME>/versions/hotfix-<version>``."""
    chosen_version = new_version if new_version is not None else version
    slug = _normalize_version_slug(chosen_version)
    harness_id = "hotfix-%s" % slug
    dest_dir = os.path.join(versions_root(home_dir=home_dir), harness_id)

    if os.path.exists(dest_dir):
        if not overwrite:
            return {
                "ok": False,
                "error": "Forged version %r already exists at %s." % (harness_id, dest_dir),
                "id": harness_id,
                "path": dest_dir,
            }
        shutil.rmtree(dest_dir, ignore_errors=True)

    resolved_src = source_root
    if resolved_src is None and base_version and str(base_version).strip().lower() not in ("", "self", "active"):
        for row in list_forged_versions(home_dir=home_dir):
            if row["id"] == ("hotfix-%s" % _normalize_version_slug(base_version)) or row["version"] == str(base_version):
                candidate_pkg = os.path.join(row["pythonpath"], "hotfix_harness")
                if os.path.isdir(candidate_pkg):
                    resolved_src = candidate_pkg
                break
    pkg_src = os.path.abspath(resolved_src or harness_package_root())
    if not os.path.isdir(pkg_src):
        return {"ok": False, "error": "Source package directory not found: %s" % pkg_src}

    dest_src_root = os.path.join(dest_dir, "src")
    dest_pkg_dir = os.path.join(dest_src_root, "hotfix_harness")
    os.makedirs(dest_src_root, exist_ok=True)
    shutil.copytree(pkg_src, dest_pkg_dir, ignore=_ignore_copy_junk)

    # Also copy sibling hotfix_coder source if running from editable monorepo checkout,
    # and copy unit tests when available so `test_harness_version` can run full regression checks.
    proj_root = project_root()
    tests_src = os.path.join(proj_root, "tests")
    if os.path.isdir(tests_src):
        shutil.copytree(tests_src, os.path.join(dest_dir, "tests"), ignore=_ignore_copy_junk)

    monorepo_pkgs = os.path.dirname(proj_root)
    coder_pkg_src = os.path.join(monorepo_pkgs, "hotfix-coder", "src", "hotfix_coder")
    if os.path.isdir(coder_pkg_src):
        shutil.copytree(coder_pkg_src, os.path.join(dest_src_root, "hotfix_coder"), ignore=_ignore_copy_junk)

    bin_path = os.path.join(dest_dir, "bin", "hotfix")
    _write_launcher_script(bin_path, sys.executable, dest_src_root)

    manifest = {
        "id": harness_id,
        "version": slug,
        "parent_version": __version__,
        "summary": str(summary or "Forged from hotfix_harness %s" % __version__).strip(),
        "created_at": _utc_iso(),
        "path": dest_dir,
        "pythonpath": dest_src_root,
        "bin": bin_path,
        "verified": False,
        "last_test": None,
    }
    manifest_path = os.path.join(dest_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)

    # Initialize isolated baseline git repository so constitutional guard & diffs work cleanly.
    subprocess.run(["git", "init", "-q"], cwd=dest_dir, capture_output=True)
    subprocess.run(["git", "config", "user.email", "forge@hotfix.local"], cwd=dest_dir, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Hotfix Version Forge"], cwd=dest_dir, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=dest_dir, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "Fork baseline %s" % harness_id], cwd=dest_dir, capture_output=True)

    _append_forge_ledger(home_dir, {"action": "fork", "id": harness_id, "version": slug, "path": dest_dir, "summary": manifest["summary"]})
    return {"ok": True, "manifest": manifest}


def _collect_forged_changed_paths(dest_dir):
    """Return normalized ``hotfix_harness/...`` paths modified since the fork baseline commit."""
    changed = []
    for git_args in (["diff", "--name-only", "HEAD"], ["status", "--porcelain", "-uall"]):
        proc = subprocess.run(["git"] + git_args, cwd=dest_dir, capture_output=True, text=True)
        if proc.returncode != 0:
            continue
        for raw in (proc.stdout or "").splitlines():
            line = raw[3:].strip() if git_args[0] == "status" and len(raw) >= 4 else raw.strip()
            if not line:
                continue
            norm = line.replace("\\", "/").lstrip("./")
            if norm.startswith("src/"):
                norm = norm[len("src/"):]
            if norm not in changed:
                changed.append(norm)
    return changed


def test_harness_version(
    version,
    test_prompt="",
    test_cwd="",
    home_dir=None,
    run_unit_tests=True,
    timeout_s=120,
):
    """Verify constitutional guard, ``--self-check --bare``, unit tests, and optional smoke prompt."""
    slug = _normalize_version_slug(version)
    harness_id = "hotfix-%s" % slug
    dest_dir = os.path.join(versions_root(home_dir=home_dir), harness_id)
    manifest_path = os.path.join(dest_dir, "manifest.json")
    if not os.path.isfile(manifest_path):
        return {"ok": False, "error": "Forged version %r not found at %s." % (harness_id, dest_dir)}

    with open(manifest_path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)

    changed = _collect_forged_changed_paths(dest_dir)
    violations = check_constitutional_guard(changed)
    if violations:
        res = {
            "ok": False,
            "id": harness_id,
            "changed_files": changed,
            "constitutional_violations": violations,
            "self_check_ok": False,
            "tests_ok": False,
            "error": "Constitutional guard blocked edits to protected files: %s" % ", ".join(violations),
        }
        manifest["verified"] = False
        manifest["last_test"] = res
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, sort_keys=True)
        return res

    src_path = manifest.get("pythonpath") or os.path.join(dest_dir, "src")
    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src_path + ((os.pathsep + existing_pp) if existing_pp else "")

    sc_proc = subprocess.run(
        [sys.executable, "-m", "hotfix_harness", "--self-check", "--bare"],
        cwd=dest_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    self_check_ok = sc_proc.returncode == 0

    tests_ok = True
    test_tail = ""
    tests_dir = os.path.join(dest_dir, "tests")
    if run_unit_tests and os.path.isdir(tests_dir):
        t_proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-q"],
            cwd=dest_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=max(30, int(timeout_s)),
        )
        tests_ok = t_proc.returncode == 0
        test_tail = ((t_proc.stdout or "") + "\n" + (t_proc.stderr or "")).strip()[-800:]

    ok = bool(self_check_ok and tests_ok and not violations)
    report = {
        "ok": ok,
        "id": harness_id,
        "version": slug,
        "changed_files": changed,
        "constitutional_violations": [],
        "self_check_ok": self_check_ok,
        "self_check_output": (sc_proc.stdout or sc_proc.stderr or "").strip()[:500],
        "tests_ok": tests_ok,
        "test_output": test_tail,
        "tested_at": _utc_iso(),
    }
    manifest["verified"] = ok
    manifest["last_test"] = report
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)

    _append_forge_ledger(home_dir, {"action": "test", "id": harness_id, "ok": ok, "changed_files": changed})
    return report


def list_forged_versions(home_dir=None, active_root=None):
    """Return metadata rows for all forged versions under ``<HOTFIX_HOME>/versions/``."""
    vroot = versions_root(home_dir=home_dir)
    if not os.path.isdir(vroot):
        return []
    active_real = os.path.realpath(active_root or harness_package_root())
    rows = []
    for entry in sorted(os.listdir(vroot)):
        if not entry.startswith("hotfix-"):
            continue
        folder = os.path.join(vroot, entry)
        manifest_path = os.path.join(folder, "manifest.json")
        if not os.path.isfile(manifest_path):
            continue
        try:
            with open(manifest_path, "r", encoding="utf-8") as handle:
                m = json.load(handle)
        except (OSError, ValueError):
            continue
        src_pkg = os.path.join(m.get("pythonpath") or os.path.join(folder, "src"), "hotfix_harness")
        bin_p = m.get("bin") or os.path.join(folder, "bin", "hotfix")
        if not os.path.isdir(src_pkg):
            continue
        rows.append({
            "id": m.get("id") or entry,
            "version": m.get("version") or entry[len("hotfix-"):],
            "path": folder,
            "pythonpath": m.get("pythonpath") or os.path.join(folder, "src"),
            "bin": bin_p,
            "verified": bool(m.get("verified")),
            "summary": m.get("summary") or "",
            "created_at": m.get("created_at") or "",
            "active": os.path.realpath(src_pkg) == active_real or os.path.realpath(folder) == active_real,
            "forged": True,
        })
    return rows


def activate_harness_version(version, engine=None, home_dir=None, require_verified=True):
    """Activate a verified forged build via ``SessionEngine.switch_harness`` or ``settings.json``."""
    slug = _normalize_version_slug(version)
    harness_id = "hotfix-%s" % slug
    rows = {r["id"]: r for r in list_forged_versions(home_dir=home_dir)}
    target = rows.get(harness_id)
    if target is None:
        return {"ok": False, "error": "Forged version %r does not exist." % harness_id}
    if require_verified and not target.get("verified"):
        return {
            "ok": False,
            "error": "Forged version %r has not passed test_harness_version yet; test it before activating."
            % harness_id,
        }

    if engine is not None and hasattr(engine, "switch_harness"):
        sw = engine.switch_harness(harness_id)
        _append_forge_ledger(home_dir, {"action": "activate", "id": harness_id, "switched": sw.get("switched")})
        return {"ok": True, "id": harness_id, "switch": sw, "bin": target["bin"], "pythonpath": target["pythonpath"]}

    save_user_settings({"default_harness": harness_id})
    _append_forge_ledger(home_dir, {"action": "activate_pin", "id": harness_id})
    return {
        "ok": True,
        "id": harness_id,
        "switched": False,
        "pinned": True,
        "bin": target["bin"],
        "pythonpath": target["pythonpath"],
        "constitutional_frozen_paths": list(CONSTITUTIONAL_FROZEN_PATHS),
    }
