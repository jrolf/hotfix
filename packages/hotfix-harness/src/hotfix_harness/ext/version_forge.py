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
  4. ``forge_generation(generation_id, ref, ...)`` builds a whole harness generation (for
     example ``hfx-v7b`` from a git ref) into ``hotfix-<gen>``: harness,
     coder, studio, and tests all from that one commit, refused unless the tree declares the
     same ``HARNESS_ID``. Generations live side by side this way instead of as edits to the
     shared built-in harness.

Which generation runs at launch, the pin, and release bundles live in
``hotfix_harness.generations``; this module only builds, tests, and lists folders.
"""

import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

from hotfix_harness import __version__
from hotfix_harness.config import hotfix_home, project_root
from hotfix_harness.ext.evolution import CONSTITUTIONAL_FROZEN_PATHS, check_constitutional_guard
from hotfix_harness.tools.common import coder_package_root, harness_package_root, studio_package_root

_VERSION_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,48}$")
_HASHABLE_EXTS = (".py", ".md", ".json")


def compute_source_tree_hash(pkg_root=None):
    """Compute a deterministic SHA-256 digest across ``hotfix_harness`` source and prompt assets.

    Walks ``pkg_root`` (defaults to ``harness_package_root()``) in sorted relative path
    order over ``.py``, ``.md``, and ``.json`` files, hashing both relative path and
    normalized file bytes so any source, prompt, or model-catalog edit alters the digest.
    """
    root = os.path.abspath(pkg_root or harness_package_root())
    if not os.path.isdir(root):
        return ""
    hasher = hashlib.sha256()
    rel_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in ("__pycache__", ".git", ".hotfix", ".tfc", ".venv", "venv", "build", "dist", ".pytest_cache")
            and not d.endswith(".egg-info")
        )
        for fname in sorted(filenames):
            if not fname.endswith(_HASHABLE_EXTS):
                continue
            full = os.path.join(dirpath, fname)
            rel = os.path.relpath(full, root).replace("\\", "/")
            rel_files.append((rel, full))
    rel_files.sort(key=lambda item: item[0])
    for rel, full in rel_files:
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        try:
            with open(full, "rb") as handle:
                hasher.update(handle.read())
        except OSError:
            continue
        hasher.update(b"\x00")
    return hasher.hexdigest()


def forged_manifest_for(pkg_root=None):
    """Return the forge ``manifest.json`` of the build that owns ``pkg_root``, or ``None``.

    A forged build lays out as ``<build>/src/hotfix_harness`` beside
    ``<build>/manifest.json``, so a package root two levels under a manifest
    whose id starts with ``hotfix-`` is a forged build. Anything else (an
    editable checkout, a site-packages install) returns ``None``.

    This is the one answer to "am I running from a side-by-side folder?":
    ``inspect_build_identity`` reports it, and ``resolve_launch_build`` uses it
    so a forged build never re-execs into another one.
    """
    root = os.path.abspath(pkg_root or harness_package_root())
    parent_src = os.path.dirname(root)
    if os.path.basename(parent_src) != "src":
        return None
    manifest_path = os.path.join(os.path.dirname(parent_src), "manifest.json")
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or not str(doc.get("id") or "").startswith("hotfix-"):
        return None
    return doc


def read_tree_identity(pkg_dir):
    """Return the identity a ``hotfix_harness`` source tree declares about itself.

    Reads ``__version__``, ``HARNESS_GENERATION``, and ``HARNESS_ID`` from the
    tree's ``__init__.py`` as text, without importing it: the tree may be a
    different generation than the running process, and importing a second
    ``hotfix_harness`` into this interpreter would shadow the live one.

    Example::

        >>> read_tree_identity("/tmp/x/src/hotfix_harness")
        {'version': '0.14.6', 'generation': 'HFX-V7B', 'harness_id': 'hfx-v7b'}

    Missing names come back as empty strings.
    """
    identity = {"version": "", "generation": "", "harness_id": ""}
    try:
        with open(os.path.join(pkg_dir, "__init__.py"), "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return identity
    names = (
        ("version", "__version__"),
        ("generation", "HARNESS_GENERATION"),
        ("harness_id", "HARNESS_ID"),
    )
    for key, name in names:
        match = re.search(r'^%s\s*=\s*"([^"]*)"' % name, text, re.MULTILINE)
        if match:
            identity[key] = match.group(1)
    return identity


def inspect_build_identity(pkg_root=None):
    """Return version, deterministic ``source_hash``, git commit, dirty state, and forged flag.

    Used by ``hotfix-harness --mode json`` and ``--self-check`` so evaluation runners
    can record the exact build identity in ``run_manifest.json`` and refuse ``--resume``
    when the source tree changed mid-run.
    """
    root = os.path.abspath(pkg_root or harness_package_root())
    src_hash = compute_source_tree_hash(root)
    forge_manifest = forged_manifest_for(root)
    forged = forge_manifest is not None
    forged_id = str(forge_manifest.get("id") or "") if forged else ""

    git_commit = ""
    dirty = False
    try:
        top_proc = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if top_proc.returncode == 0:
            git_top = (top_proc.stdout or "").strip()
            rev_proc = subprocess.run(
                ["git", "rev-parse", "--short=12", "HEAD"],
                cwd=git_top,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if rev_proc.returncode == 0:
                git_commit = (rev_proc.stdout or "").strip()
            st_proc = subprocess.run(
                ["git", "status", "--porcelain", "--", root],
                cwd=git_top,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if st_proc.returncode == 0:
                dirty = bool((st_proc.stdout or "").strip())
    except Exception:
        pass

    return {
        "version": __version__,
        "source_hash": src_hash,
        "git_commit": git_commit,
        "dirty": bool(dirty),
        "forged": bool(forged),
        "forged_id": forged_id,
        "package_root": root,
    }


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
    """Write the ``bin/hotfix``, ``bin/hotfix-harness``, and ``bin/hotfix-home`` launchers of one build folder."""
    bin_dir = os.path.dirname(bin_path)
    os.makedirs(bin_dir, exist_ok=True)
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

    harness_bin_path = os.path.join(bin_dir, "hotfix-harness")
    harness_script = (
        "#!/bin/sh\n"
        "export PYTHONPATH=\"%s${PYTHONPATH:+:$PYTHONPATH}\"\n"
        "exec \"%s\" -m hotfix_harness \"$@\"\n"
        % (pythonpath_dir, python_exe)
    )
    with open(harness_bin_path, "w", encoding="utf-8") as handle:
        handle.write(harness_script)
    os.chmod(
        harness_bin_path,
        os.stat(harness_bin_path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH,
    )

    # ``hotfix-home`` is the way back out: it removes this folder from PYTHONPATH
    # and runs the installed Hotfix on the same Python, which then launches
    # whatever the pin names. A switch from inside a folder execs this, so the
    # installed release (never another folder's code) decides what runs next.
    home_bin_path = os.path.join(bin_dir, "hotfix-home")
    home_script = (
        "#!/bin/sh\n"
        "PYTHONPATH=\"${PYTHONPATH#%s}\"\n"
        "PYTHONPATH=\"${PYTHONPATH#:}\"\n"
        "if [ -n \"$PYTHONPATH\" ]; then export PYTHONPATH; else unset PYTHONPATH; fi\n"
        "exec \"%s\" -m hotfix_coder \"$@\"\n"
        % (pythonpath_dir, python_exe)
    )
    with open(home_bin_path, "w", encoding="utf-8") as handle:
        handle.write(home_script)
    os.chmod(
        home_bin_path,
        os.stat(home_bin_path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH,
    )


def _ignore_copy_junk(_dir, names):
    """Ignore transient caches, virtualenvs, and runtime artifacts when cloning source."""
    ignored = []
    for n in names:
        if n in ("__pycache__", ".git", ".hotfix", ".tfc", ".venv", "venv", "build", "dist", ".pytest_cache"):
            ignored.append(n)
        elif n.endswith((".pyc", ".pyo", ".egg-info")):
            ignored.append(n)
        elif n.endswith(".tar.gz") and os.path.basename(_dir) == "generations":
            # Release bundles of other generations ride in the installed coder;
            # a folder never launches another generation, so it never needs them.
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
    checkout_root=None,
    manifest_extra=None,
):
    """Clone a ``hotfix_harness`` source into ``<HOTFIX_HOME>/versions/hotfix-<version>``.

    By default the clone is the running harness plus the coder and studio this
    process imports. ``checkout_root`` instead names a monorepo tree (the
    ``packages/hotfix-*`` layout) and takes all three packages and the harness
    tests from that one tree, so the build is internally consistent: this is
    how ``forge_generation`` builds a parked generation whose coder differs from
    the installed one. ``manifest_extra`` is merged into the manifest last.

    Every manifest records the ``generation`` the cloned tree declares in its
    own ``__init__.py``, so listings show what a folder
    really contains rather than the identity of the process that forged it.
    """
    chosen_version = new_version if new_version is not None else version
    slug = _normalize_version_slug(chosen_version)
    harness_id = "hotfix-%s" % slug
    roots = versions_root(home_dir=home_dir)
    dest_dir = os.path.join(roots, harness_id)

    if os.path.exists(dest_dir) and not overwrite:
        return {
            "ok": False,
            "error": "Forged version %r already exists at %s." % (harness_id, dest_dir),
            "id": harness_id,
            "path": dest_dir,
        }

    checkout = None
    if checkout_root:
        checkout = os.path.abspath(checkout_root)
        source_root = os.path.join(checkout, "packages", "hotfix-harness", "src", "hotfix_harness")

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

    os.makedirs(roots, exist_ok=True)
    stage_dir = tempfile.mkdtemp(prefix=".forge_%s_" % harness_id, dir=roots)
    try:
        stage_src_root = os.path.join(stage_dir, "src")
        stage_pkg_dir = os.path.join(stage_src_root, "hotfix_harness")
        os.makedirs(stage_src_root, exist_ok=True)
        shutil.copytree(pkg_src, stage_pkg_dir, ignore=_ignore_copy_junk)

        if checkout is not None:
            # A checkout build takes everything from the one tree. A package the
            # tree does not have (an old ref without studio) is simply absent,
            # never borrowed from the running install.
            checkout_pkgs = os.path.join(checkout, "packages")
            tests_src = os.path.join(checkout_pkgs, "hotfix-harness", "tests")
            coder_pkg_src = os.path.join(checkout_pkgs, "hotfix-coder", "src", "hotfix_coder")
            studio_pkg_src = os.path.join(checkout_pkgs, "hotfix-studio", "src", "hotfix_studio")
            if not os.path.isdir(coder_pkg_src):
                coder_pkg_src = ""
            if not os.path.isdir(studio_pkg_src):
                studio_pkg_src = ""
        else:
            # Copy unit tests when available so `test_harness_version` can run full regression checks.
            proj_root = project_root()
            tests_src = os.path.join(proj_root, "tests")

            # Prefer the package this process would import. A sibling lookup only
            # works in a monorepo checkout. The playtest container mounts the
            # coder tree on PYTHONPATH, not next to the v5c harness export.
            monorepo_pkgs = os.path.dirname(proj_root)
            sibling_coder = os.path.join(monorepo_pkgs, "hotfix-coder", "src", "hotfix_coder")
            live_coder = coder_package_root()
            coder_pkg_src = live_coder if live_coder and os.path.isdir(live_coder) else ""
            if not coder_pkg_src and os.path.isdir(sibling_coder):
                coder_pkg_src = sibling_coder

            # Studio is optional the same way the terminal interface is. A harness-only
            # process has nothing to copy, and a Studio session forges the browser IDE
            # beside the engine so test/activate can import both trees.
            sibling_studio = os.path.join(monorepo_pkgs, "hotfix-studio", "src", "hotfix_studio")
            live_studio = studio_package_root()
            studio_pkg_src = live_studio if live_studio and os.path.isdir(live_studio) else ""
            if not studio_pkg_src and os.path.isdir(sibling_studio):
                studio_pkg_src = sibling_studio

        if os.path.isdir(tests_src):
            shutil.copytree(tests_src, os.path.join(stage_dir, "tests"), ignore=_ignore_copy_junk)
        if coder_pkg_src:
            shutil.copytree(coder_pkg_src, os.path.join(stage_src_root, "hotfix_coder"), ignore=_ignore_copy_junk)
        if studio_pkg_src:
            shutil.copytree(studio_pkg_src, os.path.join(stage_src_root, "hotfix_studio"), ignore=_ignore_copy_junk)

        dest_src_root = os.path.join(dest_dir, "src")
        bin_path = os.path.join(dest_dir, "bin", "hotfix")
        harness_bin_path = os.path.join(dest_dir, "bin", "hotfix-harness")
        stage_bin_path = os.path.join(stage_dir, "bin", "hotfix")
        _write_launcher_script(stage_bin_path, sys.executable, dest_src_root)

        src_identity = inspect_build_identity(pkg_src)
        forged_hash = compute_source_tree_hash(stage_pkg_dir)
        tree_identity = read_tree_identity(stage_pkg_dir)
        manifest = {
            "id": harness_id,
            "version": slug,
            "generation": tree_identity["generation"],
            "parent_version": __version__,
            "source_hash": forged_hash,
            "parent_git_commit": src_identity.get("git_commit") or "",
            "parent_dirty": bool(src_identity.get("dirty")),
            "summary": str(summary or "Forged from hotfix_harness %s" % __version__).strip(),
            "created_at": _utc_iso(),
            "path": dest_dir,
            "pythonpath": dest_src_root,
            "bin": bin_path,
            "harness_bin": harness_bin_path,
            "verified": False,
            "last_test": None,
            "coder_source_root": coder_pkg_src,
            "studio_source_root": studio_pkg_src,
        }
        manifest.update(manifest_extra or {})
        stage_manifest_path = os.path.join(stage_dir, "manifest.json")
        with open(stage_manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, sort_keys=True)

        # Initialize isolated baseline git repository so constitutional guard & diffs work cleanly.
        subprocess.run(["git", "init", "-q"], cwd=stage_dir, capture_output=True)
        subprocess.run(["git", "config", "user.email", "forge@hotfix.local"], cwd=stage_dir, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Hotfix Version Forge"], cwd=stage_dir, capture_output=True)
        # A forged baseline is a short-lived local repo. Background gc or maintenance
        # can rewrite `.git` after `git status` returns, which races a later delete.
        subprocess.run(["git", "config", "gc.auto", "0"], cwd=stage_dir, capture_output=True)
        subprocess.run(["git", "config", "maintenance.auto", "false"], cwd=stage_dir, capture_output=True)
        subprocess.run(["git", "add", "-A"], cwd=stage_dir, capture_output=True)
        subprocess.run(["git", "commit", "-qm", "Fork baseline %s" % harness_id], cwd=stage_dir, capture_output=True)

        if os.path.exists(dest_dir):
            trash_dir = tempfile.mkdtemp(prefix=".old_%s_" % harness_id, dir=roots)
            shutil.rmtree(trash_dir, ignore_errors=True)
            try:
                os.replace(dest_dir, trash_dir)
            except OSError:
                shutil.rmtree(dest_dir, ignore_errors=True)
            shutil.rmtree(trash_dir, ignore_errors=True)
        os.replace(stage_dir, dest_dir)
        stage_dir = None
    finally:
        if stage_dir and os.path.exists(stage_dir):
            shutil.rmtree(stage_dir, ignore_errors=True)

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
    """Verify constitutional guard, ``--self-check --bare``, unit tests, and optional smoke prompt.

    ``timeout_s`` is the hang ceiling for the forged folder's unit battery.
    ``hotfix generation test`` passes 720 seconds. The report records
    ``elapsed_s`` so a long self-check is visible.
    """
    slug = _normalize_version_slug(version)
    harness_id = "hotfix-%s" % slug
    dest_dir = os.path.join(versions_root(home_dir=home_dir), harness_id)
    manifest_path = os.path.join(dest_dir, "manifest.json")
    if not os.path.isfile(manifest_path):
        return {"ok": False, "error": "Forged version %r not found at %s." % (harness_id, dest_dir)}

    with open(manifest_path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)

    started = time.monotonic()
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

    # A forged tree that includes the interface must import it. A harness-only
    # fork has no hotfix_coder directory and skips this check.
    coder_ok = True
    coder_dir = os.path.join(src_path, "hotfix_coder")
    if os.path.isdir(coder_dir):
        coder_proc = subprocess.run(
            [sys.executable, "-c", "import hotfix_coder.interface"],
            cwd=dest_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        coder_ok = coder_proc.returncode == 0
        sc_proc_note = ""
        if not coder_ok:
            sc_proc_note = (coder_proc.stderr or coder_proc.stdout or "").strip()[:500]
    else:
        sc_proc_note = ""

    # Studio is imported only when the forge copied it. A harness-only fork
    # has no hotfix_studio directory and skips this check.
    studio_ok = True
    studio_dir = os.path.join(src_path, "hotfix_studio")
    if os.path.isdir(studio_dir):
        studio_proc = subprocess.run(
            [sys.executable, "-c", "import hotfix_studio"],
            cwd=dest_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        studio_ok = studio_proc.returncode == 0
        if not studio_ok:
            coder_ok = False
            note = (studio_proc.stderr or studio_proc.stdout or "").strip()[:500]
            sc_proc_note = (sc_proc_note + " " + note).strip()

    tests_ok = True
    test_tail = ""
    tests_dir = os.path.join(dest_dir, "tests")
    if run_unit_tests and os.path.isdir(tests_dir):
        # The suite builds throwaway homes of its own. A Hotfix home override
        # inherited from this process would win over them and fail tests that
        # pass everywhere else, so the unit tests never see it.
        test_env = dict(env)
        test_env.pop("HOTFIX_HOME", None)
        test_env.pop("TFC_HOME", None)
        t_proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-q"],
            cwd=dest_dir,
            env=test_env,
            capture_output=True,
            text=True,
            timeout=max(30, int(timeout_s)),
        )
        tests_ok = t_proc.returncode == 0
        test_tail = ((t_proc.stdout or "") + "\n" + (t_proc.stderr or "")).strip()[-800:]

    ok = bool(self_check_ok and tests_ok and coder_ok and not violations)
    report = {
        "ok": ok,
        "id": harness_id,
        "version": slug,
        "changed_files": changed,
        "constitutional_violations": [],
        "self_check_ok": self_check_ok,
        "coder_import_ok": coder_ok,
        "studio_import_ok": studio_ok,
        "self_check_output": sc_proc_note or (sc_proc.stdout or sc_proc.stderr or "").strip()[:500],
        "tests_ok": tests_ok,
        "test_output": test_tail,
        "tested_at": _utc_iso(),
        "elapsed_s": round(time.monotonic() - started, 3),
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
        h_bin_p = m.get("harness_bin") or os.path.join(folder, "bin", "hotfix-harness")
        if not os.path.isdir(src_pkg):
            continue
        changed = _collect_forged_changed_paths(folder)
        last_test = m.get("last_test") if isinstance(m.get("last_test"), dict) else None
        rows.append({
            "id": m.get("id") or entry,
            "version": m.get("version") or entry[len("hotfix-"):],
            # Older manifests predate the field; the folder's own source is the fallback.
            "generation": m.get("generation") or read_tree_identity(src_pkg)["generation"],
            "git_commit": m.get("git_commit") or "",
            # The package version inside the folder (``0.15.0``), distinct from
            # ``version``, which is the folder slug (``v7b``).
            "parent_version": m.get("parent_version") or "",
            "release": m.get("release") or "",
            "label": m.get("summary") or (m.get("id") or entry),
            "source_hash": m.get("source_hash") or compute_source_tree_hash(src_pkg),
            "path": folder,
            "pythonpath": m.get("pythonpath") or os.path.join(folder, "src"),
            "bin": bin_p,
            "harness_bin": h_bin_p,
            "verified": bool(m.get("verified")),
            "summary": m.get("summary") or "",
            "created_at": m.get("created_at") or "",
            # A fork with zero changed files is a copy of its baseline, not a fix. The count
            # is reported here so the picker, the identity block, and the activation guard
            # all read the same number instead of re-deriving the diff. The recorded test
            # result is summarized to its verdict and change count so a listing stays small.
            "changed_files_count": len(changed),
            "last_test_ok": bool(last_test.get("ok")) if last_test else False,
            "last_test_changed_files_count": len(last_test.get("changed_files") or []) if last_test else None,
            "active": os.path.realpath(src_pkg) == active_real or os.path.realpath(folder) == active_real,
            "forged": True,
        })
    return rows


def delete_forged_version(version, home_dir=None, active_root=None):
    """Remove one forged build directory and record the removal in the forge ledger.

    Only an unverified build may be deleted. A verified build is the evidence behind an
    activation request, and the active build is the tree a person may be running, so both
    are refused with a reason rather than removed. Anything that does not resolve to a
    ``hotfix-<slug>`` directory directly under ``<HOTFIX_HOME>/versions/`` is refused too,
    which keeps a mistyped label from reaching any other part of the filesystem.
    """
    slug = _normalize_version_slug(version)
    harness_id = "hotfix-%s" % slug
    vroot = os.path.realpath(versions_root(home_dir=home_dir))
    target = os.path.realpath(os.path.join(vroot, harness_id))
    parent = os.path.realpath(os.path.dirname(target))
    if parent != vroot or os.path.basename(target) != harness_id:
        return {
            "ok": False,
            "id": harness_id,
            "error": "Refusing to delete %s: it is not a build directory under %s." % (target, vroot),
        }
    if not os.path.isdir(target):
        return {"ok": False, "id": harness_id, "error": "Forged version %r does not exist." % harness_id}
    if not os.path.isfile(os.path.join(target, "manifest.json")):
        return {
            "ok": False,
            "id": harness_id,
            "error": "%s has no manifest.json; only forged builds are deleted here." % target,
        }

    active_real = os.path.realpath(active_root or harness_package_root())
    rows = {row["id"]: row for row in list_forged_versions(home_dir=home_dir, active_root=active_real)}
    row = rows.get(harness_id)
    if row is not None and (row.get("active") or os.path.realpath(row.get("pythonpath") or "") == active_real):
        return {
            "ok": False,
            "id": harness_id,
            "error": "Refusing to delete %r: it is the active build. Switch back to the built-in "
                     "harness first." % harness_id,
        }
    if row is not None and row.get("verified"):
        return {
            "ok": False,
            "id": harness_id,
            "error": "Refusing to delete %r: it passed verification and is the record behind an "
                     "activation. Fork a new version instead of deleting this one." % harness_id,
        }

    shutil.rmtree(target, ignore_errors=True)
    _append_forge_ledger(home_dir, {"action": "delete", "id": harness_id})
    return {"ok": True, "id": harness_id, "path": target}


def ensure_forged_harness(version, forge_home=None, source_root=None, refresh=False):
    """Ensure an immutable forged copy of ``hotfix-<version>`` exists and return its manifest.

    Used by evaluation runners so a scored cell always executes from a frozen forged build
    rather than an editable working tree. When ``refresh=False`` and a forged build already
    exists under ``forge_home``, returns the existing build without overwriting it.
    """
    slug = _normalize_version_slug(version)
    harness_id = "hotfix-%s" % slug
    dest_dir = os.path.join(versions_root(home_dir=forge_home), harness_id)
    manifest_path = os.path.join(dest_dir, "manifest.json")
    if os.path.isfile(manifest_path) and not refresh:
        try:
            with open(manifest_path, "r", encoding="utf-8") as handle:
                manifest = json.load(handle)
            src_pkg = os.path.join(manifest.get("pythonpath") or os.path.join(dest_dir, "src"), "hotfix_harness")
            if os.path.isdir(src_pkg):
                manifest["source_hash"] = compute_source_tree_hash(src_pkg)
                return {"ok": True, "manifest": manifest, "reused": True}
        except (OSError, ValueError):
            pass

    res = fork_harness_version(
        new_version=slug,
        summary="Frozen evaluation build %s" % harness_id,
        home_dir=forge_home,
        source_root=source_root,
        overwrite=True,
    )
    if not res.get("ok"):
        return res
    res["reused"] = False
    return res


def current_harness_pin(home_dir=None):
    """Return the canonical ``default_harness`` pin (``hfx-v7c`` when nothing is pinned).

    Read this before ``switch_harness`` or ``save_harness_pin`` overwrites it.
    That value is what a later revert returns to.
    """
    from hotfix_harness.generations import current_pin

    return current_pin(home_dir=home_dir)


def last_activation_previous(home_dir=None):
    """Return the version id recorded before the latest successful switch.

    The forge ledger stores ``previous_id`` on activate and on revert. The
    last such line is the version a revert should restore. An empty string
    means this home has never switched.
    """
    path = os.path.join(versions_root(home_dir=home_dir), "forge_ledger.jsonl")
    previous = ""
    if not os.path.isfile(path):
        return ""
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                row = json.loads(text)
            except ValueError:
                continue
            if row.get("action") in ("activate", "activate_pin", "revert") and row.get("previous_id"):
                previous = str(row["previous_id"])
    return previous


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

    previous = current_harness_pin(home_dir)
    if engine is not None and hasattr(engine, "switch_harness"):
        sw = engine.switch_harness(harness_id)
        _append_forge_ledger(home_dir, {
            "action": "activate",
            "id": harness_id,
            "previous_id": previous,
            "switched": sw.get("switched"),
        })
        return {"ok": True, "id": harness_id, "previous_id": previous, "switch": sw, "bin": target["bin"], "pythonpath": target["pythonpath"]}

    from hotfix_harness.generations import save_harness_pin

    harness_id = save_harness_pin(harness_id, home_dir=home_dir)
    _append_forge_ledger(home_dir, {"action": "activate_pin", "id": harness_id, "previous_id": previous})
    return {
        "ok": True,
        "id": harness_id,
        "switched": False,
        "pinned": True,
        "bin": target["bin"],
        "pythonpath": target["pythonpath"],
        "constitutional_frozen_paths": list(CONSTITUTIONAL_FROZEN_PATHS),
    }


def revert_to_previous(home_dir=None, engine=None):
    """Switch back to the version recorded before the latest activation.

    A forged id goes through ``activate_harness_version`` (it must still be
    verified). ``latest``, or any id that is not a forged ``hotfix-`` slug,
    calls ``switch_harness`` directly because the live tree has no forge
    manifest. Declining the question never calls this function.
    """
    previous = last_activation_previous(home_dir)
    if not previous:
        return {"ok": False, "error": "No previous version is recorded."}
    leaving = current_harness_pin(home_dir)
    from hotfix_harness.config import normalize_harness_id
    from hotfix_harness.generations import save_harness_pin

    # A generation (``hfx-v7b``, or an old ledger's ``hotfix-v7b``) and the
    # default go straight to ``switch_harness``; only a locally forged
    # experiment still has to prove it is verified.
    target = normalize_harness_id(previous)
    forged = target.startswith("hotfix-")
    if not forged:
        if engine is not None and hasattr(engine, "switch_harness"):
            sw = engine.switch_harness(target)
            _append_forge_ledger(home_dir, {
                "action": "revert",
                "id": target,
                "previous_id": leaving,
                "switched": sw.get("switched"),
            })
            return {"ok": True, "id": target, "previous_id": leaving, "switch": sw}
        target = save_harness_pin(target, home_dir=home_dir)
        _append_forge_ledger(home_dir, {"action": "revert", "id": target, "previous_id": leaving})
        return {"ok": True, "id": target, "previous_id": leaving, "pinned": True, "switched": False}
    slug = target[len("hotfix-"):]
    return activate_harness_version(slug, engine=engine, home_dir=home_dir, require_verified=True)


_GENERATION_ID_RE = re.compile(r"^(hfx|neo)-[a-z0-9][a-z0-9._-]{0,40}$")


def _git_output(args, cwd):
    """Run one git command in ``cwd`` and return stripped stdout, or ``""`` on any failure."""
    try:
        proc = subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip()


def forge_generation(generation_id, ref, repo_dir=None, home_dir=None, overwrite=False):
    """Build one harness generation from a git ref into its own side-by-side build folder.

    A generation (``hfx-v7b``, ``hfx-v7c``) is a complete harness tree that
    never lands on the shared built-in harness until it is certified. This
    gives it a runnable home anyway: the whole ``packages/`` tree at ``ref`` is
    extracted with ``git archive`` and forged into
    ``<HOTFIX_HOME>/versions/hotfix-<gen>`` (``hfx-v7b`` becomes
    ``hotfix-v7b``), harness, coder, studio, and tests all from that one commit.
    The built-in install is never touched. After a generation is frozen, evals
    and releases use ``forge_from_generation_folder`` on ``generations/<id>/``.

    The forge refuses a tree whose ``HARNESS_ID`` is not ``generation_id``. A
    folder named for V7B that reports itself as V7A would mislabel every
    banner, identity block, and eval record it produces, which is exactly the
    separation this folder exists to guarantee.

    Where ``repo_dir`` is a Hotfix git checkout (defaults to the checkout the
    running harness lives in), ``ref`` is any branch, tag, or commit in it, and
    ``overwrite`` replaces an existing folder of the same name.

    Returns the ``fork_harness_version`` result; its manifest adds
    ``git_ref`` and the resolved ``git_commit``. The build is unverified until
    ``test_harness_version`` passes, and only a verified build can be pinned
    or launched with ``--harness``.

    Example::

        >>> forge_generation("hfx-v7b", "develop")["manifest"]["id"]
        'hotfix-v7b'
    """
    gen = str(generation_id or "").strip().lower()
    if not _GENERATION_ID_RE.match(gen):
        return {"ok": False, "error": "Generation ids look like neo-03a; got %r." % generation_id}
    slug = gen[len("hfx-"):]

    repo = repo_dir or _git_output(["rev-parse", "--show-toplevel"], harness_package_root())
    if not repo or not os.path.isdir(repo):
        return {
            "ok": False,
            "error": "Forging a generation needs a Hotfix git checkout; pass repo_dir or run from one.",
        }
    commit = _git_output(["rev-parse", "--verify", "%s^{commit}" % ref], repo)
    if not commit:
        return {"ok": False, "error": "Git ref %r was not found in %s." % (ref, repo)}

    with tempfile.TemporaryDirectory(prefix="hotfix-generation-") as tmp:
        archive_path = os.path.join(tmp, "tree.tar")
        tree_root = os.path.join(tmp, "tree")
        archived = _git_output(["archive", "--format=tar", "-o", archive_path, commit, "packages"], repo)
        if not os.path.isfile(archive_path):
            return {"ok": False, "error": "git archive of %s produced nothing (%s)." % (commit[:12], archived)}
        with tarfile.open(archive_path) as tar:
            tar.extractall(tree_root, filter="data")

        tree_pkg = os.path.join(tree_root, "packages", "hotfix-harness", "src", "hotfix_harness")
        identity = read_tree_identity(tree_pkg)
        if identity["harness_id"].lower() != gen:
            return {
                "ok": False,
                "error": "Ref %r declares HARNESS_ID %r, not %r. Set the generation identity on that "
                         "branch before forging it." % (ref, identity["harness_id"] or "(none)", gen),
            }

        summary = "%s frozen from %s (%s)" % (identity["generation"], ref, commit[:12])
        return fork_harness_version(
            new_version=slug,
            summary=summary,
            home_dir=home_dir,
            overwrite=overwrite,
            checkout_root=tree_root,
            manifest_extra={
                "git_ref": str(ref),
                "git_commit": commit,
                "parent_version": identity["version"],
                "parent_git_commit": commit,
                "parent_dirty": False,
            },
        )



# The file every frozen folder under ``generations/`` carries beside ``packages/``.
GENERATION_FILE_NAME = "GENERATION.json"


def read_generation_folder(folder):
    """Read and check one frozen ``generations/<id>`` folder; return its ``GENERATION.json`` doc.

    A frozen folder is a full copy of one harness generation's ``packages/`` tree plus a
    ``GENERATION.json`` that says what the copy is: ``id``, ``label``, ``version``,
    ``harness_id`` (``""`` for a tree that predates the identity constant),
    ``source`` (where the bytes came from), ``source_hash`` (the digest
    ``compute_source_tree_hash`` gives the harness package), ``signature_events``
    (event-type prefixes that prove the generation's own mechanism ran), and
    ``eval_settings`` (settings an eval adapter layers on).

    Raises ``ValueError`` when the folder is missing, the document is malformed, the
    tree declares another identity or version than the document, or the bytes no
    longer hash to ``source_hash``. Callers never need to re-check any of those.

    Example::

        >>> read_generation_folder("generations/hfx-v7b")["source_hash"][:12]
        '6d651084d0fb'
    """
    folder = os.path.abspath(folder)
    doc_path = os.path.join(folder, GENERATION_FILE_NAME)
    try:
        with open(doc_path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError) as exc:
        raise ValueError("Unreadable %s in %s: %s" % (GENERATION_FILE_NAME, folder, exc))
    gen = str(doc.get("id") or "")
    if os.path.basename(folder) != gen:
        raise ValueError("Folder %s holds generation %r; the folder name must equal the id." % (folder, gen))

    pkg = os.path.join(folder, "packages", "hotfix-harness", "src", "hotfix_harness")
    identity = read_tree_identity(pkg)
    declared_id = str(doc.get("harness_id") or "")
    if identity["harness_id"].lower() != declared_id.lower():
        raise ValueError(
            "%s declares harness_id %r but its tree says %r." % (gen, declared_id, identity["harness_id"])
        )
    if identity["version"] != str(doc.get("version") or ""):
        raise ValueError("%s declares version %r but its tree says %r." % (gen, doc.get("version"), identity["version"]))
    actual_hash = compute_source_tree_hash(pkg)
    if actual_hash != str(doc.get("source_hash") or ""):
        raise ValueError(
            "%s source hash is %s but %s records %s. The frozen copy was edited."
            % (gen, actual_hash[:12], GENERATION_FILE_NAME, str(doc.get("source_hash") or "")[:12])
        )
    return doc


def _generation_roots(generations_dir=None):
    """Return candidate ``generations/`` directories, nearest first."""
    roots = []
    if generations_dir:
        roots.append(generations_dir)
    here = os.path.dirname(os.path.abspath(__file__))
    current = here
    for _ in range(8):
        roots.append(os.path.join(current, "generations"))
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    seen = []
    for root in roots:
        if root and root not in seen:
            seen.append(root)
    return seen


def _read_generation_doc_file(path):
    """Return a GENERATION.json dict, or ``{}`` when the file cannot be read."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return {}
    if isinstance(doc, dict):
        return doc
    return {}


def _variant_rows(doc):
    """Return ``(id, label)`` pairs from a generation document's ``variants`` list."""
    rows = []
    for row in doc.get("variants") or []:
        if isinstance(row, dict):
            vid = str(row.get("id") or "").strip().lower()
            label = str(row.get("label") or vid.upper())
        else:
            vid = str(row or "").strip().lower()
            label = vid.upper()
        if vid:
            rows.append((vid, label))
    return rows


def variant_parent_id(generation_id, generations_dir=None):
    """Return the parent folder id of a variant, or ``""`` when it is not a variant.

    The parent is whichever ``generations/<id>/GENERATION.json`` lists this id
    in ``variants``. A parent id itself is not a variant.
    """
    wanted = str(generation_id or "").strip().lower()
    if not wanted:
        return ""
    for root in _generation_roots(generations_dir):
        if not os.path.isdir(root):
            continue
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            doc_path = os.path.join(root, name, GENERATION_FILE_NAME)
            if not os.path.isfile(doc_path):
                continue
            doc = _read_generation_doc_file(doc_path)
            parent_id = str(doc.get("id") or name).strip().lower()
            if wanted == parent_id:
                return ""
            for vid, _label in _variant_rows(doc):
                if vid == wanted:
                    return parent_id
    return ""


def variant_label(generation_id, generations_dir=None):
    """Return the public label of a variant, or the id in uppercase."""
    wanted = str(generation_id or "").strip().lower()
    if not wanted:
        return ""
    for root in _generation_roots(generations_dir):
        if not os.path.isdir(root):
            continue
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            doc_path = os.path.join(root, name, GENERATION_FILE_NAME)
            if not os.path.isfile(doc_path):
                continue
            doc = _read_generation_doc_file(doc_path)
            for vid, label in _variant_rows(doc):
                if vid == wanted:
                    return label
    return wanted.upper()


def stamp_variant_build(build_folder, profile_id):
    """Stamp a forged or packages build as ``profile_id``. Same work as ``scripts/stamp_variant.py``."""
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))), "scripts", "stamp_variant.py")
    # A forged build has no scripts/ folder. Stamp in process so SAGE and Coder
    # can do it without the checkout.
    profile_id = str(profile_id or "").strip().lower()
    init_candidates = [
        os.path.join(build_folder, "src", "hotfix_harness", "__init__.py"),
        os.path.join(build_folder, "packages", "hotfix-harness", "src", "hotfix_harness", "__init__.py"),
        os.path.join(build_folder, "hotfix_harness", "__init__.py"),
    ]
    init_path = ""
    for path in init_candidates:
        if os.path.isfile(path):
            init_path = path
            break
    if not init_path:
        raise ValueError("No hotfix_harness/__init__.py in %s." % build_folder)
    if not variant_parent_id(profile_id):
        raise ValueError("Unknown variant %r." % profile_id)
    label = variant_label(profile_id)
    with open(init_path, "r", encoding="utf-8") as handle:
        text = handle.read()
    text = re.sub(r'(?m)^HARNESS_ID\s*=\s*"[^"]*"', 'HARNESS_ID = "%s"' % profile_id, text)
    text = re.sub(r'(?m)^HARNESS_GENERATION\s*=\s*"[^"]*"', 'HARNESS_GENERATION = "%s"' % label, text)
    with open(init_path, "w", encoding="utf-8") as handle:
        handle.write(text)
    stamp_path = os.path.join(os.path.dirname(init_path), "NEO_PROFILE.json")
    with open(stamp_path, "w", encoding="utf-8") as handle:
        json.dump({"profile": profile_id, "label": label}, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return {"profile": profile_id, "label": label, "stamp": stamp_path}


def forge_from_generation_folder(folder, home_dir=None, overwrite=False, version_slug=None):
    """Build a runnable side-by-side folder from a frozen ``generations/<id>`` folder.

    This is the checked-in counterpart of ``forge_generation``: the bytes come from the
    committed folder, never from a branch or the working tree, so the same ``source_hash``
    comes out on every machine and no old commit has to be checked out. The folder is
    verified first (see ``read_generation_folder``), then handed to
    ``fork_harness_version`` as a ``checkout_root``.

    ``version_slug`` names the build folder (``hotfix-<slug>``); it defaults to the id
    without its ``hfx-`` prefix, so ``hfx-v7b`` becomes ``hotfix-v7b``. Returns the
    ``fork_harness_version`` result, whose manifest adds ``generation_folder`` and
    ``generation_source``. The build is unverified until ``test_harness_version`` passes.
    """
    doc = read_generation_folder(folder)
    gen = str(doc["id"])
    slug = version_slug or (gen[len("hfx-"):] if gen.startswith("hfx-") else gen)
    source = doc.get("source") or {}
    result = fork_harness_version(
        new_version=slug,
        summary="%s frozen from %s" % (doc.get("label") or gen, os.path.join("generations", gen)),
        home_dir=home_dir,
        overwrite=overwrite,
        checkout_root=os.path.abspath(folder),
        manifest_extra={
            "generation_folder": os.path.abspath(folder),
            "generation_source": source,
            "git_commit": str(source.get("commit") or ""),
            "parent_version": str(doc.get("version") or ""),
            "parent_git_commit": str(source.get("commit") or ""),
            "parent_dirty": bool(source.get("dirty")),
        },
    )
    # A variant is forged from its parent folder, then stamped so the build
    # reports its own id. The parent hash stays on the folder; the stamp is
    # the identity the person and the eval see.
    if result.get("ok") and slug != gen and variant_parent_id(slug):
        build_root = (result.get("manifest") or {}).get("path") or ""
        if build_root:
            stamp_variant_build(build_root, slug)
            result["manifest"]["generation"] = variant_label(slug)
            result["manifest"]["harness_id"] = slug
            result["manifest"]["profile"] = slug
    return result
