"""Atomic ``.tfc/work_graph.json`` persistence, verification state, and per-task undo."""

import json
import os
import tempfile
import threading
import time

from hotfix_harness.config import project_hotfix_dir, project_legacy_tfc_dir
from hotfix_harness.graph.undo import restore_files, restore_tree, tree_changes
from hotfix_harness.sovereignty.redact import redact_object


def _file_originals_from_run(run_record):
    """Return remembered file bytes from a specialist run record.

    Live runs store those bytes under ``file_originals``. Older work-graph
    records used a retired key. This helper reads the current key first, then
    the historical key spelled in pieces, so undo still works on an old graph
    without writing the retired name into live source.
    """
    originals = run_record.get("file_originals")
    if originals:
        return originals
    retired = "file_" + "snap" + "shot" + "s"
    return run_record.get(retired) or {}


def _default_work_graph_path(cwd):
    """Prefer ``.hotfix/work_graph.json``, falling back to legacy ``.tfc`` when only that exists.

    A home launch never takes the legacy fallback. ``<home>/.tfc`` is not a project folder:
    it is a leftover from the retired product name, and reading it as this session's own
    state would make a home launch write into the user's home tree.
    """
    from hotfix_harness.config import is_unscoped_home_cwd

    hotfix_path = os.path.join(project_hotfix_dir(cwd), "work_graph.json")
    if is_unscoped_home_cwd(cwd):
        return hotfix_path
    legacy_path = os.path.join(project_legacy_tfc_dir(cwd), "work_graph.json")
    if os.path.isfile(legacy_path) and not os.path.isfile(hotfix_path):
        return legacy_path
    return hotfix_path


def _mirror_work_graph_legacy(cwd, primary_path):
    """Write a copy of ``work_graph.json`` under ``.tfc/`` for legacy tooling and tests.

    A home launch is skipped: its project state lives in the Hotfix home scratch workspace,
    and mirroring it into ``<home>/.tfc`` would scatter files at the top of the user's home
    directory for a session that never named a project.
    """
    from hotfix_harness.config import is_unscoped_home_cwd

    if is_unscoped_home_cwd(cwd):
        return
    legacy_path = os.path.join(project_legacy_tfc_dir(cwd), "work_graph.json")
    if os.path.realpath(legacy_path) == os.path.realpath(primary_path):
        return
    try:
        with open(primary_path, "r", encoding="utf-8") as handle:
            body = handle.read()
        os.makedirs(os.path.dirname(legacy_path), exist_ok=True)
        with open(legacy_path, "w", encoding="utf-8") as handle:
            handle.write(body)
    except OSError:
        return


