"""Ring 2 Core Engine Self-Evolution via isolated shadow git worktrees and constitutional guards.

All Ring 2 core engine changes execute inside a temporary shadow git worktree created from
the engine repository's ``HEAD``:

  1. ``create_shadow_worktree(engine_root)`` creates an isolated branch + worktree.
  2. ``verify_shadow_worktree(worktree_dir, engine_root)`` enforces the immutable
     constitutional blocklist (never allowing self-edits to policy guards, approval gates,
     sovereignty modules, or this evolution gate itself), runs the full ``unittest`` suite,
     and runs ``python -m hotfix_harness --self-check --bare``.
  3. ``promote_shadow_worktree(worktree_dir, engine_root)`` tags ``HEAD`` with
     ``tfc-pre-evolve-<ts>``, promotes the verified commit atomically, removes the shadow
     worktree, and records an entry in ``.tfc/evolution_ledger.jsonl``.
  4. ``rollback_last_evolution(engine_root)`` restores the latest ``tfc-pre-evolve-*`` tag.
"""

import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
from hotfix_harness.relpath import normalize_rel_path


CONSTITUTIONAL_FROZEN_PATHS = (
    "hotfix_harness/ext/evolution.py",
    "hotfix_harness/ext/version_forge.py",
    "hotfix_harness/ext/capabilities.py",
    "hotfix_harness/ext/policy.py",
    "hotfix_harness/ext/hooks.py",
    "hotfix_harness/ext/importer.py",
    "hotfix_harness/rpc/rpc_server.py",
    "hotfix_harness/sovereignty/",
    "tfc/sovereignty/",
    "tfc/ext/",
    "bin/hotfix",
    "bin/policy_check.py",
)


