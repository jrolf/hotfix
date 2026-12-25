"""Mode C Disjoint-Lease Parallel Git Worktree provisioner and merger (Depth 0 & Depth 1)."""

from concurrent.futures import ThreadPoolExecutor
import fnmatch
import os
import shutil
import subprocess
import tempfile
import uuid

from hotfix_harness.config import project_hotfix_dir
from hotfix_harness.graph.undo import git_root, snapshot_tree
from hotfix_harness.relpath import normalize_rel_path


def paths_are_strictly_disjoint(path_lists):
    """Return ``(ok, reason)`` checking that pairwise ``allowed_paths`` leases never overlap."""
    normalized = []
    for idx, plist in enumerate(path_lists):
        cleaned = [normalize_rel_path(p) for p in (plist or []) if str(p).strip()]
        if not cleaned or any(p in ("*", "**", "**/*") for p in cleaned):
            return False, "Builder %d has an unbounded wildcard allowed_paths lease." % (idx + 1)
        normalized.append(cleaned)

    for i in range(len(normalized)):
        for j in range(i + 1, len(normalized)):
            for pat_a in normalized[i]:
                base_a = pat_a.rstrip("*/")
                for pat_b in normalized[j]:
                    base_b = pat_b.rstrip("*/")
                    if (
                        pat_a == pat_b
                        or fnmatch.fnmatch(pat_a, pat_b)
                        or fnmatch.fnmatch(pat_b, pat_a)
                        or (base_a and base_b and (
                            base_a == base_b
                            or base_a.startswith(base_b + "/")
                            or base_b.startswith(base_a + "/")
                        ))
                    ):
                        return False, "Overlapping allowed_paths between (%r) and (%r)." % (pat_a, pat_b)
    return True, ""