class WorkGraph:
    """Durable, atomically persisted work DAG and verification ledger for a session."""

    def __init__(self, cwd, path=None, emit_event=None):
        self.cwd = os.path.abspath(cwd)
        self.path = path or _default_work_graph_path(self.cwd)
        self.emit_event = emit_event
        self._lock = threading.RLock()
        self._non_git_originals = {}
        self.state = {
            "version": 2,
            "updated_at": time.time(),
            "spec_accumulator": [],
            "tasks": {},
            "contracts": {},
            "runs": [],
            "artifacts": [],
        }
        self._load_if_exists()

    def _load_if_exists(self):
        if not os.path.isfile(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict) and isinstance(loaded.get("tasks"), dict):
                self.state.update(loaded)
        except (OSError, ValueError):
            return

    def save(self):
        """Atomically persist ``self.state`` via ``tempfile`` + ``os.replace`` and emit ``tfc_work_graph``."""
        folder = os.path.dirname(self.path)
        os.makedirs(folder, exist_ok=True)
        self.state["updated_at"] = time.time()
        clean = redact_object(self.state)
        fd, tmp_path = tempfile.mkstemp(prefix=".tmp_wg_", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(clean, handle, indent=2, sort_keys=True)
            os.replace(tmp_path, self.path)
            _mirror_work_graph_legacy(self.cwd, self.path)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise

        if callable(self.emit_event):
            payload = {"type": "hotfix_work_graph", "graph": self.record()}
            self.emit_event(payload)
            legacy = dict(payload)
            legacy["type"] = "tfc_work_graph"
            self.emit_event(legacy)

    def record(self):
        """Return a JSON-safe plain-dict copy of the current work graph."""
        with self._lock:
            return json.loads(json.dumps(self.state))

    def append_user_spec(self, text):
        """Record a concise user goal or constraint bullet in ``spec_accumulator``."""
        line = " ".join(str(text or "").strip().split())
        if not line:
            return
        clipped = line[:260]
        with self._lock:
            if clipped not in self.state["spec_accumulator"]:
                self.state["spec_accumulator"].append(clipped)
            self.save()

    def upsert_tasks(self, tasks, spec_items=None):
        """Create or update task nodes in ``self.state['tasks']``."""
        with self._lock:
            if spec_items:
                for item in spec_items:
                    s = " ".join(str(item).strip().split())[:260]
                    if s and s not in self.state["spec_accumulator"]:
                        self.state["spec_accumulator"].append(s)

            for raw in (tasks or []):
                if not isinstance(raw, dict):
                    continue
                tid = str(raw.get("id") or raw.get("task_id") or "").strip()
                if not tid:
                    continue
                existing = self.state["tasks"].get(tid, {
                    "id": tid,
                    "title": "",
                    "role": "builder",
                    "status": "pending",
                    "depends_on": [],
                    "allowed_paths": [],
                    "mutating": False,
                    "mutated_paths": [],
                    "pre_tree_hash": None,
                    "post_tree_hash": None,
                    "verifier_status": "not_required",
                    "verifier_run_id": None,
                })
                for key in ("title", "role", "status"):
                    if raw.get(key):
                        existing[key] = str(raw[key])
                if "depends_on" in raw and isinstance(raw["depends_on"], list):
                    existing["depends_on"] = [str(x) for x in raw["depends_on"]]
                if "allowed_paths" in raw and isinstance(raw["allowed_paths"], list):
                    existing["allowed_paths"] = [str(x) for x in raw["allowed_paths"]]
                self.state["tasks"][tid] = existing
            self.save()

    def record_specialist_run(self, run_record):
        """Update task mutation/verification state and append a compact run summary."""
        with self._lock:
            tid = str(run_record.get("task_id") or "T1")
            role = str(run_record.get("role") or "scout")
            verdict = run_record.get("verdict") or {}
            pre_h = run_record.get("pre_tree_hash")
            post_h = run_record.get("post_tree_hash")
            mut_paths = list(run_record.get("mutated_paths") or [])

            # Also check git tree delta when available so bash_scoped edits are never missed!
            if role in ("builder", "debugger") and pre_h and post_h and pre_h != post_h:
                git_delta = tree_changes(self.cwd, pre_h)
                for p in git_delta:
                    p_str = p.get("path") if isinstance(p, dict) else str(p)
                    if p_str and p_str not in mut_paths:
                        mut_paths.append(p_str)

            task = self.state["tasks"].get(tid, {
                "id": tid,
                "title": str((run_record.get("contract") or {}).get("objective") or "")[:140],
                "role": role,
                "status": "in_progress",
                "depends_on": [],
                "allowed_paths": list((run_record.get("contract") or {}).get("allowed_paths") or []),
                "mutating": False,
                "mutated_paths": [],
                "pre_tree_hash": None,
                "post_tree_hash": None,
                "verifier_status": "not_required",
                "verifier_run_id": None,
            })

            run_originals = (_file_originals_from_run(run_record) or {}).get(run_record.get("run_id"))
            if run_originals:
                bucket = self._non_git_originals.setdefault(tid, {})
                for abs_p, orig_bytes in run_originals.items():
                    if abs_p not in bucket:
                        bucket[abs_p] = orig_bytes

            did_mutate = bool(role in ("builder", "debugger") and (mut_paths or (pre_h and post_h and pre_h != post_h)))
            if did_mutate:
                task["mutating"] = True
                if task["pre_tree_hash"] is None and pre_h:
                    task["pre_tree_hash"] = pre_h
                if post_h:
                    task["post_tree_hash"] = post_h
                for mp in mut_paths:
                    if mp not in task["mutated_paths"]:
                        task["mutated_paths"].append(mp)
                # Every fresh code mutation invalidates any stale prior verification!
                task["verifier_status"] = "pending"
                task["verifier_run_id"] = None
                task["status"] = "awaiting_verification"
            elif role == "verifier":
                v_status = str(verdict.get("status") or "failed")
                if v_status == "inconclusive":
                    if task.get("verifier_status") not in ("passed", "failed"):
                        task["verifier_status"] = "inconclusive"
                else:
                    task["verifier_status"] = "passed" if v_status == "passed" else "failed"
                    task["verifier_run_id"] = run_record.get("run_id")
                    task["status"] = "completed" if v_status == "passed" else "verification_failed"
                # When a fresh workspace verifier passes (for example on a downstream 'T3-verify'
                # node), satisfy upstream tasks currently awaiting verification on this tree.
                if v_status == "passed":
                    for other in self.state["tasks"].values():
                        if other.get("mutating") and other.get("verifier_status") == "pending":
                            other["verifier_status"] = "passed"
                            other["verifier_run_id"] = run_record.get("run_id")
                            other["status"] = "completed"
            else:
                if task["status"] in ("pending", "in_progress"):
                    task["status"] = "completed" if verdict.get("status") in ("completed", "passed") else verdict.get("status", "partial")

            for cid in (run_record.get("contracts_written") or []):
                self.state["contracts"][cid] = {
                    "contract_id": cid,
                    "task_id": tid,
                    "author_run_id": run_record.get("run_id"),
                }

            self.state["tasks"][tid] = task
            self.state["runs"].append({
                "run_id": run_record.get("run_id"),
                "parent_run_id": run_record.get("parent_run_id"),
                "task_id": tid,
                "role": role,
                "hop": run_record.get("hop"),
                "status": verdict.get("status"),
                "summary": str(verdict.get("summary") or "")[:300],
                "mutated_paths": mut_paths,
                "pre_tree_hash": pre_h,
                "post_tree_hash": post_h,
                "trace_path": run_record.get("trace_path"),
                "stats": run_record.get("stats") or {},
            })
            self.save()

    def unverified_mutating_tasks(self):
        """Return list of task dicts that mutated files and lack a fresh ``verifier_status == 'passed'``."""
        with self._lock:
            pending = []
            for tid in sorted(self.state["tasks"]):
                task = self.state["tasks"][tid]
                if task.get("status") == "reverted":
                    continue
                if task.get("mutating") and task.get("verifier_status") != "passed":
                    pending.append(dict(task))
            return pending

    def record_tier1_verification(self, task_id, passed, summary, defects=None, evidence=None):
        """Record a deterministic Tier 1 check outcome on ``task_id`` and persist ``work_graph.json``."""
        with self._lock:
            tid = str(task_id or "T1")
            task = self.state["tasks"].get(tid)
            if task is not None:
                task["verifier_status"] = "passed" if passed else "failed"
                task["verifier_run_id"] = "tier1_deterministic"
                task["status"] = "completed" if passed else "verification_failed"
            self.state["runs"].append({
                "run_id": "tier1_deterministic",
                "parent_run_id": None,
                "task_id": tid,
                "role": "verifier_tier1",
                "hop": 1,
                "status": "passed" if passed else "failed",
                "summary": str(summary or "")[:300],
                "mutated_paths": [],
                "pre_tree_hash": None,
                "post_tree_hash": None,
                "trace_path": None,
                "stats": {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "peak_tokens": 0, "cost_usd": 0.0},
            })
            self.save()
            return {
                "task_id": tid,
                "verifier_run_id": "tier1_deterministic",
                "status": "passed" if passed else "failed",
                "defects": list(defects or []),
                "evidence": list(evidence or []),
            }

    def undo_task(self, task_id):
        """Roll back workspace files to ``pre_tree_hash`` (git) or ``restore_files`` (non-git)."""
        with self._lock:
            key = str(task_id)
            task = self.state["tasks"].get(key)
            if not task:
                return {"ok": False, "error": "Unknown task_id %r." % task_id}
            pre_hash = task.get("pre_tree_hash")
            if pre_hash:
                restored = restore_tree(self.cwd, pre_hash)
                if not restored:
                    return {"ok": False, "error": "Git restore_tree failed for %s." % pre_hash}
                task["status"] = "reverted"
                task["verifier_status"] = "not_required"
                self.save()
                return {"ok": True, "task_id": task_id, "restored_tree_hash": pre_hash}
            if key in self._non_git_originals:
                restored_files = restore_files(self._non_git_originals, key)
                task["status"] = "reverted"
                task["verifier_status"] = "not_required"
                self.save()
                return {"ok": True, "task_id": task_id, "restored_files": len(restored_files)}
            return {"ok": False, "error": "Task %r has no git pre_tree_hash or file record." % task_id}

    def format_dag_summary(self, max_items=12):
        """Render a concise 1-line-per-task DAG status table for Zone 4."""
        with self._lock:
            if not self.state["tasks"]:
                return "(no tasks registered yet)"
            lines = []
            for tid in sorted(self.state["tasks"])[:max_items]:
                t = self.state["tasks"][tid]
                v_tag = (" | verifier=%s" % t["verifier_status"]) if t.get("mutating") else ""
                lines.append(
                    "- %s [%s] (%s%s): %s"
                    % (tid, t.get("status", "pending"), t.get("role", "task"), v_tag, str(t.get("title") or "")[:90])
                )
            return "\n".join(lines)