def _utc_stamp():
    """Return a compact UTC timestamp suitable for git branches and tags."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _run_git(args, cwd):
    """Run one git command in ``cwd`` and return ``(returncode, stdout, stderr)``."""
    proc = subprocess.run(
        ["git"] + list(args),
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def _engine_path_for_guard(raw):
    """Map legacy ``tfc/`` shadow paths to ``hotfix_harness/`` for constitutional checks."""
    norm = normalize_rel_path(raw)
    if norm.startswith("tfc/"):
        return "hotfix_harness/" + norm[len("tfc/") :]
    return norm


def check_constitutional_guard(changed_paths):
    """Return list of forbidden paths from ``changed_paths`` that violate constitutional boundaries."""
    violations = []
    for raw in changed_paths or []:
        norm = _engine_path_for_guard(raw)
        for frozen in CONSTITUTIONAL_FROZEN_PATHS:
            if frozen.endswith("/"):
                if norm.startswith(frozen):
                    violations.append(norm)
                    break
            elif norm == frozen:
                violations.append(norm)
                break
    return sorted(set(violations))


def create_shadow_worktree(engine_root, label="evolve"):
    """Create an isolated shadow git worktree branched from ``engine_root`` HEAD."""
    root = os.path.abspath(engine_root)
    stamp = _utc_stamp()
    branch = "tfc-%s-%s" % (label, stamp)
    wt_dir = tempfile.mkdtemp(prefix="tfc_shadow_%s_" % stamp)
    os.rmdir(wt_dir)

    rc, _out, err = _run_git(["worktree", "add", "-b", branch, wt_dir, "HEAD"], cwd=root)
    if rc != 0:
        raise RuntimeError("Failed to create shadow worktree: %s" % err)
    return {
        "engine_root": root,
        "worktree_dir": wt_dir,
        "branch": branch,
        "created_at": stamp,
    }


def cleanup_shadow_worktree(worktree_dir, engine_root, branch=None):
    """Remove a shadow git worktree and optionally delete its temporary branch."""
    root = os.path.abspath(engine_root)
    if worktree_dir and os.path.exists(worktree_dir):
        _run_git(["worktree", "remove", "--force", worktree_dir], cwd=root)
        if os.path.exists(worktree_dir):
            shutil.rmtree(worktree_dir, ignore_errors=True)
    if branch:
        _run_git(["branch", "-D", branch], cwd=root)


def _resolve_python_bin(engine_root):
    """Prefer ``<engine_root>/.venv/bin/python`` when present, else ``sys.executable``."""
    venv_py = os.path.join(os.path.abspath(engine_root), ".venv", "bin", "python")
    if os.path.isfile(venv_py):
        return venv_py
    return sys.executable


def verify_shadow_worktree(worktree_dir, engine_root, run_tests=True):
    """Enforce constitutional guard, full ``unittest`` suite, and ``--self-check`` in ``worktree_dir``."""
    wt = os.path.abspath(worktree_dir)
    rc_st, st_out, _ = _run_git(["status", "--porcelain", "-uall"], cwd=wt)
    changed_files = []
    if rc_st == 0 and st_out:
        for line in st_out.splitlines():
            if len(line) >= 4:
                changed_files.append(line[3:].strip())
    # Also include already-committed diff against engine_root HEAD.
    rc_diff, diff_out, _ = _run_git(["diff", "--name-only", "HEAD"], cwd=wt)
    if rc_diff == 0 and diff_out:
        for f in diff_out.splitlines():
            if f.strip() and f.strip() not in changed_files:
                changed_files.append(f.strip())

    violations = check_constitutional_guard(changed_files)
    if violations:
        return {
            "ok": False,
            "changed_files": changed_files,
            "constitutional_violations": violations,
            "tests_ok": False,
            "self_check_ok": False,
            "error": "Constitutional guard blocked edits to protected files: %s" % ", ".join(violations),
        }

    py_bin = _resolve_python_bin(engine_root)
    env = dict(os.environ)
    env["PYTHONPATH"] = wt

    # 1. Zero-LLM structural self-check (supports both hotfix_harness src layout and legacy tfc layout)
    mod_name = "hotfix_harness"
    src_sub = os.path.join(wt, "src")
    if os.path.isdir(os.path.join(src_sub, "hotfix_harness")):
        env["PYTHONPATH"] = src_sub
    elif os.path.isdir(os.path.join(wt, "hotfix_harness")):
        env["PYTHONPATH"] = wt
    elif os.path.isdir(os.path.join(wt, "tfc")):
        mod_name = "tfc"
        env["PYTHONPATH"] = wt
    sc_proc = subprocess.run(
        [py_bin, "-m", mod_name, "--self-check", "--bare"],
        cwd=wt,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    self_check_ok = sc_proc.returncode == 0

    # 2. Full unit test suite inside shadow worktree
    tests_ok = True
    test_tail = ""
    if run_tests and os.path.isdir(os.path.join(wt, "tests")):
        t_proc = subprocess.run(
            [py_bin, "-m", "unittest", "discover", "-s", "tests", "-q"],
            cwd=wt,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        tests_ok = t_proc.returncode == 0
        test_tail = ((t_proc.stdout or "") + "\n" + (t_proc.stderr or "")).strip()[-800:]

    ok = bool(self_check_ok and tests_ok and not violations)
    return {
        "ok": ok,
        "changed_files": changed_files,
        "constitutional_violations": [],
        "tests_ok": tests_ok,
        "self_check_ok": self_check_ok,
        "test_output": test_tail,
        "self_check_output": (sc_proc.stdout or sc_proc.stderr or "").strip()[:500],
    }


def _append_evolution_ledger(engine_root, record):
    """Append an evolution promotion/rollback record to ``<engine_root>/.tfc/evolution_ledger.jsonl``."""
    tfc_dir = os.path.join(os.path.abspath(engine_root), ".tfc")
    os.makedirs(tfc_dir, exist_ok=True)
    path = os.path.join(tfc_dir, "evolution_ledger.jsonl")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def promote_shadow_worktree(worktree_dir, engine_root, branch, summary="TFC V3 self-evolution", run_tests=True):
    """Verify, tag pre-promotion rollback point, atomically promote shadow worktree, and clean up."""
    root = os.path.abspath(engine_root)
    wt = os.path.abspath(worktree_dir)

    verdict = verify_shadow_worktree(wt, root, run_tests=run_tests)
    if not verdict["ok"]:
        return {"ok": False, "verification": verdict, "error": verdict.get("error") or "Verification gate failed."}

    if not verdict["changed_files"]:
        cleanup_shadow_worktree(wt, root, branch=branch)
        return {"ok": False, "verification": verdict, "error": "No changes to promote in shadow worktree."}

    # Stage & commit inside shadow worktree.
    _run_git(["add", "-A"], cwd=wt)
    rc_c, _co, ce = _run_git(["commit", "-m", summary], cwd=wt)
    if rc_c != 0:
        return {"ok": False, "verification": verdict, "error": "Shadow commit failed: %s" % ce}

    rc_sha, shadow_sha, _ = _run_git(["rev-parse", "HEAD"], cwd=wt)
    if rc_sha != 0 or not shadow_sha:
        return {"ok": False, "verification": verdict, "error": "Could not resolve shadow commit SHA."}

    # Tag current live HEAD so rollback is always one atomic command away.
    stamp = _utc_stamp()
    backup_tag = "tfc-pre-evolve-%s" % stamp
    rc_prev, prev_sha, _ = _run_git(["rev-parse", "HEAD"], cwd=root)
    _run_git(["tag", "-a", backup_tag, "-m", "Pre-evolution snapshot before %s" % summary], cwd=root)

    # Fast-forward merge into live engine repo.
    rc_m, _mo, me = _run_git(["merge", "--ff-only", branch], cwd=root)
    if rc_m != 0:
        return {"ok": False, "verification": verdict, "error": "Atomic ff-only promote failed: %s" % me}

    cleanup_shadow_worktree(wt, root, branch=branch)
    rec = {
        "action": "promote",
        "timestamp": stamp,
        "summary": summary,
        "backup_tag": backup_tag,
        "previous_sha": prev_sha,
        "promoted_sha": shadow_sha,
        "changed_files": verdict["changed_files"],
    }
    _append_evolution_ledger(root, rec)
    return {"ok": True, "record": rec, "verification": verdict}


def rollback_last_evolution(engine_root):
    """Restore ``engine_root`` to its most recent ``tfc-pre-evolve-*`` backup tag."""
    root = os.path.abspath(engine_root)
    rc, out, err = _run_git(["tag", "-l", "tfc-pre-evolve-*", "--sort=-creatordate"], cwd=root)
    if rc != 0:
        return {"ok": False, "error": "Could not list rollback tags: %s" % err}
    tags = [t.strip() for t in out.splitlines() if t.strip()]
    if not tags:
        return {"ok": False, "error": "No tfc-pre-evolve-* rollback tags found."}

    latest_tag = tags[0]
    rc_cur, before_sha, _ = _run_git(["rev-parse", "HEAD"], cwd=root)
    rc_res, _ro, re_err = _run_git(["reset", "--hard", latest_tag], cwd=root)
    if rc_res != 0:
        return {"ok": False, "error": "Rollback reset failed: %s" % re_err}
    rc_aft, after_sha, _ = _run_git(["rev-parse", "HEAD"], cwd=root)

    rec = {
        "action": "rollback",
        "timestamp": _utc_stamp(),
        "restored_tag": latest_tag,
        "from_sha": before_sha,
        "to_sha": after_sha,
    }
    _append_evolution_ledger(root, rec)
    return {"ok": True, "record": rec}


def evolution_status(engine_root):
    """Return available rollback tags and recent evolution ledger entries."""
    root = os.path.abspath(engine_root)
    _rc, out, _ = _run_git(["tag", "-l", "tfc-pre-evolve-*", "--sort=-creatordate"], cwd=root)
    tags = [t.strip() for t in out.splitlines() if t.strip()]
    ledger_path = os.path.join(root, ".tfc", "evolution_ledger.jsonl")
    entries = []
    if os.path.isfile(ledger_path):
        try:
            with open(ledger_path, "r", encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        entries.append(json.loads(line))
        except (OSError, ValueError):
            pass
    return {
        "engine_root": root,
        "rollback_tags": tags[:10],
        "recent_events": entries[-10:],
        "constitutional_frozen_paths": list(CONSTITUTIONAL_FROZEN_PATHS),
    }
