"""3-Hop Specialist Admission Gateway, cycle suppression, trace persistence, and fan-out."""

import hashlib
import json
import os
import tempfile
import threading
import time

from thoughtflow import DELEGATE, TOOL

from hotfix_harness.config import project_tfc_dir
from hotfix_harness.graph.undo import snapshot_tree
from hotfix_harness.roles.contracts import (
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
    "architect": ("scout", "researcher"),
    "builder": ("scout", "debugger"),
    "debugger": ("scout", "researcher"),
    "verifier": (),
}

MUTATING_ROLES = frozenset({"builder", "debugger"})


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

        tfc_dir = project_tfc_dir(self.cwd)
        self.traces_dir = os.path.join(tfc_dir, "traces", self.session_id)
        self.epochs_dir = os.path.join(tfc_dir, "epochs", self.session_id)
        os.makedirs(self.traces_dir, exist_ok=True)
        os.makedirs(self.epochs_dir, exist_ok=True)

        self._lock = threading.Lock()
        self._run_seq = 0
        self.completed_runs = []

    def _next_run_id(self, role, hop):
        """Allocate a monotonic run identifier such as ``r003_h1_scout``."""
        with self._lock:
            self._run_seq += 1
            return "r%03d_h%d_%s" % (self._run_seq, hop, role)

    def make_subdelegate_tool(self, current_hop, current_role, current_task_id, current_allowed_paths, current_run_id, active_keys):
        """Return a scoped ``delegate_task`` ``TOOL`` for ``current_hop``, or ``None`` at leaf hops."""
        max_hops = int(self.config.get("max_delegation_hops") or 3)
        allowed_children = list(self.agent_registry.allowed_subdelegations(current_role))
        if current_hop >= max_hops or not allowed_children:
            return None
        if current_hop + 1 == max_hops and current_role != "strategist":
            # Hop 3 leaf helpers are restricted to read-only leaf scouts per doc 03 section 3.3.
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

        return TOOL(
            name="delegate_task",
            description=(
                "Sub-delegate bounded helper contracts to permitted child specialists (%s) at Hop %d."
                % (", ".join(allowed_children), current_hop + 1)
            ),
            parameters={
                "type": "object",
                "properties": {
                    "assignments": {
                        "type": "array",
                        "description": "List of 7-part task contracts for child specialists.",
                        "items": {"type": "object"},
                    },
                    "concurrency": {
                        "type": "string",
                        "enum": ["auto", "sequential", "parallel"],
                    },
                },
                "required": ["assignments"],
            },
            fn=_sub_delegate,
        )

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
        stage=None,
    ):
        """Admit, execute in a fresh ``MEMORY()``, trace-persist, and garbage-collect one Specialist.

        V4a Slice A parameters:
          - ``deadline_monotonic``: absolute stage deadline for this specialist (bound onto
            its ``MMUAgent`` and LLM). ``None`` keeps V3c trial-only pacing.
          - ``stage``: stage name (``"build"``, ``"verify"``, ``"repair"``...). When given, the
            gateway emits ``tfc_stage_start`` / ``tfc_stage_end`` around the run.
        """
        max_hops = int(self.config.get("max_delegation_hops") or 3)
        child_hop = int(parent_hop) + 1
        if child_hop > max_hops:
            return self._rejected_envelope(
                raw_contract,
                child_hop,
                "Max delegation hops exceeded (%d > %d)." % (child_hop, max_hops),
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
        # Allow dormant specialists (e.g. evolver) only when strategist explicitly invokes them.
        is_dormant_explicit = bool(agent_spec and agent_spec.get("dormant") and parent_role == "strategist")
        if role not in allowed_for_parent and not is_dormant_explicit:
            return self._rejected_envelope(
                contract,
                child_hop,
                "Role %r is not permitted to spawn %r (allowed: %s)."
                % (parent_role, role, ", ".join(allowed_for_parent) or "none"),
            )

        # Structural Invariant 1: No mutating escalation downward from a read-only parent.
        parent_mutating = parent_role in mut_roles
        child_mutating = role in mut_roles
        if parent_hop > 0 and not parent_mutating and child_mutating:
            return self._rejected_envelope(
                contract,
                child_hop,
                "Privilege escalation denied: read-only parent %r cannot spawn mutating %r."
                % (parent_role, role),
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
            mcp_servers=self.mcp_servers if role == "researcher" else None,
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
        )
        self._stage_end(stage, role, run_id, deadline_monotonic, stage_t0, exec_out)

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

    def continue_warm_specialist(self, warm_handle, repair_prompt, max_extra_iters=6, deadline_monotonic=None, stage=None):
        """Continue a retained warm specialist in-place inside its KV-cached prefix.

        Used by ``StrategistSession`` to repair Tier-1 deterministic check failures (and, in
        V4a, failed verifier verdicts) inside the builder's existing ``MEMORY`` before ever
        escalating to a cold debugger. ``deadline_monotonic`` and ``stage`` behave as in
        ``run_ephemeral_specialist``.
        """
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

        all_readonly = all(
            str((item or {}).get("role") or "").lower() not in MUTATING_ROLES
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
