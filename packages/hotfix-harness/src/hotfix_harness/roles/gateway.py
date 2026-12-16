"""3-Hop Specialist Admission Gateway, cycle suppression, trace persistence, and fan-out."""

import hashlib
import json
import os
import tempfile
import threading
import time

from thoughtflow import DELEGATE, TOOL

from hotfix_harness.config import project_tfc_dir
from hotfix_harness.graph.undo import git_root, snapshot_tree
from hotfix_harness.graph.worktree import WorktreeManager, paths_are_strictly_disjoint
from hotfix_harness.roles.contracts import (
    build_contract_item_schema,
    intersect_allowed_paths,
    validate_task_contract,
    wrap_quarantined_verdict,
)
from hotfix_harness.roles.registry import AgentRegistry
from hotfix_harness.roles.specialists import continue_warm_specialist_loop, execute_specialist_loop
from hotfix_harness.sovereignty.redact import redact_object
from hotfix_harness.tools import SPECIALIST_ROLES


ROLE_ALLOWED_SUBDELEGATIONS = {
    "strategist": SPECIALIST_ROLES,
    "scout": (),
    "researcher": (),
    "architect": ("scout", "researcher", "builder", "debugger"),
    "builder": ("scout", "debugger"),
    "debugger": ("scout", "researcher"),
    "verifier": (),
}

MUTATING_ROLES = frozenset({"builder", "debugger"})


def handoff_is_empty(role, verdict):
    """Return True when a scout's verdict carries no localization a consumer can use.

    Only ``scout`` handoffs are judged, because localization is the scout's whole product.
    A verdict counts as empty when it has no spans, no evidence pointers, no test command,
    and a summary that is missing, the loop's placeholder (``"Completed scout task T1."``,
    ``"Specialist finished without summary."``), or under 40 characters. A ``failed`` or
    ``blocked`` scout is not empty: it is reporting why it could not localize.

    >>> handoff_is_empty("scout", {"status": "completed", "summary": "Completed scout task T1_scout."})
    True
    >>> handoff_is_empty("scout", {"status": "completed", "summary": "x", "evidence": ["a.py:1-9"]})
    False
    >>> handoff_is_empty("builder", {"status": "completed", "summary": ""})
    False
    """
    if role != "scout" or not isinstance(verdict, dict):
        return False
    if str(verdict.get("status") or "completed") in ("failed", "blocked"):
        return False
    if verdict.get("spans") or verdict.get("evidence") or verdict.get("test_command"):
        return False
    summary = str(verdict.get("summary") or "").strip()
    if not summary or len(summary) < 40:
        return True
    return summary.startswith("Completed scout task") or summary == "Specialist finished without summary."