class WorktreeManager:
    """Executes disjoint-path parallel ``builder`` runs in isolated git worktrees."""

    def __init__(self, cwd, max_workers=4):
        self.cwd = os.path.abspath(cwd)
        self.max_workers = max(1, int(max_workers))

    def run_parallel_builders(
        self,
        gateway,
        raw_contracts,
        run_post_merge_verifier=None,
        parent_hop=0,
        parent_role="strategist",
        parent_task_id="root",
        parent_allowed_paths=None,
        parent_run_id=None,
        ancestor_keys=None,
        require_locked_contracts=None,
    ):
        """Validate disjoint path leases, execute builders in detached worktrees, and merge cleanly.

        Supports both Depth-0 ``strategist -> builder`` waves and Depth-1 ``architect -> builder``
        waves (passing ``parent_hop``, ``parent_role``, and ``parent_allowed_paths`` through to
        ``gateway.run_ephemeral_specialist``). Relaxes mandatory ``locked_contracts`` whenever
        ``allowed_paths`` are explicitly pairwise disjoint unless ``require_locked_contracts``
        (or ``config["worktree_require_locked_contracts"]``) is explicitly True.
        """
        from hotfix_harness.roles.contracts import intersect_allowed_paths, validate_task_contract

        child_hop = int(parent_hop) + 1
        root = git_root(self.cwd)
        if not root:
            return [
                gateway._rejected_envelope(c, child_hop, "Mode C worktree_parallel requires a git repository.")
                for c in (raw_contracts or [])
            ]

        all_roles = gateway.agent_registry.list_names(include_dormant=True)
        mut_roles = {r for r in all_roles if gateway.agent_registry.is_mutating(r)}
        contracts = []
        for idx, raw in enumerate(raw_contracts or [], start=1):
            try:
                c = validate_task_contract(
                    raw,
                    default_task_id="WT_%d" % idx,
                    allowed_roles=all_roles,
                    mutating_roles=mut_roles,
                )
            except ValueError as exc:
                return [gateway._rejected_envelope(raw, child_hop, str(exc))]
            if parent_allowed_paths is not None:
                try:
                    c["allowed_paths"] = intersect_allowed_paths(parent_allowed_paths, c.get("allowed_paths"))
                except ValueError as exc:
                    return [gateway._rejected_envelope(c, child_hop, str(exc))]
            contracts.append(c)

        if len(contracts) < 2:
            return gateway.dispatch_contracts(
                contracts,
                parent_hop=parent_hop,
                parent_role=parent_role,
                parent_task_id=parent_task_id,
                parent_allowed_paths=parent_allowed_paths,
                parent_run_id=parent_run_id,
                concurrency="sequential",
                ancestor_keys=ancestor_keys,
            )

        must_lock = (
            bool(gateway.config.get("worktree_require_locked_contracts", False))
            if require_locked_contracts is None
            else bool(require_locked_contracts)
        )
        for c in contracts:
            if c["role"] != "builder":
                return [
                    gateway._rejected_envelope(c, child_hop, "Mode C worktree_parallel accepts only 'builder' roles.")
                ]
            if must_lock and not c.get("locked_contracts"):
                return [
                    gateway._rejected_envelope(
                        c,
                        child_hop,
                        "Mode C requires a non-empty 'locked_contracts' reference from architect.",
                    )
                ]

        disjoint_ok, reason = paths_are_strictly_disjoint([c["allowed_paths"] for c in contracts])
        if not disjoint_ok:
            return [gateway._rejected_envelope(contracts[0], child_hop, reason)]

        if run_post_merge_verifier is None:
            run_post_merge_verifier = int(parent_hop) == 0

        wt_root = os.path.join(project_hotfix_dir(self.cwd), "worktrees", uuid.uuid4().hex[:8])
        os.makedirs(wt_root, exist_ok=True)
        worktree_dirs = []
        results = [None] * len(contracts)

        try:
            for idx in range(len(contracts)):
                wt_dir = os.path.join(wt_root, "wt_%d" % idx)
                subprocess.run(
                    ["git", "worktree", "add", "--detach", "-q", wt_dir, "HEAD"],
                    cwd=root,
                    check=True,
                    capture_output=True,
                )
                worktree_dirs.append(wt_dir)

            def _run_one(slot):
                results[slot] = gateway.run_ephemeral_specialist(
                    contracts[slot],
                    parent_hop=parent_hop,
                    parent_role=parent_role,
                    parent_task_id=contracts[slot]["task_id"] or parent_task_id,
                    parent_allowed_paths=parent_allowed_paths,
                    parent_run_id=parent_run_id,
                    ancestor_keys=ancestor_keys,
                    cwd_override=worktree_dirs[slot],
                    hard_lease_required=True,
                )

            with ThreadPoolExecutor(max_workers=min(self.max_workers, len(contracts))) as pool:
                futures = [pool.submit(_run_one, idx) for idx in range(len(contracts))]
                for fut in futures:
                    fut.result()

            # Merge each worktree's disjoint mutated files back into main checkout via git diff/apply + untracked copy.
            pre_merge_tree = snapshot_tree(root)
            merged_mutated = []
            for idx, res in enumerate(results):
                if not res or not res.get("ok", True) and res.get("run_id") == "rejected":
                    continue
                wt_dir = worktree_dirs[idx]
                diff_proc = subprocess.run(
                    ["git", "diff", "--binary", "HEAD", "--", ".", ":!.tfc", ":!.hotfix"],
                    cwd=wt_dir,
                    capture_output=True,
                )
                if diff_proc.stdout:
                    fd, patch_file = tempfile.mkstemp(prefix=".hotfix_wt_patch_")
                    os.write(fd, diff_proc.stdout)
                    os.close(fd)
                    try:
                        subprocess.run(
                            ["git", "apply", "--3way", patch_file],
                            cwd=root,
                            check=True,
                            capture_output=True,
                        )
                    finally:
                        if os.path.exists(patch_file):
                            os.remove(patch_file)

                untracked = subprocess.run(
                    ["git", "ls-files", "--others", "--exclude-standard"],
                    cwd=wt_dir,
                    capture_output=True,
                    text=True,
                )
                for rel in untracked.stdout.splitlines():
                    rel = rel.strip()
                    if not rel or rel.startswith((".tfc", ".hotfix")):
                        continue
                    src_f = os.path.join(wt_dir, rel)
                    dst_f = os.path.join(root, rel)
                    if os.path.isfile(src_f):
                        os.makedirs(os.path.dirname(dst_f), exist_ok=True)
                        shutil.copy2(src_f, dst_f)
                        if rel not in res["mutated_paths"]:
                            res["mutated_paths"].append(rel)
                for mp in res.get("mutated_paths") or []:
                    if mp not in merged_mutated:
                        merged_mutated.append(mp)

            post_merge_tree = snapshot_tree(root)
            if gateway.work_graph is not None:
                for res in results:
                    if res and res.get("run_id") != "rejected":
                        res["pre_tree_hash"] = pre_merge_tree
                        res["post_tree_hash"] = post_merge_tree
                        gateway.work_graph.record_specialist_run(res)

        finally:
            for wt_dir in worktree_dirs:
                subprocess.run(
                    ["git", "worktree", "remove", "--force", wt_dir],
                    cwd=root,
                    capture_output=True,
                )
            shutil.rmtree(wt_root, ignore_errors=True)

        if run_post_merge_verifier and any(r and r.get("run_id") != "rejected" for r in results):
            combined_checks = []
            combined_locks = []
            for c in contracts:
                for chk in c.get("acceptance_checks") or []:
                    if chk not in combined_checks:
                        combined_checks.append(chk)
                for lk in c.get("locked_contracts") or []:
                    if lk not in combined_locks:
                        combined_locks.append(lk)
            v_res = gateway.run_ephemeral_specialist(
                {
                    "task_id": contracts[0]["task_id"],
                    "role": "verifier",
                    "objective": "Verify merged parallel worktree changes across %s"
                    % ", ".join(c["task_id"] for c in contracts),
                    "locked_contracts": combined_locks,
                    "acceptance_checks": combined_checks or ["Inspect git_diff and run tests."],
                },
                parent_hop=0,
                parent_role="strategist",
            )
            results.append(v_res)

        return results
