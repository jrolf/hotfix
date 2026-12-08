"""Isolated scratch worktree arena: copy, diff, adopt, discard."""

import os
import re
import shutil
import subprocess
import time

from hotfix_harness.config import hotfix_home

from hotfix_studio import vault_bridge
from hotfix_studio.workspace_fs import IGNORE_DIRS, safe_path


MAX_SCRATCH_BYTES = 300 * 1024 * 1024
MAX_SCRATCH_FILES = 60000


def scratch_root():
    path = os.path.join(hotfix_home(), "studio", "scratch")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _run_git(cwd, args, timeout=15):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    try:
        done = subprocess.run(
            ["git", "-C", cwd] + args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        return done.returncode, done.stdout, done.stderr
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, "", str(error)


def create_scratch_arena_run(source, label, slot_id=""):
    """Copy source into a fresh scratch folder with a baseline git commit."""
    source_real = os.path.realpath(os.path.expanduser(source))
    if not os.path.isdir(source_real):
        raise ValueError("Source is not a directory: %s" % source)
    total_bytes = 0
    total_files = 0
    for folder, dirs, files in os.walk(source_real):
        dirs[:] = [name for name in dirs if name not in IGNORE_DIRS]
        for name in files:
            total_files += 1
            try:
                total_bytes += os.path.getsize(os.path.join(folder, name))
            except OSError:
                pass
        if total_bytes > MAX_SCRATCH_BYTES or total_files > MAX_SCRATCH_FILES:
            raise ValueError("Project is too large to copy for an isolated arena run.")
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(label or "arena"))[:40] or "arena"
    dest = os.path.join(scratch_root(), "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), slug))
    shutil.copytree(
        source_real,
        dest,
        ignore=shutil.ignore_patterns(*sorted(IGNORE_DIRS)),
    )
    _run_git(dest, ["init", "-q"])
    _run_git(dest, ["add", "-A"])
    _run_git(dest, ["commit", "-q", "--allow-empty", "-m", "baseline"])
    _, sha, _ = _run_git(dest, ["rev-parse", "HEAD"])
    record = {
        "slot_id": str(slot_id or slug),
        "path": dest,
        "base": sha.strip(),
        "origin": source_real,
        "label": label,
        "created_at": time.time(),
    }
    runs = vault_bridge.load_arena_runs()
    runs = [r for r in runs if r.get("slot_id") != record["slot_id"]]
    runs.append(record)
    vault_bridge.save_arena_runs(runs)
    return record


def find_arena_run(slot_id):
    for record in vault_bridge.load_arena_runs():
        if record.get("slot_id") == slot_id:
            return record
    return None


def diff_scratch_vs_origin(scratch):
    """Return unified diff of scratch copy vs its baseline commit."""
    path = scratch["path"]
    _run_git(path, ["add", "-A"])
    _, patch, _ = _run_git(path, ["diff", "--cached", scratch["base"]], timeout=60)
    return {"diff": patch, "path": path}


def scratch_patch(scratch):
    _run_git(scratch["path"], ["add", "-A"])
    _, patch, _ = _run_git(scratch["path"], ["diff", "--cached", "--binary", scratch["base"]], timeout=60)
    return patch


def adopt_scratch_changes(slot_id):
    scratch = find_arena_run(slot_id)
    if not scratch:
        raise ValueError("Unknown arena slot: %s" % slot_id)
    patch = scratch_patch(scratch)
    if not patch.strip():
        return {"applied": False, "error": "The isolated copy has no changes."}
    code, prefix, _ = _run_git(scratch["origin"], ["rev-parse", "--show-prefix"])
    prefix = prefix.strip() if code == 0 else ""
    prefix_args = ["--directory=" + prefix] if prefix else []
    for extra in (["--check"], []):
        done = subprocess.run(
            ["git", "-C", scratch["origin"], "apply"] + prefix_args + extra + ["-"],
            input=patch,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if done.returncode != 0:
            return {"applied": False, "error": done.stderr.strip() or "git apply failed."}
    return {"applied": True, "error": ""}


def discard_scratch_copy(slot_id):
    scratch = find_arena_run(slot_id)
    if not scratch:
        raise ValueError("Unknown arena slot: %s" % slot_id)
    real = safe_path(scratch["path"], [scratch_root()])
    if real == os.path.realpath(scratch_root()):
        raise PermissionError("Refusing to delete the scratch root.")
    shutil.rmtree(real, ignore_errors=True)
    runs = [r for r in vault_bridge.load_arena_runs() if r.get("slot_id") != slot_id]
    vault_bridge.save_arena_runs(runs)
    return {"ok": True, "slot_id": slot_id}