def _atomic_save_trace_json(memory_obj, trace_path):
    """Save redacted ephemeral ``MEMORY`` JSON atomically to ``trace_path``."""
    folder = os.path.dirname(trace_path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_trace_", dir=folder)
    os.close(fd)
    try:
        memory_obj.to_json(tmp_path, slim=False)
        with open(tmp_path, "r", encoding="utf-8") as handle:
            parsed = json.load(handle)
        scrubbed = redact_object(parsed)
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(scrubbed, handle, indent=2, sort_keys=True)
        os.replace(tmp_path, trace_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def compute_idempotency_key(parent_task_id, role, objective, tree_hash):
    """Compute a deterministic fingerprint preventing self-recursive or duplicate sibling spawns."""
    norm_obj = " ".join(str(objective or "").lower().split())
    payload = "%s|%s|%s|%s" % (parent_task_id or "root", role, norm_obj, tree_hash or "no_git")
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class AdmissionGateway:
    """Governs all ``Hop 1..3`` Specialist dispatches, leases, traces, and ``DELEGATE`` fan-outs."""

    def __init__(
        self,
        cwd,
        config,
        llm_builder,
        artifact_store,
        vector_index=None,
        work_graph=None,
        session_id="default",
        mcp_servers=None,
        home_dir=None,
        trusted=False,
        calibrator=None,
        emit_event=None,
        cancel_event=None,
        stream_events=False,
        agent_registry=None,
        policy_engine=None,
        hook_bus=None,
        team_config=None,
        hermetic_team=False,
        worktree_manager=None,
        mcp_manager=None,
    ):
        self.cwd = os.path.abspath(cwd)
        self.config = dict(config)
        self.llm_builder = llm_builder
        self.artifact_store = artifact_store
        self.vector_index = vector_index
        self.work_graph = work_graph
        self.session_id = str(session_id)
        self.mcp_servers = list(mcp_servers or [])
        self.home_dir = home_dir
        self.trusted = bool(trusted)
        self.calibrator = calibrator
        self.emit_event = emit_event
        self.cancel_event = cancel_event
        self.stream_events = bool(stream_events)
        self.team_config = team_config
        self.hermetic_team = bool(hermetic_team)
        self.agent_registry = agent_registry or AgentRegistry(
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bool(self.config.get("bare")),
            team_agents=(team_config or {}).get("agents") if isinstance(team_config, dict) else None,
            hermetic=self.hermetic_team,
        )
        self.policy_engine = policy_engine
        self.hook_bus = hook_bus
        self.worktree_manager = worktree_manager or WorktreeManager(cwd=self.cwd)
        self.mcp_manager = mcp_manager

        tfc_dir = project_tfc_dir(self.cwd)
        self.traces_dir = os.path.join(tfc_dir, "traces", self.session_id)
        self.epochs_dir = os.path.join(tfc_dir, "epochs", self.session_id)
        os.makedirs(self.traces_dir, exist_ok=True)
        os.makedirs(self.epochs_dir, exist_ok=True)

        self._lock = threading.Lock()
        self._run_seq = 0
        self.completed_runs = []
        self._parent_child_counts = {}

    def _next_run_id(self, role, hop):
        """Allocate a monotonic run identifier such as ``r003_h1_scout``."""
        with self._lock:
            self._run_seq += 1
            return "r%03d_h%d_%s" % (self._run_seq, hop, role)

    def _effective_max_depth(self):
        """Return maximum specialist depth (default 2: Depth 0 Strategist -> Depth 1 -> Depth 2 leaf)."""
        if "max_delegation_hops" in self.config and self.config.get("max_delegation_hops") is not None:
            return int(self.config["max_delegation_hops"])
        return int(self.config.get("max_delegation_depth") or 2)

    def make_subdelegate_tool(self, current_hop, current_role, current_task_id, current_allowed_paths, current_run_id, active_keys):
        """Return a typed ``delegate_task`` ``TOOL`` for ``current_hop``, or ``None`` at leaf depth."""
        max_hops = self._effective_max_depth()
        allowed_children = list(self.agent_registry.allowed_subdelegations(current_role))
        if current_hop >= max_hops or not allowed_children:
            return None
        # When max_hops >= 3 (legacy override), restrict Hop 3+ leaf helpers to scout.
        if max_hops >= 3 and current_hop + 1 == max_hops and current_role != "strategist":
            allowed_children = [r for r in allowed_children if r == "scout"]
            if not allowed_children:
                return None

        def _sub_delegate(assignments, concurrency="auto"):
            items = assignments if isinstance(assignments, list) else [assignments]
            outcomes = self.dispatch_contracts(
                raw_contracts=items,
                parent_hop=current_hop,
                parent_role=current_role,
                parent_task_id=current_task_id,
                parent_allowed_paths=current_allowed_paths,
                parent_run_id=current_run_id,
                concurrency=concurrency,
                ancestor_keys=active_keys,
            )
            return "\n\n".join(o["quarantined_text"] for o in outcomes)

        def _coalesce_sub_delegate(batch_items):
            merged_contracts = []
            slices = []
            chosen_concurrency = "auto"
            for entry in batch_items:
                args_d = entry.get("args") if isinstance(entry.get("args"), dict) else {}
                raw_assign = args_d.get("assignments")
                sub_items = raw_assign if isinstance(raw_assign, list) else ([raw_assign] if raw_assign else [])
                if args_d.get("concurrency") in ("parallel", "worktree_parallel"):
                    chosen_concurrency = args_d["concurrency"]
                start_i = len(merged_contracts)
                merged_contracts.extend(sub_items)
                slices.append((start_i, len(merged_contracts)))
            outcomes = self.dispatch_contracts(
                raw_contracts=merged_contracts,
                parent_hop=current_hop,
                parent_role=current_role,
                parent_task_id=current_task_id,
                parent_allowed_paths=current_allowed_paths,
                parent_run_id=current_run_id,
                concurrency=chosen_concurrency,
                ancestor_keys=active_keys,
            )
            return [
                "\n\n".join(o["quarantined_text"] for o in outcomes[s:e])
                for s, e in slices
            ]

        tool = TOOL(
            name="delegate_task",
            description=(
                "Sub-delegate bounded 7-part task contracts to permitted child specialists (%s) at Depth %d. "
                "Use concurrency='parallel' for read-only scouts or concurrency='worktree_parallel' for builders with strictly disjoint allowed_paths."
                % (", ".join(allowed_children), current_hop + 1)
            ),
            parameters={
                "type": "object",
                "properties": {
                    "assignments": {
                        "type": "array",
                        "description": "List of typed 7-part task contracts for child specialists.",
                        "items": build_contract_item_schema(allowed_children),
                    },
                    "concurrency": {
                        "type": "string",
                        "enum": ["auto", "sequential", "parallel", "worktree_parallel"],
                    },
                },
                "required": ["assignments"],
            },
            fn=_sub_delegate,
        )
        tool.coalesce_batch = _coalesce_sub_delegate
        return tool

    def run_ephemeral_specialist(
        self,
        raw_contract,
        parent_hop=0,
        parent_role="strategist",
        parent_task_id="root",
        parent_allowed_paths=None,
        parent_run_id=None,
        ancestor_keys=None,
        cwd_override=None,
        retain_warm_handle=False,
        deadline_monotonic=None,
        token_limit=None,
        stage=None,
        max_iterations_override=None,
    ):
        """Admit, execute in a fresh ``MEMORY()``, trace-persist, and garbage-collect one Specialist.

        V4a Slice A parameters:
          - ``deadline_monotonic``: absolute stage deadline for this specialist (bound onto
            its ``MMUAgent`` and LLM). ``None`` keeps V3c trial-only pacing.
          - ``stage``: stage name (``"build"``, ``"verify"``, ``"repair"``...). When given, the
            gateway emits ``tfc_stage_start`` / ``tfc_stage_end`` around the run.
        """
        max_hops = self._effective_max_depth()
        child_hop = int(parent_hop) + 1
        if child_hop > max_hops:
            return self._rejected_envelope(
                raw_contract,
                child_hop,
                "Max delegation depth exceeded (%d > %d)." % (child_hop, max_hops),
            )

        all_roles = self.agent_registry.list_names(include_dormant=True)
        mut_roles = {r for r in all_roles if self.agent_registry.is_mutating(r)}
        try:
            contract = validate_task_contract(
                raw_contract,
                allowed_roles=all_roles,
                mutating_roles=mut_roles,
            )
        except ValueError as exc:
            return self._rejected_envelope(raw_contract, child_hop, str(exc))

        role = contract["role"]
        agent_spec = self.agent_registry.get(role)
        allowed_for_parent = self.agent_registry.allowed_subdelegations(parent_role)
        is_dormant_explicit = bool(agent_spec and agent_spec.get("dormant") and parent_role == "strategist")
        if role not in allowed_for_parent and not is_dormant_explicit:
            return self._rejected_envelope(
                contract,
                child_hop,
                "Role %r is not permitted to spawn %r (allowed: %s)."
                % (parent_role, role, ", ".join(allowed_for_parent) or "none"),
            )

        if parent_hop > 0 and parent_role == "builder" and parent_run_id:
            role_cap = int(
                self.config.get("builder_max_scout_delegations", 2)
                if role == "scout"
                else (self.config.get("builder_max_debugger_delegations", 1) if role == "debugger" else 0)
            )
            with self._lock:
                per_parent = self._parent_child_counts.setdefault(parent_run_id, {})
                used_cnt = int(per_parent.get(role, 0))
                if used_cnt >= role_cap:
                    return self._rejected_envelope(
                        contract,
                        child_hop,
                        "Per-builder delegation cap reached for %r (%d/%d)." % (role, used_cnt, role_cap),
                    )
                per_parent[role] = used_cnt + 1

        # Structural Invariant 1 (V5 orthogonal authority): spawning a mutating child requires
        # delegation_authority == "tactical_mutating" (even when parent direct_mutation is False, e.g. architect).
        parent_authority = self.agent_registry.delegation_authority(parent_role)
        child_mutating = role in mut_roles
        if parent_hop > 0 and child_mutating and parent_authority != "tactical_mutating":
            return self._rejected_envelope(
                contract,
                child_hop,
                "Privilege escalation denied: parent %r (delegation_authority=%s) cannot spawn mutating %r."
                % (parent_role, parent_authority, role),
            )

        if child_mutating and parent_allowed_paths is not None:
            try:
                contract["allowed_paths"] = intersect_allowed_paths(
                    parent_allowed_paths,
                    contract.get("allowed_paths"),
                )
            except ValueError as exc:
                return self._rejected_envelope(contract, child_hop, str(exc))

        target_cwd = os.path.abspath(cwd_override or self.cwd)
        pre_tree_hash = snapshot_tree(target_cwd) if child_mutating else None
        idem_key = compute_idempotency_key(parent_task_id, role, contract["objective"], pre_tree_hash)
        seen_ancestors = set(ancestor_keys or ())
        if idem_key in seen_ancestors:
            return self._rejected_envelope(
                contract,
                child_hop,
                "Duplicate/cyclic specialist dispatch blocked for (%s, %r)." % (role, contract["objective"][:80]),
            )

        run_id = self._next_run_id(role, child_hop)
        next_ancestors = seen_ancestors | {idem_key}
        delegate_tool = self.make_subdelegate_tool(
            current_hop=child_hop,
            current_role=role,
            current_task_id=contract["task_id"],
            current_allowed_paths=contract.get("allowed_paths"),
            current_run_id=run_id,
            active_keys=next_ancestors,
        )

        llm, model_spec = self.llm_builder(role=role)
        self._emit({
            "type": "hotfix_subagent_start",
            "run_id": run_id,
            "parent_run_id": parent_run_id,
            "task_id": contract["task_id"],
            "role": role,
            "hop": child_hop,
            "objective": contract["objective"],
        })
        self._emit({
            "type": "hotfix_delegation_node",
            "phase": "started",
            "run_id": run_id,
            "parent_run_id": parent_run_id,
            "task_id": contract["task_id"],
            "role": role,
            "hop": child_hop,
            "contract": contract,
        })

        wants_mcp = role in ("researcher", "scout", "builder") or bool(
            agent_spec and "mcp" in [str(t).strip().lower() for t in (agent_spec.get("tools") or ())]
        )
        resolved_mcp = None
        if wants_mcp:
            if self.mcp_manager is not None:
                resolved_mcp = self.mcp_manager.ensure_connected()
            else:
                resolved_mcp = self.mcp_servers

        stage_t0 = self._stage_start(stage, role, run_id, deadline_monotonic)
        exec_out = execute_specialist_loop(
            contract=contract,
            hop=child_hop,
            run_id=run_id,
            llm=llm,
            model_spec=model_spec,
            config=self.config,
            cwd=target_cwd,
            artifact_store=self.artifact_store,
            vector_index=self.vector_index,
            delegate_tool=delegate_tool,
            mcp_servers=resolved_mcp,
            base_tree_hash=pre_tree_hash,
            epochs_dir=self.epochs_dir,
            home_dir=self.home_dir,
            trusted=self.trusted,
            calibrator=self.calibrator,
            emit_event=self.emit_event,
            cancel_event=self.cancel_event,
            stream_events=self.stream_events,
            agent_spec=agent_spec,
            policy_engine=self.policy_engine,
            hook_bus=self.hook_bus,
            team_config=self.team_config,
            hermetic_team=self.hermetic_team,
            stage_deadline_monotonic=deadline_monotonic,
            stage_token_limit=token_limit,
            max_iterations_override=max_iterations_override,
        )
        was_empty_handoff = handoff_is_empty(role, exec_out.get("verdict"))
        if was_empty_handoff:
            exec_out = self._reask_empty_handoff(
                exec_out,
                contract,
                llm,
                model_spec,
                target_cwd,
                run_id,
                deadline_monotonic,
                token_limit,
            )
        self._stage_end(stage, role, run_id, deadline_monotonic, stage_t0, exec_out)
        self._emit_adoption_metrics(exec_out, contract, run_id, was_empty_handoff)

        trace_path = os.path.join(self.traces_dir, "%s.json" % run_id)
        _atomic_save_trace_json(exec_out["memory"], trace_path)
        if self.artifact_store is not None and hasattr(self.artifact_store, "flush"):
            self.artifact_store.flush()
        warm_handle = None
        if retain_warm_handle:
            warm_handle = {
                "agent": exec_out.get("agent"),
                "memory": exec_out.get("memory"),
                "contract": contract,
                "runtime_ctx": exec_out.get("runtime_ctx"),
                "mutated_paths": exec_out["mutated_paths"],
                "contracts_written": exec_out["contracts_written"],
                "llm": llm,
                "model_spec": model_spec,
                "cwd": target_cwd,
                "run_id": run_id,
                "parent_run_id": parent_run_id,
                "role": role,
                "hop": child_hop,
                "trace_path": trace_path,
                "tool_names": exec_out["tool_names"],
            }
        else:
            # Drop the ephemeral MEMORY reference immediately so RAM is garbage-collected.
            del exec_out["memory"]

        post_tree_hash = snapshot_tree(target_cwd) if child_mutating else pre_tree_hash
        verdict = exec_out["verdict"]
        quarantined = wrap_quarantined_verdict(role, contract["task_id"], run_id, verdict)

        run_record = {
            "ok": verdict["status"] in ("completed", "passed"),
            "run_id": run_id,
            "parent_run_id": parent_run_id,
            "task_id": contract["task_id"],
            "role": role,
            "hop": child_hop,
            "contract": contract,
            "verdict": verdict,
            "prose_reply": exec_out.get("prose_reply") or verdict.get("summary") or "",
            "quarantined_text": quarantined,
            "mutated_paths": exec_out["mutated_paths"],
            "contracts_written": exec_out["contracts_written"],
            "file_snapshots": exec_out.get("file_snapshots") or {},
            "pre_tree_hash": pre_tree_hash,
            "post_tree_hash": post_tree_hash,
            "trace_path": trace_path,
            "stats": exec_out["stats"],
            "tool_names": exec_out["tool_names"],
            "lease_denied_paths": exec_out.get("lease_denied_paths") or [],
        }
        if warm_handle is not None:
            run_record["_warm_handle"] = warm_handle

        with self._lock:
            self.completed_runs.append(run_record)
        if self.work_graph is not None:
            self.work_graph.record_specialist_run(run_record)

        self._emit({
            "type": "hotfix_delegation_node",
            "phase": "finished",
            "run_id": run_id,
            "parent_run_id": parent_run_id,
            "task_id": contract["task_id"],
            "role": role,
            "hop": child_hop,
            "verdict": verdict,
            "trace_path": trace_path,
            "stats": exec_out["stats"],
        })
        self._emit({
            "type": "hotfix_subagent_end",
            "run_id": run_id,
            "parent_run_id": parent_run_id,
            "task_id": contract["task_id"],
            "role": role,
            "hop": child_hop,
            "status": verdict["status"],
            "summary": verdict["summary"],
        })
        if role == "verifier":
            self._emit({
                "type": "hotfix_verifier_gate",
                "task_id": contract["task_id"],
                "verifier_run_id": run_id,
                "status": verdict["status"],
                "defects": verdict.get("uncertainties") or [],
                "evidence": verdict.get("evidence") or [],
            })
        return run_record

    def _emit_adoption_metrics(self, exec_out, contract, run_id, was_empty_handoff):
        """Emit ``hotfix_adoption_metrics`` for one finished specialist (V7c Measurement).

        The agent supplies its own counters (``MMUAgent.adoption_metrics``); the gateway adds
        what only it knows: the run id, the task id, and whether the first handoff was empty.
        Certification aggregates these events per model from the trial event logs.
        """
        agent_obj = exec_out.get("agent")
        collect = getattr(agent_obj, "adoption_metrics", None)
        if not callable(collect):
            return
        metrics = dict(collect())
        metrics.update({
            "type": "hotfix_adoption_metrics",
            "run_id": run_id,
            "task_id": contract["task_id"],
            "empty_handoff": bool(was_empty_handoff),
        })
        self._emit(metrics)

    def _reask_empty_handoff(self, exec_out, contract, llm, model_spec, target_cwd, run_id, deadline_monotonic, token_limit):
        """Give an empty scout handoff one cheap warm re-ask and return the improved ``exec_out``.

        The scout's clean-room memory is still warm (KV-cached prefix), so asking it to write
        the map from what it already read costs one or two short turns, far less than the
        builder repeating the whole localization (V7A: builders re-searched on 19 of 22
        scouted tasks, and 5 of 22 handoffs were empty). The re-ask happens at most once
        and inside the scout's own stage deadline. Its stats are folded into the original
        run's stats so accounting stays per run. ``hotfix_handoff_reask`` records whether
        the second answer carried a usable map.
        """
        if exec_out.get("agent") is None or exec_out.get("memory") is None:
            return exec_out
        reask_prompt = (
            "Your handoff was empty: no spans, no evidence pointers, and no usable summary. "
            "Do not search again. From what you have ALREADY read, return the structured JSON "
            "map now: up to 8 tagged spans (path, lines as start-end, tag, reason), evidence "
            "pointers as path:start-end, and test_command if you know it. If you found nothing, "
            "say exactly which folders you ruled out and why."
        )
        extra_iters = int(self.config.get("handoff_reask_max_iterations", 2) or 2)
        reask_out = continue_warm_specialist_loop(
            agent=exec_out["agent"],
            memory=exec_out["memory"],
            contract=contract,
            repair_prompt=reask_prompt,
            llm=llm,
            model_spec=model_spec,
            mutated_paths=exec_out["mutated_paths"],
            contracts_written=exec_out["contracts_written"],
            artifact_store=self.artifact_store,
            cwd=target_cwd,
            config=self.config,
            max_extra_iters=extra_iters,
            calibrator=self.calibrator,
            stage_deadline_monotonic=deadline_monotonic,
            stage_token_limit=token_limit,
        )
        merged = dict(exec_out)
        merged_stats = dict(exec_out.get("stats") or {})
        for key, value in (reask_out.get("stats") or {}).items():
            if key == "peak_tokens":
                merged_stats[key] = max(int(merged_stats.get(key) or 0), int(value or 0))
            elif isinstance(value, (int, float)):
                merged_stats[key] = (merged_stats.get(key) or 0) + value
        merged["stats"] = merged_stats
        merged["verdict"] = reask_out["verdict"]
        merged["prose_reply"] = reask_out.get("prose_reply") or exec_out.get("prose_reply")
        merged["memory"] = reask_out.get("memory") or exec_out["memory"]
        self._emit({
            "type": "hotfix_handoff_reask",
            "run_id": run_id,
            "task_id": contract["task_id"],
            "role": contract["role"],
            "recovered": not handoff_is_empty(contract["role"], reask_out["verdict"]),
        })
        return merged

    def continue_warm_specialist(self, warm_handle, repair_prompt, max_extra_iters=6, deadline_monotonic=None, token_limit=None, stage=None):
        """Continue a retained warm specialist in-place inside its KV-cached prefix."""
        if not isinstance(warm_handle, dict) or warm_handle.get("agent") is None or warm_handle.get("memory") is None:
            return None

        agent = warm_handle["agent"]
        memory = warm_handle["memory"]
        contract = warm_handle["contract"]
        target_cwd = warm_handle["cwd"]
        role = warm_handle["role"]
        child_hop = warm_handle["hop"]
        run_id = "%s_warm_repair" % warm_handle["run_id"]
        pre_tree_hash = snapshot_tree(target_cwd)

        stage_t0 = self._stage_start(stage, role, run_id, deadline_monotonic)
        exec_out = continue_warm_specialist_loop(
            agent=agent,
            memory=memory,
            contract=contract,
            repair_prompt=repair_prompt,
            llm=warm_handle["llm"],
            model_spec=warm_handle["model_spec"],
            mutated_paths=warm_handle["mutated_paths"],
            contracts_written=warm_handle["contracts_written"],
            artifact_store=self.artifact_store,
            cwd=target_cwd,
            config=self.config,
            max_extra_iters=max_extra_iters,
            calibrator=self.calibrator,
            stage_deadline_monotonic=deadline_monotonic,
            stage_token_limit=token_limit,
        )
        self._stage_end(stage, role, run_id, deadline_monotonic, stage_t0, exec_out)

        trace_path = warm_handle.get("trace_path") or os.path.join(self.traces_dir, "%s.json" % run_id)
        _atomic_save_trace_json(exec_out["memory"], trace_path)
        if self.artifact_store is not None and hasattr(self.artifact_store, "flush"):
            self.artifact_store.flush()

        post_tree_hash = snapshot_tree(target_cwd)
        verdict = exec_out["verdict"]
        quarantined = wrap_quarantined_verdict(role, contract["task_id"], run_id, verdict)

        run_record = {
            "ok": verdict["status"] in ("completed", "passed"),
            "run_id": run_id,
            "parent_run_id": warm_handle.get("run_id"),
            "task_id": contract["task_id"],
            "role": role,
            "hop": child_hop,
            "contract": contract,
            "verdict": verdict,
            "prose_reply": exec_out.get("prose_reply") or verdict.get("summary") or "",
            "quarantined_text": quarantined,
            "mutated_paths": exec_out["mutated_paths"],
            "contracts_written": exec_out["contracts_written"],
            "file_snapshots": {},
            "pre_tree_hash": pre_tree_hash,
            "post_tree_hash": post_tree_hash,
            "trace_path": trace_path,
            "stats": exec_out["stats"],
            "tool_names": warm_handle.get("tool_names") or [],
            "warm_continuation": True,
        }
        with self._lock:
            self.completed_runs.append(run_record)
        if self.work_graph is not None:
            self.work_graph.record_specialist_run(run_record)
        return run_record

    def dispatch_contracts(
        self,
        raw_contracts,
        parent_hop=0,
        parent_role="strategist",
        parent_task_id="root",
        parent_allowed_paths=None,
        parent_run_id=None,
        concurrency="auto",
        ancestor_keys=None,
    ):
        """Dispatch one or multiple Specialist contracts using ``thoughtflow.DELEGATE`` for Mode A fan-out."""
        contracts = list(raw_contracts or [])
        if not contracts:
            return []

        seen_batch_keys = set()
        deduped = []
        outcomes_by_idx = {}
        cur_tree = snapshot_tree(self.cwd)

        for idx, raw in enumerate(contracts):
            role = str((raw or {}).get("role") or "").lower()
            obj = str((raw or {}).get("objective") or "")
            b_key = compute_idempotency_key(parent_task_id, role, obj, cur_tree)
            if b_key in seen_batch_keys:
                outcomes_by_idx[idx] = self._rejected_envelope(
                    raw,
                    parent_hop + 1,
                    "Duplicate sibling specialist contract suppressed within same dispatch batch.",
                )
            else:
                seen_batch_keys.add(b_key)
                deduped.append((idx, raw))

        if not deduped:
            return [outcomes_by_idx[i] for i in range(len(contracts))]

        all_builders = all(
            str((item or {}).get("role") or "").lower() == "builder"
            for _, item in deduped
        )
        if len(deduped) > 1 and all_builders and self.worktree_manager is not None:
            explicit_wt = concurrency == "worktree_parallel"
            auto_wt = (
                concurrency in ("auto", "parallel")
                and bool(self.config.get("parallel_write_worktrees", True))
                and git_root(self.cwd) is not None
                and paths_are_strictly_disjoint([(item or {}).get("allowed_paths") for _, item in deduped])[0]
            )
            if explicit_wt or auto_wt:
                wt_outcomes = self.worktree_manager.run_parallel_builders(
                    gateway=self,
                    raw_contracts=[item for _, item in deduped],
                    run_post_merge_verifier=False if parent_hop > 0 else (concurrency == "worktree_parallel"),
                    parent_hop=parent_hop,
                    parent_role=parent_role,
                    parent_task_id=parent_task_id,
                    parent_allowed_paths=parent_allowed_paths,
                    parent_run_id=parent_run_id,
                    ancestor_keys=ancestor_keys,
                )
                if len(wt_outcomes) < len(deduped):
                    # Rejection envelope applies across the batch.
                    rej = wt_outcomes[0] if wt_outcomes else self._rejected_envelope(deduped[0][1], parent_hop + 1, "Worktree dispatch failed.")
                    for idx, _ in deduped:
                        outcomes_by_idx[idx] = rej
                else:
                    for pos, (idx, _) in enumerate(deduped):
                        outcomes_by_idx[idx] = wt_outcomes[pos]
                    extra = wt_outcomes[len(deduped):]
                    if extra:
                        last_idx = deduped[-1][0]
                        combined = dict(outcomes_by_idx[last_idx])
                        combined["quarantined_text"] = "\n\n".join(
                            [combined["quarantined_text"]] + [e["quarantined_text"] for e in extra]
                        )
                        outcomes_by_idx[last_idx] = combined
                return [outcomes_by_idx[i] for i in range(len(contracts))]

        all_readonly = all(
            not self.agent_registry.is_mutating(str((item or {}).get("role") or "").lower())
            and self.agent_registry.delegation_authority(str((item or {}).get("role") or "").lower()) != "tactical_mutating"
            for _, item in deduped
        )
        run_parallel = (
            len(deduped) > 1
            and all_readonly
            and concurrency in ("auto", "parallel")
        )

        if run_parallel:
            # Mode A: Parallel Read Fan-Out via ThoughtFlow DELEGATE.dispatch_many.
            workers = max(1, int(self.config.get("parallel_read_max_workers") or 4))
            agent_fns = {}
            assignments = []
            local_results = {}

            for idx, raw in deduped:
                slot_name = "slot_%d" % idx

                def _make_runner(slot_idx, contract_payload):
                    def _runner(mem):
                        res = self.run_ephemeral_specialist(
                            contract_payload,
                            parent_hop=parent_hop,
                            parent_role=parent_role,
                            parent_task_id=parent_task_id,
                            parent_allowed_paths=parent_allowed_paths,
                            parent_run_id=parent_run_id,
                            ancestor_keys=ancestor_keys,
                        )
                        local_results[slot_idx] = res
                        mem.set_var("%s_result" % slot_name, res["verdict"]["summary"])
                        return mem
                    return _runner

                agent_fns[slot_name] = _make_runner(idx, raw)
                assignments.append({"agent": slot_name, "task": str((raw or {}).get("objective") or "")})

            from thoughtflow import MEMORY
            coordinator = DELEGATE(agents=agent_fns, name="mode_a_fanout")
            coordinator.dispatch_many(MEMORY(), assignments, parallel=True, max_workers=workers)
            for idx, _ in deduped:
                outcomes_by_idx[idx] = local_results[idx]
        else:
            # Sequential execution (mandatory default for mutating specialists in Mode B).
            for idx, raw in deduped:
                outcomes_by_idx[idx] = self.run_ephemeral_specialist(
                    raw,
                    parent_hop=parent_hop,
                    parent_role=parent_role,
                    parent_task_id=parent_task_id,
                    parent_allowed_paths=parent_allowed_paths,
                    parent_run_id=parent_run_id,
                    ancestor_keys=ancestor_keys,
                )

        return [outcomes_by_idx[i] for i in range(len(contracts))]

    def _rejected_envelope(self, raw_contract, hop, reason):
        """Return a structured ``blocked`` envelope when admission policy rejects a contract."""
        role = str((raw_contract or {}).get("role") or "unknown")
        task_id = str((raw_contract or {}).get("task_id") or "rejected")
        verdict = {
            "status": "blocked",
            "summary": "Admission Gateway rejected dispatch: %s" % reason,
            "artifacts_written": [],
            "evidence": [],
            "locked_micro_decisions": [],
            "uncertainties": [reason],
            "recommended_next": "Adjust role, hop depth, or allowed_paths and retry.",
        }
        return {
            "ok": False,
            "run_id": "rejected",
            "parent_run_id": None,
            "task_id": task_id,
            "role": role,
            "hop": hop,
            "contract": raw_contract if isinstance(raw_contract, dict) else {},
            "verdict": verdict,
            "quarantined_text": wrap_quarantined_verdict(role, task_id, "rejected", verdict),
            "mutated_paths": [],
            "contracts_written": [],
            "pre_tree_hash": None,
            "post_tree_hash": None,
            "trace_path": None,
            "stats": {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "peak_tokens": 0, "cost_usd": 0.0},
            "tool_names": [],
        }

    def _stage_start(self, stage, role, run_id, deadline_monotonic):
        """Emit ``tfc_stage_start`` for a named V4a stage and return its monotonic start time."""
        t0 = time.monotonic()
        if stage:
            self._emit({
                "type": "hotfix_stage_start",
                "stage": stage,
                "role": role,
                "run_id": run_id,
                "deadline_in_s": round(deadline_monotonic - t0, 2) if deadline_monotonic is not None else None,
            })
        return t0

    def _stage_end(self, stage, role, run_id, deadline_monotonic, stage_t0, exec_out):
        """Emit ``tfc_stage_end`` with seconds used, deadline overrun, and verdict status.

        ``green_after_last_edit`` is True when the specialist edited files and a passing
        executable check followed its last edit, False when it edited without one, and
        None when it edited nothing. It reads the agent's step counters directly rather
        than ``needs_green_closure``, so the Phase 3 gate stays measurable even in runs
        where ``require_green_closure`` is switched off.
        """
        if not stage:
            return
        t1 = time.monotonic()
        verdict = (exec_out or {}).get("verdict") or {}
        agent = (exec_out or {}).get("agent")
        green_after_last_edit = None
        if agent is not None and getattr(agent, "mutated_files", None):
            green_after_last_edit = agent.last_edit_step <= agent.last_test_exec_step
        self._emit({
            "type": "hotfix_stage_end",
            "stage": stage,
            "role": role,
            "run_id": run_id,
            "seconds_used": round(t1 - stage_t0, 2),
            "overrun_s": round(t1 - deadline_monotonic, 2) if deadline_monotonic is not None else None,
            "status": verdict.get("status"),
            "mutated_paths": len((exec_out or {}).get("mutated_paths") or []),
            "green_after_last_edit": green_after_last_edit,
        })

    def _emit(self, payload):
        """Forward redacted lifecycle events when an emitter is attached."""
        if not callable(self.emit_event):
            return
        clean = redact_object(payload)
        typ = clean.get("type")
        if isinstance(typ, str) and typ.startswith("hotfix_"):
            tagged = dict(clean)
            tagged["_mirrored_legacy"] = True
            self.emit_event(tagged)
            legacy = dict(clean)
            legacy["type"] = "tfc_" + typ[len("hotfix_") :]
            legacy["_legacy_alias"] = True
            self.emit_event(legacy)
        else:
            self.emit_event(clean)
