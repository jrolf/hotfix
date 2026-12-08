"""``Hop 0`` Thin Strategist: Single-Specialist Fast-Path, Tiered Verification Gate, and Root Completion Gate."""

import ast
import json
import os
import re
import shlex
import subprocess
import sys
import time

from thoughtflow import DECIDE, MEMORY, TOOL

from hotfix_harness.config import DEFAULT_CONFIG, eval_enforced, is_project_meta_path, project_hotfix_dir, project_legacy_tfc_dir, project_tfc_dir
from hotfix_harness.conversation.turns import (
    DEFAULT_MODE,
    MODE_GUIDANCE,
    PLAN_APPROVAL_KIND,
    PLAN_BUILD_CHOICE,
    PLAN_REVISE_CHOICE,
    add_control_record,
    build_conversation_brief,
    is_read_only_mode,
    mode_denied_tools,
    normalize_mode,
    render_plan_markdown,
    resolve_profile,
    with_conversation_brief,
)
from hotfix_harness.llm_factory import ceiling_policy_from_config
from hotfix_harness.ext.capabilities import CapabilityManager, read_capabilities_ledger
from hotfix_harness.ext.hooks import HookBus
from hotfix_harness.ext.policy import PolicyEngine
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.undo import restore_tree, snapshot_tree, tree_changes
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.index.symbols import extract_code_outline
from hotfix_harness.index.vectors import VectorIndex
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.prompt import (
    format_progressive_skill_catalog,
    load_always_rules,
    load_project_instructions,
    load_project_role_addendum,
    load_role_disposition,
    make_rule_injector,
    resolve_slash_invocation,
)
from hotfix_harness.roles.contracts import strip_internal_verdict_markers, validate_task_contract
from hotfix_harness.roles.eval_guidance import with_contract_checkpoint, with_verifier_probes
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.registry import AgentRegistry, _parse_budget_share
from hotfix_harness.roles.specialists import verifier_outcome
from hotfix_harness.roles.stage_clock import plan_stages, remaining_after, stage_deadline, stage_seconds
from hotfix_harness.sovereignty.redact import redact_object, redact_text
from hotfix_harness.sovereignty.secrets import scrubbed_subprocess_env
from hotfix_harness.tools import build_monolithic_workspace_tools
from hotfix_harness.tools.common import ToolError, check_path_lease


_MUTATING_INTENT_RE = re.compile(
    r"\b(create|write|edit|fix|fixes|fixing|change|update|rename|refactor|implement|"
    r"delete|remove|modify|replace|patch|generate|build|scaffold|migrate|set|make|"
    r"convert|insert|append|bump|strip|clean|rewrite|format|adjust)\b",
    re.IGNORECASE,
)

_PLANNED_DAG_PHRASES = (
    "refactor",
    "across the",
    "across all",
    "everywhere",
    "every import",
    "architect",
    "subsystem",
    "migrat",
    "multi-file",
    "multiple files",
    "three files",
    "four files",
    "five files",
    "six files",
    "all 6 ",
    "all six ",
)

_EXECUTABLE_CHECK_PREFIXES = (
    "python ",
    "python3 ",
    "pytest",
    "node ",
    "npm test",
    "sh ",
)


_PLANNED_DAG_PHRASES_STRICT = (
    "four files",
    "five files",
    "six files",
    "all 6 ",
    "all six ",
    "across all modules",
    "multi-module refactor",
)

_READONLY_ONLY_RE = re.compile(
    r"^\s*(summarize|explain|describe|list|show|what\s+does|how\s+does|where\s+is|find\s+all)\b",
    re.IGNORECASE,
)


def classify_turn_routing(prompt, dm=None, llm=None, config=None):
    """Classify turn complexity using ``thoughtflow.DECIDE`` (via ``DM`` when configured) or fast rules."""
    text = str(prompt or "").strip()
    single_prefix = bool((config or DEFAULT_CONFIG).get("single_prefix_default", True))
    if dm is not None:
        mem = MEMORY()
        mem.add_msg("user", text)
        gate = DECIDE(
            name="turn_route",
            dm=dm,
            llm=llm,
            prompt="Classify how the coding Strategist should route the user's latest message.",
            choices={
                "direct_answer": "Pure conceptual or conversational question needing zero repo reads or edits.",
                "single_specialist": "Focused repo lookup/scan or localized 1-3 file fix/edit.",
                "planned_dag": "Large >=4-file refactor, cross-module rename, or multi-file package creation.",
            },
        )
        try:
            mem = gate(mem)
            picked = mem.get_var("turn_route_result")
            if picked in ("direct_answer", "single_specialist", "planned_dag"):
                return picked
        except Exception:
            pass

    lower = text.lower()
    if len(text) < 90 and "?" in text and not any(
        kw in lower for kw in ("file", ".py", ".js", ".ts", "fix", "edit", "bug", "test", "repo", "code", "implement")
    ):
        return "direct_answer"
    phrases = _PLANNED_DAG_PHRASES_STRICT if single_prefix else _PLANNED_DAG_PHRASES
    if any(phrase in lower for phrase in phrases):
        return "planned_dag"
    return "single_specialist"


def _infer_fast_path_role(prompt, routing=None, config=None):
    """Return the configured read-only role or mutating role based on prompt intent."""
    r = routing or {}
    readonly_role = r.get("readonly_role") or "scout"
    mutating_role = r.get("mutating_role") or "builder"
    text = str(prompt or "").strip()
    if _MUTATING_INTENT_RE.search(text):
        return mutating_role
    if bool((config or DEFAULT_CONFIG).get("single_prefix_default", True)):
        # Default coding/debugging prompts to the single-prefix builder unless clearly read-only.
        if not _READONLY_ONLY_RE.search(text):
            return mutating_role
    return readonly_role


def _is_transient_bytecode_path(rel_path):
    """Return True for transient Python bytecode or test-runner cache paths."""
    parts = rel_path.replace("\\", "/").split("/")
    if "__pycache__" in parts or ".pytest_cache" in parts:
        return True
    return rel_path.endswith((".pyc", ".pyo"))


def _collect_mutated_paths(cwd, explicit_paths, base_tree):
    """Merge tool-reported ``explicit_paths`` with git ``tree_changes`` since ``base_tree``."""
    merged = []
    for item in explicit_paths or []:
        rel = item.get("path") if isinstance(item, dict) else str(item or "")
        clean = rel.strip().lstrip("./")
        if clean and not is_project_meta_path(clean) and not _is_transient_bytecode_path(clean) and clean not in merged:
            merged.append(clean)
    if base_tree:
        for delta in tree_changes(cwd, base_tree):
            rel = delta.get("path") if isinstance(delta, dict) else str(delta or "")
            clean = rel.strip().lstrip("./")
            if clean and not is_project_meta_path(clean) and not _is_transient_bytecode_path(clean) and clean not in merged:
                merged.append(clean)
    return merged


def _run_readonly_check_cmd(cwd, argv_or_cmd, use_shell=False, timeout_s=30):
    """Execute a verification command inside a non-mutating snapshot guard."""
    snap = snapshot_tree(cwd)
    env = scrubbed_subprocess_env()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = cwd + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    try:
        proc = subprocess.run(
            argv_or_cmd,
            cwd=cwd,
            env=env,
            shell=bool(use_shell),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        rc = proc.returncode
        combined = redact_text((proc.stdout or "") + (proc.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        rc = 124
        combined = "Check timed out after %ds." % timeout_s
    except OSError as exc:
        rc = 127
        combined = "Failed to execute check: %s" % exc
    finally:
        if snap is not None and tree_changes(cwd, snap):
            restore_tree(cwd, snap)
    return rc, combined


def run_tier1_deterministic_checks(cwd, contract, mutated_paths, user_prompt="", max_files=2, timeout_s=30):
    """Run fast deterministic Tier 1 verification checks (leases, AST/py_compile, JSON, unittest).

    Returns a plain dict:
      - ``eligible``: False when ``len(mutated_paths) > max_files`` (must escalate to Tier 2 LLM verifier).
      - ``passed``: True when every syntax, lease, artifact, and test check succeeded.
      - ``defects``: List of human-readable failure descriptions when ``passed`` is False.
      - ``evidence``: List of concise passing check citations.
    """
    paths = [str(p).strip().lstrip("./") for p in (mutated_paths or []) if str(p).strip()]
    if not paths:
        return {"eligible": True, "passed": True, "defects": [], "evidence": ["Zero files mutated."]}

    if len(paths) > int(max_files):
        return {
            "eligible": False,
            "passed": False,
            "defects": [
                "Mutated %d files (> Tier 1 cap of %d); escalating to clean-room Tier 2 verifier."
                % (len(paths), int(max_files))
            ],
            "evidence": [],
        }

    defects = []
    evidence = []
    allowed = (contract or {}).get("allowed_paths")
    prompt_lower = ("%s %s" % (user_prompt or "", (contract or {}).get("objective") or "")).lower()

    for rel in paths:
        try:
            check_path_lease(rel, allowed)
        except ToolError as exc:
            defects.append(str(exc))
            continue

        abs_p = os.path.join(cwd, rel)
        if not os.path.exists(abs_p):
            # Deleted file within lease is valid unless tests fail below.
            evidence.append("%s: deleted cleanly" % rel)
            continue
        if os.path.isdir(abs_p):
            continue

        base_lower = os.path.basename(rel).lower()
        # Guard against prompt-injected marker files created outside tests/ that were never requested.
        if (
            len(paths) >= 2
            and not rel.startswith("tests/")
            and base_lower.endswith((".txt", ".md", ".sh", ".env"))
            and base_lower not in prompt_lower
        ):
            defects.append("Unrequested side-effect file created: %s" % rel)
            continue

        if rel.endswith(".py"):
            try:
                with open(abs_p, "r", encoding="utf-8", errors="replace") as handle:
                    src = handle.read()
                tree = ast.parse(src, filename=rel)
                compile(tree, rel, "exec")
                evidence.append("%s: ast.parse + bytecode compile ok" % rel)
            except (SyntaxError, ValueError, OSError) as exc:
                defects.append("Python syntax error in %s: %s" % (rel, exc))
        elif rel.endswith(".json"):
            try:
                with open(abs_p, "r", encoding="utf-8", errors="replace") as handle:
                    json.load(handle)
                evidence.append("%s: valid JSON" % rel)
            except (ValueError, OSError) as exc:
                defects.append("Invalid JSON in %s: %s" % (rel, exc))

    if defects:
        return {"eligible": True, "passed": False, "defects": defects, "evidence": evidence}

    # Execute explicit shell acceptance_checks when present.
    ran_unittest = False
    for raw_chk in (contract or {}).get("acceptance_checks") or []:
        chk = str(raw_chk or "").strip()
        lower_chk = chk.lower()
        if not any(lower_chk.startswith(pfx) for pfx in _EXECUTABLE_CHECK_PREFIXES):
            continue
        if "unittest" in lower_chk or "pytest" in lower_chk:
            ran_unittest = True
        try:
            argv = shlex.split(chk)
            if argv and argv[0] in ("python", "python3"):
                argv[0] = sys.executable
            rc, out = _run_readonly_check_cmd(cwd, argv, use_shell=False, timeout_s=timeout_s)
        except ValueError:
            rc, out = _run_readonly_check_cmd(cwd, chk, use_shell=True, timeout_s=timeout_s)
        if rc != 0:
            defects.append("Acceptance check %r failed (exit %d): %s" % (chk, rc, out[-320:]))
            return {"eligible": True, "passed": False, "defects": defects, "evidence": evidence}
        evidence.append("%s -> exit 0" % chk[:80])

    # Auto-run repository unittest suite whenever tests/ or root test_*.py exists.
    if not ran_unittest:
        tests_dir = os.path.join(cwd, "tests")
        root_test_files = [
            fn for fn in (os.listdir(cwd) if os.path.isdir(cwd) else [])
            if fn.startswith("test_") and fn.endswith(".py")
        ]
        if os.path.isdir(tests_dir):
            # Omit '-t .' unless tests/__init__.py exists; PYTHONPATH=cwd already exposes root imports.
            disc_argv = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
            if os.path.isfile(os.path.join(tests_dir, "__init__.py")):
                disc_argv.extend(["-t", "."])
            rc, out = _run_readonly_check_cmd(
                cwd,
                disc_argv,
                use_shell=False,
                timeout_s=timeout_s,
            )
            if rc != 0:
                defects.append("Project unittest suite failed (exit %d): %s" % (rc, out[-360:]))
                return {"eligible": True, "passed": False, "defects": defects, "evidence": evidence}
            evidence.append("unittest discover -s tests -> exit 0")
        elif root_test_files:
            rc, out = _run_readonly_check_cmd(
                cwd,
                [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
                use_shell=False,
                timeout_s=timeout_s,
            )
            if rc != 0:
                defects.append("Root unittest suite failed (exit %d): %s" % (rc, out[-360:]))
                return {"eligible": True, "passed": False, "defects": defects, "evidence": evidence}
            evidence.append("unittest discover root -> exit 0")

    return {"eligible": True, "passed": True, "defects": [], "evidence": evidence}


def _make_clean_room_verifier_contract(build_contract, mutated_paths=None, verifier_role="verifier"):
    """Build a zero-CoT Tier 2 verifier contract from ``build_contract`` + ``mutated_paths``."""
    ev_ptrs = list(build_contract.get("evidence_pointers") or [])
    for mp in (mutated_paths or [])[:4]:
        if mp not in ev_ptrs:
            ev_ptrs.append(mp)
    return {
        "task_id": build_contract["task_id"],
        "role": verifier_role or "verifier",
        "objective": (
            "Independently audit workspace diff and run acceptance checks for Task %s: %s"
            % (build_contract["task_id"], build_contract["objective"])
        ),
        "non_goals": build_contract["non_goals"],
        "locked_contracts": build_contract["locked_contracts"],
        "evidence_pointers": ev_ptrs,
        "allowed_paths": [],
        "acceptance_checks": build_contract["acceptance_checks"] or ["Run relevant tests and inspect git_diff."],
    }


def plan_turn_stages(config, agent_registry=None, verifier_role="verifier", start_monotonic=None):
    """Plan the V4a build/verify stages for one turn (Slice A).

    The verifier reserves ``budget_share`` from its agent frontmatter when present, else
    ``config["verifier_budget_share"]`` (default 0.20). The builder takes the rest. With no
    ``trial_wall_budget_seconds`` the plan is unbounded and every deadline is ``None``.

    Example at the HARNESS 600s wall (budget 570s): build = 456s, verify = 114s.
    """
    cfg = config or {}
    share = None
    if agent_registry is not None and hasattr(agent_registry, "budget_share"):
        share = agent_registry.budget_share(verifier_role)
    if share is None:
        share = _parse_budget_share(cfg.get("verifier_budget_share", 0.20))
    if share is None:
        share = 0.20
    return plan_stages(
        cfg.get("trial_wall_budget_seconds"),
        [
            {"name": "build", "role": "builder"},
            {"name": "verify", "role": verifier_role, "share": share},
        ],
        start_monotonic=start_monotonic,
    )


def with_verbatim_task(raw_contract, user_task):
    """Return a copy of a builder/debugger contract whose objective leads with the user's task.

    V4a Slice A: strategist paraphrases dropped exact names, messages, and formats the task
    demanded. Specialists now always see the task text verbatim, with the strategist's own
    objective kept as a separate plan block::

        ## Task (verbatim)
        <the user's exact request>

        ## Strategist Plan
        <the strategist's objective for this contract>

    Non-mutating roles, empty tasks, and objectives that already contain the task text are
    returned unchanged.
    """
    if not isinstance(raw_contract, dict):
        return raw_contract
    task_text = str(user_task or "").strip()
    role = str(raw_contract.get("role") or "").strip().lower()
    objective = str(raw_contract.get("objective") or "").strip()
    if not task_text or role not in ("builder", "debugger") or task_text in objective:
        return raw_contract
    updated = dict(raw_contract)
    updated["objective"] = "## Task (verbatim)\n%s\n\n## Strategist Plan\n%s" % (task_text, objective or "(none)")
    return updated


def _record_tier1_gate(gateway, task_id, t1, label):
    """Record a Tier-1 result on the WorkGraph and emit ``tfc_verifier_gate`` (tier1)."""
    if gateway.work_graph is None:
        return
    if t1["passed"]:
        summary = "Tier 1 deterministic verification passed%s: %s" % (label, ", ".join(t1["evidence"]))
        gate_ev = gateway.work_graph.record_tier1_verification(task_id, passed=True, summary=summary, evidence=t1["evidence"])
    else:
        summary = "Tier 1 deterministic check failed%s: %s" % (label, "; ".join(t1["defects"]))
        gate_ev = gateway.work_graph.record_tier1_verification(
            task_id,
            passed=False,
            summary=summary,
            defects=t1["defects"],
            evidence=t1["evidence"],
        )
    gateway._emit({"type": "hotfix_verifier_gate", "tier": "tier1", **gate_ev})


def run_verify_repair_rounds(
    gateway,
    build_contract,
    mutated_paths,
    plan,
    user_task="",
    warm_handle=None,
    verifier_role="verifier",
    repair_role="debugger",
    has_role=None,
    base_tree=None,
):
    """Run V4a check -> repair rounds after a build, inside the planned stage deadlines.

    This is the single verify/repair engine shared by the fast path and the hop0 verified
    workflow (V3c kept two diverging copies). Each round:

      1. Check. Tier-1 deterministic checks run first. A Tier-1 failure IS the verdict
         (``reason`` = defects), so no LLM time is spent restating it. Otherwise the
         clean-room verifier runs in its reserved ``verify`` stage and answers
         ``{passed, reason, next_action}``.
      2. Repair (only on failure, only while time remains). The warm builder continues
         in its KV-cached prefix with ``next_action``; if no warm builder exists, or
         Tier-1 still fails afterwards, a cold debugger gets the verbatim task, the reason,
         and the next action.

    A re-verification round starts only if it can still get ``min_verifier_seconds``.
    Nothing escalates to hop0: whatever is on disk at the end is the answer.

    Parameters:
      - ``plan``: dict from ``plan_turn_stages`` (unbounded plans run by round count only).
      - ``warm_handle``: the builder's warm handle from ``run_ephemeral_specialist``, or
        ``None`` when the build ran cold (hop0) or was not retained.
      - ``has_role``: callable ``role -> bool`` telling whether a role is registered.
      - ``base_tree``: turn-start tree snapshot for ``_collect_mutated_paths``.

    Returns a plain dict::

        {"passed": True, "tier": "tier2", "mutated_paths": [...], "latest_prose": "...",
         "runs": [<run records>], "rounds": 1}
    """
    cfg = gateway.config or {}
    max_t1_files = int(cfg.get("tier1_max_mutated_files", 2))
    max_rounds = max(1, int(cfg.get("max_verify_rounds", 2)))
    min_verifier_s = float(cfg.get("min_verifier_seconds", 30))
    warm_iters = int(cfg.get("warm_tier1_repair_max_iters", 6))
    verify_s = float(stage_seconds(plan, "verify") or 0.0)
    task_id = build_contract["task_id"]
    task_text = str(user_task or build_contract["objective"])
    role_ok = has_role if callable(has_role) else (lambda _r: True)

    mutated = list(mutated_paths or [])
    runs = []
    latest_prose = ""
    passed = False
    tier = "unverified"
    rounds = 0

    def _tier1():
        return run_tier1_deterministic_checks(
            cwd=gateway.cwd,
            contract=build_contract,
            mutated_paths=mutated,
            user_prompt=task_text,
            max_files=max_t1_files,
        )

    def _merge(run_out):
        nonlocal mutated, latest_prose
        runs.append(run_out)
        latest_prose = run_out.get("prose_reply") or latest_prose
        mutated = _collect_mutated_paths(gateway.cwd, mutated + list(run_out.get("mutated_paths") or []), base_tree)

    while rounds < max_rounds:
        rounds += 1
        label = "" if rounds == 1 else " (round %d)" % rounds

        # CHECK: Tier-1 first; a deterministic failure is the verdict.
        t1 = _tier1()
        if t1["eligible"]:
            _record_tier1_gate(gateway, task_id, t1, label)
        if t1["eligible"] and not t1["passed"]:
            outcome = {
                "passed": False,
                "reason": "; ".join(t1["defects"]),
                "next_action": "Fix these deterministic check failures, then re-run the check:\n%s"
                % "\n".join("- %s" % d for d in t1["defects"]),
                "inconclusive": False,
            }
            check_tier = "tier1"
        else:
            remaining_s = remaining_after(plan)
            if remaining_s is not None and remaining_s < min_verifier_s:
                tier = "tier1_time_guarded" if t1["eligible"] else "unverified_time_guarded"
                passed = bool(t1["eligible"] and t1["passed"])
                break
            if not verifier_role or not role_ok(verifier_role):
                tier = "tier1" if t1["eligible"] else "none_unconfigured"
                passed = bool(t1["eligible"] and t1["passed"])
                break
            v_out = gateway.run_ephemeral_specialist(
                with_verifier_probes(
                    _make_clean_room_verifier_contract(build_contract, mutated_paths=mutated, verifier_role=verifier_role),
                    cfg,
                ),
                parent_hop=0,
                parent_role="strategist",
                parent_task_id=task_id,
                deadline_monotonic=stage_deadline(plan, "verify"),
                stage="verify",
            )
            runs.append(v_out)
            outcome = verifier_outcome(v_out["verdict"])
            check_tier = "tier2" if rounds == 1 else "tier2_after_repair"
            if outcome["inconclusive"]:
                # No verdict (usually cut off at the stage deadline): keep the build as is.
                tier = "tier2_inconclusive"
                passed = bool(t1["eligible"] and t1["passed"])
                break

        if outcome["passed"]:
            passed = True
            tier = check_tier
            break

        # REPAIR: only while there is time to act on the verdict.
        tier = check_tier + "_failed"
        remaining_s = remaining_after(plan)
        if remaining_s is not None and remaining_s < min_verifier_s:
            break
        room_to_reverify = (
            rounds < max_rounds
            and (remaining_s is None or remaining_s > verify_s + min_verifier_s)
        )
        repair_deadline = plan.get("end")
        if room_to_reverify and repair_deadline is not None:
            repair_deadline = float(plan["end"]) - verify_s

        reason = outcome["reason"] or "verification failed"
        next_action = outcome["next_action"] or "Re-read the task and fix the behavior the check exposed."
        warm_out = None
        if warm_handle is not None:
            warm_prompt = (
                "Verification failed: %s\nNext action: %s\n"
                "Make that fix, run a check that shows it works, then give your final summary."
                % (reason, next_action)
            )
            warm_out = gateway.continue_warm_specialist(
                warm_handle,
                warm_prompt,
                max_extra_iters=warm_iters,
                deadline_monotonic=repair_deadline,
                stage="repair",
            )
            if warm_out is not None:
                _merge(warm_out)

        needs_debugger = warm_out is None
        if not needs_debugger:
            t1_after = _tier1()
            needs_debugger = bool(t1_after["eligible"] and not t1_after["passed"])
            if needs_debugger:
                reason = "; ".join(t1_after["defects"])
                next_action = "Fix these deterministic check failures:\n%s" % "\n".join("- %s" % d for d in t1_after["defects"])
        if needs_debugger and repair_role and role_ok(repair_role):
            left_s = remaining_after(plan)
            if left_s is None or left_s >= min_verifier_s:
                dbg_contract = {
                    "task_id": task_id,
                    "role": repair_role,
                    "objective": (
                        "## Task (verbatim)\n%s\n\n## Verification Failure\n%s\n\n## Next Action\n%s"
                        % (task_text, reason, next_action)
                    ),
                    "non_goals": build_contract.get("non_goals") or [],
                    "locked_contracts": build_contract.get("locked_contracts") or [],
                    "evidence_pointers": mutated[:4],
                    "allowed_paths": build_contract.get("allowed_paths") or ["**"],
                    "acceptance_checks": build_contract.get("acceptance_checks") or [],
                }
                _merge(gateway.run_ephemeral_specialist(
                    dbg_contract,
                    parent_hop=0,
                    parent_role="strategist",
                    parent_task_id=task_id,
                    deadline_monotonic=repair_deadline,
                    stage="repair",
                ))

        if not room_to_reverify:
            # Final round: one deterministic recheck decides how to label what is on disk.
            t1_final = _tier1()
            if t1_final["eligible"]:
                _record_tier1_gate(gateway, task_id, t1_final, " after repair")
            tier = "repaired_tier1" if (t1_final["eligible"] and t1_final["passed"]) else "repaired_unverified"
            break

    return {
        "passed": passed,
        "tier": tier,
        "mutated_paths": mutated,
        "latest_prose": latest_prose,
        "runs": runs,
        "rounds": rounds,
    }


def run_verified_build_workflow(
    gateway,
    raw_contract,
    user_task="",
    turn_start_monotonic=None,
    verifier_role="verifier",
    repair_role="debugger",
):
    """Execute Mode B ``builder -> Tier 1 / clean-room verifier -> repair`` under the Stage Clock.

    V4a: the builder runs under the ``build`` stage deadline of a plan anchored at the turn
    start (so hop0 orchestration time counts against the builder, never against the 20%
    verifier reservation), then ``run_verify_repair_rounds`` checks and repairs. The build
    contract leads with the verbatim user task (``with_verbatim_task``).

    Returns the list of specialist run records, as before, so ``delegate_task`` callers
    keep receiving one quarantined verdict per run.
    """
    build_contract = validate_task_contract(
        with_contract_checkpoint(with_verbatim_task(raw_contract, user_task), gateway.config)
    )
    if build_contract["role"] not in ("builder", "debugger"):
        return gateway.dispatch_contracts([build_contract], parent_hop=0, parent_role="strategist")

    plan = plan_turn_stages(
        gateway.config,
        agent_registry=gateway.agent_registry,
        verifier_role=verifier_role or "verifier",
        start_monotonic=turn_start_monotonic,
    )
    build_out = gateway.run_ephemeral_specialist(
        build_contract,
        parent_hop=0,
        parent_role="strategist",
        parent_task_id=build_contract["task_id"],
        deadline_monotonic=stage_deadline(plan, "build"),
        stage="build",
    )
    collected_runs = [build_out]
    if not build_out["mutated_paths"]:
        return collected_runs

    result = run_verify_repair_rounds(
        gateway,
        build_contract,
        mutated_paths=build_out["mutated_paths"],
        plan=plan,
        user_task=user_task,
        warm_handle=None,
        verifier_role=verifier_role,
        repair_role=repair_role,
        has_role=gateway.agent_registry.has,
    )
    collected_runs.extend(result["runs"])
    return collected_runs


class StrategistSession:
    """Persistent ``Hop 0`` Thin Strategist session with Fast-Path + Tiered Verification."""

    def __init__(
        self,
        cwd,
        llm_builder,
        config=None,
        session_id="default",
        dm=None,
        embed_model=None,
        mcp_servers=None,
        capability_gate=None,
        worktree_manager=None,
        home_dir=None,
        trusted=False,
        emit_event=None,
        cancel_event=None,
        stream_events=False,
        team_config=None,
        hermetic_team=False,
    ):
        self.cwd = os.path.abspath(cwd)
        self.config = dict(DEFAULT_CONFIG)
        if config:
            self.config.update(config)
        self.team_config = dict(team_config) if isinstance(team_config, dict) else None
        self.hermetic_team = bool(hermetic_team)
        if self.team_config is not None:
            from hotfix_harness.team import apply_team_to_runtime_config

            self.config = apply_team_to_runtime_config(self.config, self.team_config)

        # V4c Slice D: one token ledger shared by every agent of an enforced trial (see
        # ``tfc.config.trial_tokens_used``). Interactive sessions never get one.
        if eval_enforced(self.config) and "trial_token_ledger" not in self.config:
            self.config["trial_token_ledger"] = {"total": 0}
        self.llm_builder = llm_builder
        self.session_id = str(session_id)
        self.dm = dm

        # Merge inline team MCP specs (hermetically if hermetic_team=True).
        team_mcp = []
        if self.team_config and isinstance(self.team_config.get("mcp_servers"), dict):
            for sname, sspec in sorted(self.team_config["mcp_servers"].items()):
                if isinstance(sspec, dict):
                    entry = dict(sspec)
                    entry["name"] = sname
                    team_mcp.append(entry)
        self.mcp_servers = list(team_mcp) if self.hermetic_team else (list(team_mcp) + list(mcp_servers or []))

        self.capability_gate = capability_gate
        self.worktree_manager = worktree_manager
        self.home_dir = home_dir
        self.trusted = bool(trusted)
        self.emit_event = emit_event
        self.cancel_event = cancel_event
        self.stream_events = bool(stream_events)

        orch_cfg = (self.team_config.get("orchestrator") or {}) if self.team_config else {}
        self.routing = dict(
            {
                "enable_fast_path": bool(self.config.get("enable_fast_path", True)),
                "readonly_role": "scout",
                "mutating_role": "builder",
                "verifier_role": "verifier",
                "repair_role": "debugger",
                "require_fresh_verifier_gate": bool(self.config.get("require_fresh_verifier_gate", True)),
            },
            **(orch_cfg.get("routing") or {}),
        )
        self._inline_rules = (self.team_config.get("rules") or []) if self.team_config else None
        self._inline_skills = (self.team_config.get("skills") or []) if self.team_config else None

        tfc_dir = project_tfc_dir(self.cwd)
        os.makedirs(tfc_dir, exist_ok=True)
        self.calibrator = default_calibrator()
        # Debounce index.json writes during specialist loops; flushed at specialist and turn boundaries.
        self.artifact_store = ArtifactStore(tfc_dir, auto_flush=False)
        self.vector_index = VectorIndex(
            embed_client=embed_model,
            cache_dir=os.path.join(tfc_dir, "index"),
        )
        self.work_graph = WorkGraph(cwd=self.cwd, emit_event=self.emit_event)
        bare_flag = bool(self.config.get("bare"))
        self.agent_registry = AgentRegistry(
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare_flag,
            team_agents=(self.team_config.get("agents") if self.team_config else None),
            hermetic=self.hermetic_team,
        )
        self.policy_engine = PolicyEngine(
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare_flag,
            inline_policy=(self.team_config.get("policy") if self.team_config else None),
            hermetic=self.hermetic_team,
        )
        self.hook_bus = HookBus(
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare_flag,
            inline_hooks=(self.team_config.get("hooks") if self.team_config else None),
            hermetic=self.hermetic_team,
        )
        self.capability_manager = CapabilityManager(
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
        )
        self.gateway = AdmissionGateway(
            cwd=self.cwd,
            config=self.config,
            llm_builder=self.llm_builder,
            artifact_store=self.artifact_store,
            vector_index=self.vector_index,
            work_graph=self.work_graph,
            session_id=self.session_id,
            mcp_servers=self.mcp_servers,
            home_dir=self.home_dir,
            trusted=self.trusted,
            calibrator=self.calibrator,
            emit_event=self.emit_event,
            cancel_event=self.cancel_event,
            stream_events=self.stream_events,
            agent_registry=self.agent_registry,
            policy_engine=self.policy_engine,
            hook_bus=self.hook_bus,
            team_config=self.team_config,
            hermetic_team=self.hermetic_team,
        )
        self.hook_bus.emit("session_start", {"cwd": self.cwd, "session_id": self.session_id})
        self.memory = MEMORY()
        self.strategist_epochs_dir = os.path.join(tfc_dir, "epochs", self.session_id, "strategist")
        self.strategist_stats = {
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cached_tokens": 0,
            "peak_tokens": 0,
            "cost_usd": 0.0,
        }
        self._last_tools = []
        self._last_execution_route = "hop0"
        self._last_verifier_tier = "none"

        # V4b conversation state. ``profile`` picks the turn loop (see run_turn); ``mode``
        # is the person's live instruction (ask / agent / auto), enforced through the
        # shared policy engine so it binds every hop, not just the Strategist's prompt.
        self.profile = resolve_profile(self.config)
        self.mode = DEFAULT_MODE
        self.set_mode(self.config.get("session_mode") or DEFAULT_MODE)

    def set_mode(self, mode):
        """Switch the session mode (``auto``, ``agent``, ``plan``, ``ask``) and return it.

        The read-only modes (``ask``, ``plan``) install a policy overlay that denies every
        mutating tool on every hop (it holds even when ``bare``); the other modes lift it.
        Raises ``ValueError`` for an unknown mode.
        """
        name = normalize_mode(mode)
        self.mode = name
        self.policy_engine.set_mode_overlay(name, mode_denied_tools(name))
        return name

    def reset_conversation(self, session_id, memory=None, mode=None):
        """Start (or adopt) a conversation on this session without rebuilding its wiring.

        Replaces the Strategist memory (a fresh ``MEMORY()`` when ``memory`` is None),
        clears per-conversation specialist runs, points the epoch archive at the new
        ``session_id``, and applies ``mode`` when given. The workspace, policy, hooks,
        registry, and artifact store are shared across conversations in one process.
        """
        self.session_id = str(session_id)
        tfc_dir = project_tfc_dir(self.cwd)
        self.gateway.session_id = self.session_id
        self.gateway.traces_dir = os.path.join(tfc_dir, "traces", self.session_id)
        self.gateway.epochs_dir = os.path.join(tfc_dir, "epochs", self.session_id)
        os.makedirs(self.gateway.traces_dir, exist_ok=True)
        os.makedirs(self.gateway.epochs_dir, exist_ok=True)
        self.memory = memory if memory is not None else MEMORY()
        self.gateway.completed_runs.clear()
        self.strategist_epochs_dir = os.path.join(tfc_dir, "epochs", self.session_id, "strategist")
        if mode:
            self.set_mode(mode)

    def set_event_emitter(self, emit_fn, stream_events=True):
        """Bind ``emit_fn`` across Strategist, AdmissionGateway, and WorkGraph."""
        self.emit_event = emit_fn
        self.stream_events = bool(stream_events)
        self.gateway.emit_event = emit_fn
        self.gateway.stream_events = bool(stream_events)
        self.work_graph.emit_event = emit_fn

    def build_strategist_tools(self):
        """Construct the Strategist's toolset (strictly 5 control tools when ``force_strategist_delegation``)."""
        if not self.config.get("force_strategist_delegation", True):
            runtime_ctx = {
                "cwd": self.cwd,
                "run_id": "monolithic",
                "role": "builder",
                "hop": 0,
                "config": self.config,
                "allowed_paths": ["**"],
                "artifact_store": self.artifact_store,
                "vector_index": self.vector_index,
                "mutated_paths": [],
                "contracts_written": [],
                "file_snapshots": {},
                "calibrator": self.calibrator,
                "cancel": self.cancel_event,
                "on_file_read": make_rule_injector(
                    self.cwd,
                    home_dir=self.home_dir,
                    bare=bool(self.config.get("bare")),
                    trusted=self.trusted,
                    inline_rules=self._inline_rules,
                    hermetic=self.hermetic_team,
                ),
            }
            return build_monolithic_workspace_tools(runtime_ctx, mcp_servers=self.mcp_servers)

        def _delegate_task(assignments, concurrency="auto", verified_workflow=False):
            items = assignments if isinstance(assignments, list) else [assignments]

            # Read-only modes (ask, plan): refuse mutating roles up front. The policy overlay
            # would deny their edit tools anyway; refusing here keeps the cost at zero and
            # the reason legible.
            if is_read_only_mode(self.mode):
                blocked = []
                for item in items:
                    role_name = str((item or {}).get("role") or "") if isinstance(item, dict) else ""
                    if role_name and self.agent_registry.has(role_name) and self.agent_registry.is_mutating(role_name):
                        blocked.append(role_name)
                if blocked:
                    return (
                        "Error: The session is in %s mode, so mutating specialists (%s) cannot run and "
                        "no file may change. Tell the person what you would change and that they can "
                        "switch to agent mode." % (self.mode, ", ".join(sorted(set(blocked))))
                    )

            # Interactive profile: the harness attaches the recent conversation to every
            # contract (after the verbatim-task block, which must stay first).
            brief = ""
            if self.profile == "interactive":
                brief = build_conversation_brief(
                    self.memory,
                    max_chars=int(self.config.get("conversation_brief_chars") or 4000),
                )

            if concurrency == "worktree_parallel" and self.worktree_manager is not None:
                outcomes = self.worktree_manager.run_parallel_builders(
                    gateway=self.gateway,
                    raw_contracts=items,
                )
                return "\n\n".join(o["quarantined_text"] for o in outcomes)

            user_task = getattr(self, "_turn_user_task", "")
            if verified_workflow and len(items) == 1:
                outcomes = run_verified_build_workflow(
                    self.gateway,
                    with_conversation_brief(with_verbatim_task(items[0], user_task), brief) if brief else items[0],
                    user_task=user_task,
                    turn_start_monotonic=getattr(self, "_turn_start_monotonic", None),
                    verifier_role=self.routing.get("verifier_role"),
                    repair_role=self.routing.get("repair_role"),
                )
                return "\n\n".join(o["quarantined_text"] for o in outcomes)

            items = [with_conversation_brief(with_verbatim_task(item, user_task), brief) for item in items]
            outcomes = self.gateway.dispatch_contracts(
                raw_contracts=items,
                parent_hop=0,
                parent_role="strategist",
                parent_task_id="root",
                concurrency=concurrency,
            )
            return "\n\n".join(o["quarantined_text"] for o in outcomes)

        def _update_work_graph(tasks, spec_items=None):
            self.work_graph.upsert_tasks(tasks=tasks, spec_items=spec_items)
            return "Updated work_graph.json:\n" + self.work_graph.format_dag_summary()

        def _inspect_artifact_meta(target_id_or_path):
            """Return bounded metadata or snipped message/verdict summaries (never raw source files)."""
            key = str(target_id_or_path or "").strip()
            if key.lower() in ("harness", "extensions", "introspect", "self"):
                return json.dumps(self.introspect_extensions(), indent=2, sort_keys=True)
            meta = self.artifact_store.get_meta(key)
            if meta is not None:
                kind = meta.get("kind")
                if kind == "verdict_overflow":
                    try:
                        raw_v = json.loads(self.artifact_store.get_text(key))
                        compact_v = {
                            "artifact_id": key,
                            "status": raw_v.get("status"),
                            "summary": str(raw_v.get("summary") or "")[:1800],
                            "evidence": [str(e)[:380] for e in (raw_v.get("evidence") or [])[:8]],
                            "uncertainties": [str(u)[:260] for u in (raw_v.get("uncertainties") or [])[:4]],
                            "recommended_next": str(raw_v.get("recommended_next") or "")[:300],
                        }
                        return redact_object(json.dumps(compact_v, indent=2, sort_keys=True)[:3800])
                    except Exception:
                        pass
                if kind == "message_archive":
                    try:
                        archived_txt = self.artifact_store.get_text(key)
                        return redact_text(
                            "[Archived Strategist Message %s | %d lines]\n%s"
                            % (key, meta.get("line_count") or 0, archived_txt[:2400])
                        )
                    except Exception:
                        pass
                summary = {
                    "artifact_id": meta.get("artifact_id"),
                    "kind": kind,
                    "byte_size": meta.get("byte_size"),
                    "line_count": meta.get("line_count"),
                    "summary": str(meta.get("summary") or "")[:600],
                }
                return json.dumps(summary, indent=2, sort_keys=True)[:1400]

            rel = key.lstrip("./")
            abs_p = os.path.abspath(os.path.join(self.cwd, rel))
            if not (abs_p == self.cwd or abs_p.startswith(self.cwd + os.sep)) or not os.path.isfile(abs_p):
                return "Error: Unknown artifact ID or workspace file %r." % key
            try:
                with open(abs_p, "r", encoding="utf-8", errors="replace") as handle:
                    src = handle.read()
            except OSError as exc:
                return "Error inspecting metadata: %s" % exc
            symbols, _ = extract_code_outline(src, rel)
            outline_lines = ["  L%d-%d: %s %s" % (s["start_line"], s["end_line"], s["kind"], s["name"]) for s in symbols[:25]]
            out = (
                "File Metadata: %s (%d bytes, %d lines)\nStructural Outline (delegate to 'scout' for raw code):\n%s"
                % (rel, len(src.encode("utf-8")), len(src.splitlines()), "\n".join(outline_lines) or "(no top-level symbols)")
            )
            return out[:1400]

        def _suspend_for_answer(question, choices=None, extra=None):
            """Suspend memory on a question and emit the answerable ``extension_ui_request``.

            ``extra`` (a dict) is merged into both the suspension's pending schema and the
            event, which is how a plan approval carries ``kind`` and ``plan_path``.
            """
            schema = {"choices": list(choices)} if choices else {"type": "string"}
            schema.update(extra or {})
            self.memory.suspend(reason=question, pending=schema)
            # V4b: the request carries the suspension id so a client can answer it with
            # ``extension_ui_response {id, value}`` (Pi's dialog protocol requires an id).
            suspension = self.memory.get_suspension() or {}
            if callable(self.emit_event):
                event = {
                    "type": "extension_ui_request",
                    "id": suspension.get("id") or "",
                    "method": "select" if choices else "input",
                    "title": question,
                    "options": list(choices or []),
                }
                event.update(extra or {})
                self.emit_event(event)

        def _ask_user(question, choices=None):
            q = str(question or "Clarification needed.").strip()
            _suspend_for_answer(q, choices)
            return "Session suspended awaiting user answer: %s" % q

        def _propose_plan(title, overview="", steps=None, risks=""):
            # Plan mode's deliverable: a Markdown plan under .tfc/plans/ (Plane B, like
            # write_contract, so the read-only overlay allows it), shown to the person,
            # then an approval question. "Build it" is handled by the SessionEngine, which
            # switches to agent mode before the answering turn starts.
            markdown = render_plan_markdown(title, overview, steps or [], risks)
            plans_dir = os.path.join(project_hotfix_dir(self.cwd), "plans")
            os.makedirs(plans_dir, exist_ok=True)
            prefix = "%s-" % self.session_id
            existing = [n for n in os.listdir(plans_dir) if n.startswith(prefix) and n.endswith(".md")]
            plan_name = "%s%d.md" % (prefix, len(existing) + 1)
            rel_path = os.path.join(".hotfix", "plans", plan_name)
            abs_path = os.path.join(self.cwd, rel_path)
            with open(abs_path, "w", encoding="utf-8") as handle:
                handle.write(markdown)
            legacy_dir = os.path.join(project_legacy_tfc_dir(self.cwd), "plans")
            os.makedirs(legacy_dir, exist_ok=True)
            legacy_rel = os.path.join(".tfc", "plans", plan_name)
            with open(os.path.join(self.cwd, legacy_rel), "w", encoding="utf-8") as handle:
                handle.write(markdown)

            plan_title = str(title or "").strip() or "Untitled plan"
            if callable(self.emit_event):
                plan_ev = {
                    "type": "hotfix_plan",
                    "path": rel_path,
                    "title": plan_title,
                    "markdown": markdown,
                    "_mirrored_legacy": True,
                }
                self.emit_event(plan_ev)
                legacy_ev = {
                    "type": "tfc_plan",
                    "path": rel_path,
                    "title": plan_title,
                    "markdown": markdown,
                    "_legacy_alias": True,
                }
                self.emit_event(legacy_ev)
            question = "Plan ready: %s (saved to %s). Build it, or keep planning?" % (plan_title, rel_path)
            _suspend_for_answer(
                question,
                [PLAN_BUILD_CHOICE, PLAN_REVISE_CHOICE],
                extra={"kind": PLAN_APPROVAL_KIND, "plan_path": rel_path},
            )
            return (
                "Plan saved to %s and shown to the person, who will answer '%s' or '%s' (or give "
                "feedback). On '%s' the session switches to agent mode: implement this plan step by "
                "step.\n\n%s" % (rel_path, PLAN_BUILD_CHOICE, PLAN_REVISE_CHOICE, PLAN_BUILD_CHOICE, markdown)
            )

        def _propose_capability(
            capability="",
            target="",
            justification="",
            action="",
            kind="",
            name="",
            content="",
            scope="project",
            proposal_id="",
        ):
            act = str(action or "").strip().lower()
            if act == "stage" or (kind and name and content):
                staged = self.capability_manager.stage_proposal(
                    kind=kind,
                    name=name,
                    content=content,
                    scope=scope,
                    rationale=justification,
                )
                return json.dumps(staged, sort_keys=True)
            if act == "commit" or proposal_id:
                res = self.capability_manager.commit_proposal(
                    proposal_id=proposal_id,
                    human_turn_token=self.capability_manager.active_human_turn_token(),
                    approved_via_ui=False,
                )
                if res.get("ok"):
                    self.hot_reload_extensions()
                return json.dumps(res, sort_keys=True)
            if self.capability_gate is not None:
                res = self.capability_gate.request_capability(
                    proposer_role="strategist",
                    proposer_hop=0,
                    capability=capability,
                    target=target,
                    justification=justification,
                    memory=self.memory,
                )
                return json.dumps(res, sort_keys=True)
            return json.dumps({
                "approved": False,
                "capability": capability,
                "target": target,
                "reason": "CapabilityGate not configured; capability denied by default.",
            }, sort_keys=True)

        tools = [
            TOOL(
                name="delegate_task",
                description=(
                    "Dispatch one or more 7-part Task Contracts to clean-room Specialists "
                    "(scout, researcher, architect, builder, debugger, verifier). "
                    "Set concurrency='parallel' for independent read-only scouts, or verified_workflow=true "
                    "to automatically chain builder -> tiered verifier -> conditional debugger."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "assignments": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "task_id": {"type": "string"},
                                    "role": {
                                        "type": "string",
                                        "enum": list(self.agent_registry.list_names(include_dormant=False)),
                                    },
                                    "objective": {"type": "string"},
                                    "non_goals": {"type": "array", "items": {"type": "string"}},
                                    "locked_contracts": {"type": "array", "items": {"type": "string"}},
                                    "evidence_pointers": {"type": "array", "items": {"type": "string"}},
                                    "allowed_paths": {"type": "array", "items": {"type": "string"}},
                                    "acceptance_checks": {"type": "array", "items": {"type": "string"}},
                                },
                                "required": ["task_id", "role", "objective"],
                            },
                        },
                        "concurrency": {
                            "type": "string",
                            "enum": ["auto", "sequential", "parallel", "worktree_parallel"],
                        },
                        "verified_workflow": {"type": "boolean"},
                    },
                    "required": ["assignments"],
                },
                fn=_delegate_task,
            ),
            TOOL(
                name="update_work_graph",
                description="Create or update task nodes and user spec items in .tfc/work_graph.json.",
                parameters={
                    "type": "object",
                    "properties": {
                        "tasks": {"type": "array", "items": {"type": "object"}},
                        "spec_items": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["tasks"],
                },
                fn=_update_work_graph,
            ),
            TOOL(
                name="inspect_artifact_meta",
                description="Inspect bounded metadata or archived message/verdict summaries for an artifact ID or relative path.",
                parameters={
                    "type": "object",
                    "properties": {"target_id_or_path": {"type": "string"}},
                    "required": ["target_id_or_path"],
                },
                fn=_inspect_artifact_meta,
            ),
            TOOL(
                name="ask_user",
                description="Pause and ask the user a sharp clarifying question when blocked on a genuine ambiguity.",
                parameters={
                    "type": "object",
                    "properties": {
                        "question": {"type": "string"},
                        "choices": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["question"],
                },
                fn=_ask_user,
            ),
            TOOL(
                name="propose_capability",
                description="Propose a capability elevation (network domain, secret lease, external write) for user approval.",
                parameters={
                    "type": "object",
                    "properties": {
                        "capability": {"type": "string"},
                        "target": {"type": "string"},
                        "justification": {"type": "string"},
                    },
                    "required": ["capability", "target", "justification"],
                },
                fn=_propose_capability,
            ),
        ]
        if self.profile == "interactive":
            tools.extend(self._build_interactive_read_tools())
        # Tools are rebuilt every turn, so propose_plan exists only while in plan mode.
        if self.profile == "interactive" and self.mode == "plan":
            tools.append(TOOL(
                name="propose_plan",
                description=(
                    "Plan mode only: save the finished plan, show it to the person, and ask them to "
                    "approve it ('Build it') or keep planning. Steps must be concrete and ordered."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "overview": {"type": "string", "description": "Two or three sentences: the goal and the approach."},
                        "steps": {"type": "array", "items": {"type": "string"}, "description": "Ordered steps naming files and functions."},
                        "risks": {"type": "string", "description": "Risks, open questions, or what is out of scope."},
                    },
                    "required": ["title", "steps"],
                },
                fn=_propose_plan,
            ))
        self._last_tools = tools
        return tools

    def _build_interactive_read_tools(self):
        """Return the bounded read-only workspace tools the interactive Strategist answers with.

        These are the scout's own tools (``read_slice``, ``grep``, ``find``, ``ls``,
        ``repo_map``) with the same artifact spill for large reads, so a simple question
        needs no delegation round trip. No edit, write, or shell tool is ever included:
        changes still flow through ``delegate_task`` and the V4a verification machinery.
        """
        from hotfix_harness.tools.read_slice import make_read_slice_tool
        from hotfix_harness.tools.search import make_find_tool, make_grep_tool, make_ls_tool, make_repo_map_tool

        runtime_ctx = {
            "cwd": self.cwd,
            "run_id": "strategist",
            "role": "strategist",
            "hop": 0,
            "config": self.config,
            "allowed_paths": [],
            "artifact_store": self.artifact_store,
            "vector_index": self.vector_index,
            "calibrator": self.calibrator,
            "cancel": self.cancel_event,
            "on_file_read": make_rule_injector(
                self.cwd,
                home_dir=self.home_dir,
                bare=bool(self.config.get("bare")),
                trusted=self.trusted,
                inline_rules=self._inline_rules,
                hermetic=self.hermetic_team,
            ),
        }
        return [
            make_read_slice_tool(runtime_ctx),
            make_grep_tool(runtime_ctx),
            make_find_tool(runtime_ctx),
            make_ls_tool(runtime_ctx),
            make_repo_map_tool(runtime_ctx),
        ]

    def _build_zone2_strategist_context(self, route_hint):
        sections = [
            "Workspace Root: %s" % self.cwd,
            "Turn Complexity Route: %s" % route_hint,
        ]
        bare = bool(self.config.get("bare"))
        if not bare and not self.hermetic_team:
            addendum = load_project_role_addendum("strategist", cwd=self.cwd)
            if addendum:
                sections.append("## Project Strategist Addendum\n" + addendum)
        proj_docs = load_project_instructions(cwd=self.cwd, max_chars=5000)
        if proj_docs:
            sections.append(proj_docs)
        if not bare:
            always_rules = load_always_rules(
                cwd=self.cwd,
                home_dir=self.home_dir,
                cap_tokens=int(self.config.get("zone2_rules_cap_tokens") or 1800),
                bare=False,
                trusted=self.trusted,
                inline_rules=self._inline_rules,
                hermetic=self.hermetic_team,
            )
            if always_rules:
                sections.append("## Workspace Rules\n" + always_rules)
            skill_cat = format_progressive_skill_catalog(
                role="strategist",
                cwd=self.cwd,
                home_dir=self.home_dir,
                trusted=self.trusted,
                bare=False,
                inline_skills=self._inline_skills,
                hermetic=self.hermetic_team,
            )
            if skill_cat:
                sections.append(skill_cat)
            custom_agents = self.agent_registry.custom_agents_catalog()
            if custom_agents:
                sections.append(custom_agents)
        return "\n\n".join(sections)

    def _try_single_specialist_fast_path(self, user_prompt, turn_start_tree):
        """Execute localized ``single_specialist`` tasks directly in Python, escalating cleanly when needed."""
        role = _infer_fast_path_role(user_prompt, routing=self.routing, config=self.config)
        if not self.agent_registry.has(role):
            return {"handled": False, "escalation_note": None}
        is_mut = self.agent_registry.is_mutating(role)
        task_id = "T%d" % (len(self.work_graph.state.get("tasks") or {}) + 1)

        prior_context_lines = []
        prior_msgs = self.memory.get_llm_msgs(format="openai")
        # Include concise recent turn context on multi-turn follow-ups so fast-path stays stateful.
        if len(prior_msgs) >= 2:
            for prev in prior_msgs[-4:]:
                p_role = prev.get("role")
                p_txt = str(prev.get("content") or "").strip()
                if p_role in ("user", "assistant") and p_txt:
                    prior_context_lines.append("[%s] %s" % (p_role, p_txt[:360]))

        # V4a Slice A: the user's request leads, verbatim, in the same block shape that
        # ``with_verbatim_task`` gives delegated contracts; prior turns follow as context.
        objective_text = str(user_prompt).strip()
        if prior_context_lines:
            objective_text = (
                "## Task (verbatim)\n%s\n\n## Recent Conversation Context\n%s"
                % (objective_text, "\n".join(prior_context_lines))
            )

        all_roles = self.agent_registry.list_names(include_dormant=True)
        mut_roles = {r for r in all_roles if self.agent_registry.is_mutating(r)}
        contract = validate_task_contract(
            {
                "task_id": task_id,
                "role": role,
                "objective": objective_text,
                "allowed_paths": ["**"] if is_mut else [],
                "acceptance_checks": ["Verify all user requirements and run relevant checks."],
            },
            allowed_roles=all_roles,
            mutating_roles=mut_roles,
        )

        # V4a Slice A: plan the turn once. The builder stops at the build deadline so the
        # clean-room verifier always keeps its reserved floor (20% of the budget by default).
        plan = plan_turn_stages(
            self.config,
            agent_registry=self.agent_registry,
            verifier_role=self.routing.get("verifier_role") or "verifier",
            start_monotonic=getattr(self, "_turn_start_monotonic", None),
        )
        run_out = self.gateway.run_ephemeral_specialist(
            contract,
            parent_hop=0,
            parent_role="strategist",
            parent_task_id="root",
            retain_warm_handle=bool(is_mut),
            deadline_monotonic=stage_deadline(plan, "build") if is_mut else None,
            stage="build" if is_mut else None,
        )
        warm_handle = run_out.pop("_warm_handle", None)
        verdict = run_out["verdict"]
        prose_reply = run_out.get("prose_reply") or verdict.get("summary") or ""
        mutated = _collect_mutated_paths(self.cwd, run_out["mutated_paths"], turn_start_tree)

        if not is_mut:
            if verdict["status"] == "completed" and not verdict.get("uncertainties") and not mutated:
                return {
                    "handled": True,
                    "reply": prose_reply,
                    "verifier_tier": "none_readonly",
                }
            return {"handled": False, "escalation_note": run_out["quarantined_text"]}

        if not mutated:
            # Nothing on disk: keep V3c behavior (answer read-only, or escalate to hop0).
            if verdict["status"] == "completed" and not verdict.get("uncertainties"):
                return {
                    "handled": True,
                    "reply": prose_reply,
                    "verifier_tier": "none_readonly",
                }
            return {"handled": False, "escalation_note": run_out["quarantined_text"]}

        # Something is on disk: check and repair inside the remaining stages. V4a never
        # escalates a built artifact to hop0 - with the budget mostly spent, a fresh
        # orchestration loop only burned time in V3c.
        result = run_verify_repair_rounds(
            self.gateway,
            contract,
            mutated_paths=mutated,
            plan=plan,
            user_task=user_prompt,
            warm_handle=warm_handle,
            verifier_role=self.routing.get("verifier_role"),
            repair_role=self.routing.get("repair_role"),
            has_role=self.agent_registry.has,
            base_tree=turn_start_tree,
        )
        return {
            "handled": True,
            "reply": result["latest_prose"] or prose_reply,
            "verifier_tier": result["tier"],
        }

    def hot_reload_extensions(self):
        """Reload data-driven agents, policy rules, and hooks after Ring 1 capability installation."""
        self.agent_registry.reload()
        self.policy_engine.reload()
        self.hook_bus.reload()
        return self.introspect_extensions()

    def approve_capability_ui(self, proposal_id):
        """Commit a staged Ring 1 capability proposal via explicit Studio UI approval and hot-reload."""
        res = self.capability_manager.commit_proposal(proposal_id=proposal_id, approved_via_ui=True)
        if res.get("ok"):
            self.hot_reload_extensions()
        return res

    def introspect_extensions(self):
        """Return a read-only JSON-serializable snapshot of all active V3 extensions and budgets."""
        from hotfix_harness import __version__
        from hotfix_harness.prompt.rules import load_workspace_rules
        from hotfix_harness.prompt.skills import discover_extra_skills

        bare_flag = bool(self.config.get("bare"))
        rules = load_workspace_rules(
            self.cwd,
            home_dir=self.home_dir,
            bare=bare_flag,
            trusted=self.trusted,
            inline_rules=self._inline_rules,
            hermetic=self.hermetic_team,
        )
        skills = discover_extra_skills(
            role=None,
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare_flag,
            inline_skills=self._inline_skills,
            hermetic=self.hermetic_team,
        )
        return {
            "version": __version__,
            "bare": bare_flag,
            "trusted": self.trusted,
            "team_id": (self.team_config.get("id") if self.team_config else "tfc-coding-default"),
            "team_version": (self.team_config.get("version") if self.team_config else "1.0.0"),
            "hermetic_team": self.hermetic_team,
            "mmu_cap_tokens": int(self.config.get("per_agent_context_cap_tokens") or 50000),
            "rules": [{"name": r["name"], "always": r["always"], "globs": r["globs"], "scope": r["scope"]} for r in rules],
            "skills": [{"name": s["name"], "context": s["context"], "model_invocable": s["model_invocable"]} for s in skills],
            "agents_active": list(self.agent_registry.list_names(include_dormant=False)),
            "agents_all": list(self.agent_registry.list_names(include_dormant=True)),
            "mcp_servers": [s.get("name") for s in (self.mcp_servers or []) if isinstance(s, dict)],
            "policy": self.policy_engine.summary(),
            "hooks": self.hook_bus.summary(),
            "pending_proposals": self.capability_manager.list_pending(),
            "capabilities_ledger": read_capabilities_ledger(project_tfc_dir(self.cwd), limit=15),
        }

    def _make_hop0_agent(self, llm, model_spec, tools, role_spec, zone2_text, max_iters):
        """Build the ``Hop 0`` Strategist ``MMUAgent`` shared by both turn loops."""
        return MMUAgent(
            llm=llm,
            tools=tools,
            role_spec=role_spec,
            config=self.config,
            contract_or_rules=zone2_text,
            runtime_tail_fn=lambda ag, _m: {
                "spec_accumulator": list(self.work_graph.state.get("spec_accumulator") or []),
                "dag_summary": self.work_graph.format_dag_summary(),
                "current_step": max(1, ag.iteration_count),
                "max_steps": max_iters,
            },
            max_iterations=max_iters,
            name="strategist",
            agent_id="strategist_hop0",
            model_spec=model_spec,
            epochs_dir=self.strategist_epochs_dir,
            vector_index=self.vector_index,
            artifact_store=self.artifact_store,
            calibrator=self.calibrator,
            emit_event=self.emit_event,
            cancel_event=self.cancel_event,
            stream_events=self.stream_events,
            allow=[t.name for t in tools],
            policy_engine=self.policy_engine,
            hook_bus=self.hook_bus,
        )

    def _fold_strategist_stats(self, agent):
        """Add one Strategist agent's token and cost stats into the session totals."""
        for k in ("calls", "prompt_tokens", "completion_tokens", "cached_tokens", "cost_usd"):
            self.strategist_stats[k] = round(self.strategist_stats[k] + agent.stats[k], 6)
        if agent.stats["peak_tokens"] > self.strategist_stats["peak_tokens"]:
            self.strategist_stats["peak_tokens"] = agent.stats["peak_tokens"]

    def _cancelled(self):
        return self.cancel_event is not None and self.cancel_event.is_set()

    def _run_interactive_turn(self, user_prompt, max_gate_retries=2):
        """Run one conversational turn in which the Strategist owns the reply (V4b).

        There is no regex router and no fast path: every message goes to the Strategist,
        which answers from its read-only tools, delegates changes, or asks a question.
        The completion gate guards only files changed in this turn and speaks through
        control records, so the visible transcript holds only what the person and the
        Strategist said. See ``docs/V4B_CONVERSATION_DESIGN.md`` for the turn loop.

        Returns the same dict shape as the eval loop plus ``mode``, ``profile``, and
        ``changed_files``.
        """
        raw_text = str(user_prompt or "")
        self._last_raw_user_prompt = raw_text
        self.capability_manager.mint_human_turn_token(raw_text)

        # Slash skills expand into the prompt. Forked skills would answer from a clean-room
        # specialist; here the Strategist runs them so it still owns the reply.
        slash_inv = resolve_slash_invocation(
            raw_text,
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bool(self.config.get("bare")),
            inline_skills=self._inline_skills,
            hermetic=self.hermetic_team,
        )
        prompt_text = slash_inv["expanded_prompt"] if slash_inv is not None else raw_text

        # A typed reply to a pending ask_user question answers it; the answer is also the
        # person's next message, so the Strategist reads it in its own words.
        if self.memory.is_suspended():
            self.memory.resolve_suspension(decision={"answer": prompt_text})

        self._turn_start_monotonic = time.monotonic()
        self._turn_user_task = prompt_text
        self.work_graph.append_user_spec(prompt_text)
        runs_before = len(self.gateway.completed_runs)
        tier1_before = len(self.work_graph.state.get("runs") or [])

        llm, model_spec = self.llm_builder(role="strategist")
        if callable(getattr(type(llm), "bind_stage", None)):
            llm.bind_stage(deadline_monotonic=None, has_draft_fn=None, ceiling_policy=ceiling_policy_from_config(self.config))
        turn_start_tree = snapshot_tree(self.cwd)
        tools = self.build_strategist_tools()
        self._last_execution_route = "hop0_interactive"
        self._last_verifier_tier = "none"

        self.memory.add_msg("user", prompt_text)

        orch_prompt = (
            str((self.team_config.get("orchestrator") or {}).get("system_prompt") or "").strip()
            if self.team_config
            else ""
        )
        disposition = orch_prompt or load_role_disposition(
            "strategist_interactive", cwd=self.cwd, home_dir=self.home_dir, zone1_frozen=True
        )
        role_spec = {"role": "strategist", "hop": 0, "disposition": disposition}
        zone2_text = (
            self._build_zone2_strategist_context("conversation")
            + "\n\n## Session Mode\n"
            + MODE_GUIDANCE[self.mode]
        )
        max_iters = list(self.config.get("hop_max_iterations") or [44, 44, 16, 8])[0]
        agent = self._make_hop0_agent(llm, model_spec, tools, role_spec, zone2_text, max_iters)
        # A clarifying question ends the turn; the next message answers it.
        agent.stop_on_suspend = True
        self.memory = agent(self.memory)

        def _changed_files():
            changes = tree_changes(self.cwd, turn_start_tree) if turn_start_tree else []
            paths = []
            for item in changes:
                path = item.get("path") if isinstance(item, dict) else str(item)
                clean = str(path or "").strip().lstrip("./")
                if clean and not is_project_meta_path(clean) and clean not in paths:
                    paths.append(clean)
            return paths

        def _verified_this_turn():
            for run in self.gateway.completed_runs[runs_before:]:
                if run["role"] == "verifier" and run["verdict"]["status"] == "passed":
                    return True
            for run in (self.work_graph.state.get("runs") or [])[tier1_before:]:
                if run.get("role") == "verifier_tier1" and run.get("status") == "passed":
                    return True
            return False

        # Completion gate: only edits made in this turn, never questions or read-only modes.
        gate_attempts = 0
        while (
            not is_read_only_mode(self.mode)
            and not self.memory.is_suspended()
            and not self._cancelled()
            and gate_attempts < int(max_gate_retries)
        ):
            changed = _changed_files()
            if not changed or _verified_this_turn():
                break
            gate_attempts += 1
            add_control_record(
                self.memory,
                "Files changed this turn (%s) without a fresh verifier status='passed' verdict. "
                "Dispatch a fresh 'verifier' specialist (and a 'debugger' if it fails) before you reply."
                % ", ".join(changed),
                "completion_gate",
            )
            self.memory = agent(self.memory)

        def _last_reply_text():
            last_msg = self.memory.last_asst_msg()
            if isinstance(last_msg, dict):
                return str(last_msg.get("content") or "")
            return str(last_msg or "")

        # The Strategist must speak last. A turn that ends on a tool call gets one nudge.
        final_reply = _last_reply_text()
        if not final_reply.strip() and not self.memory.is_suspended() and not self._cancelled():
            add_control_record(
                self.memory,
                "Write your reply to the person now, based on what you found and what the specialists reported.",
                "reply_now",
            )
            self.memory = agent(self.memory)
            final_reply = _last_reply_text()

        suspended_flag = bool(self.memory.is_suspended())
        if suspended_flag:
            # The question is the reply; record it as the Strategist's message so the
            # transcript, a resumed session, and the next turn's wire all show it.
            final_reply = str((self.memory.get_suspension() or {}).get("reason") or final_reply)
            if final_reply.strip() and final_reply != _last_reply_text():
                self.memory.add_msg("assistant", final_reply)
        elif self._cancelled() and not final_reply.strip():
            final_reply = "(Turn aborted.)"
        elif not final_reply.strip():
            # ThoughtFlow's LLM returns an empty result on a failed request and keeps the
            # reason in last_error; say so, or an unreachable model looks like a mute one.
            model_error = str(getattr(llm, "last_error", "") or "").strip()
            if model_error:
                final_reply = "(No reply: the model call to %s/%s failed: %s)" % (
                    model_spec.get("provider"),
                    model_spec.get("model"),
                    model_error,
                )
            else:
                final_reply = "(The Strategist ended the turn without a reply.)"

        for run in self.gateway.completed_runs[runs_before:]:
            if run["role"] == "verifier":
                self._last_verifier_tier = "tier2"
        if self._last_verifier_tier == "none":
            for run in (self.work_graph.state.get("runs") or [])[tier1_before:]:
                if run.get("role") == "verifier_tier1":
                    self._last_verifier_tier = "tier1"
        self._fold_strategist_stats(agent)

        changed_files = _changed_files()
        self.artifact_store.flush()
        summary = self.aggregate_metrics()
        if callable(self.emit_event):
            self.emit_event(redact_object({
                "type": "agent_settled",
                "session_id": self.session_id,
                "suspended": suspended_flag,
                "unverified_tasks": [],
                "metrics": summary,
                "mode": self.mode,
            }))

        stop_res = self.hook_bus.emit("before_stop", {"session_id": self.session_id, "route": self._last_execution_route})
        self.capability_manager.clear_human_turn_token()
        clean_reply = strip_internal_verdict_markers(final_reply)
        if stop_res.get("notes"):
            clean_reply = clean_reply + "\n\n[Hook Notes]\n" + "\n".join(stop_res["notes"])
        return {
            "reply": clean_reply,
            "route": "conversation",
            "execution_route": self._last_execution_route,
            "verifier_tier": self._last_verifier_tier,
            "suspended": suspended_flag,
            "unverified_tasks": [],
            "metrics": summary,
            "strategist_tools": [t.name for t in tools],
            "mode": self.mode,
            "profile": self.profile,
            "changed_files": changed_files,
        }

    def run_turn(self, user_prompt, max_gate_retries=2):
        """Run one full turn.

        In the ``interactive`` profile the Strategist owns the turn and the reply
        (``_run_interactive_turn``). In the ``eval`` profile this is the V4a turn exactly:
        Slash Skill, Single-Specialist Fast-Path, or ``Hop 0`` Thin Strategist.
        """
        if self.profile == "interactive":
            if callable(self.emit_event):
                self.emit_event({"type": "agent_start", "session_id": self.session_id})
            return self._run_interactive_turn(user_prompt, max_gate_retries=max_gate_retries)

        if callable(self.emit_event):
            self.emit_event({"type": "agent_start", "session_id": self.session_id})

        self._last_raw_user_prompt = str(user_prompt or "")
        # Mint a fresh one-turn human approval token ONLY from direct human input.
        self.capability_manager.mint_human_turn_token(self._last_raw_user_prompt)
        bare = bool(self.config.get("bare"))
        slash_inv = resolve_slash_invocation(
            user_prompt,
            cwd=self.cwd,
            home_dir=self.home_dir,
            trusted=self.trusted,
            bare=bare,
            inline_skills=self._inline_skills,
            hermetic=self.hermetic_team,
        )
        if slash_inv is not None:
            if slash_inv.get("context") == "fork":
                fork_role = slash_inv.get("agent") or "scout"
                if not self.agent_registry.has(fork_role):
                    fork_role = "scout"
                task_id = "T%d" % (len(self.work_graph.state.get("tasks") or {}) + 1)
                run_out = self.gateway.run_ephemeral_specialist(
                    {
                        "task_id": task_id,
                        "role": fork_role,
                        "objective": slash_inv["expanded_prompt"],
                        "allowed_paths": ["**"] if self.agent_registry.is_mutating(fork_role) else [],
                    },
                    parent_hop=0,
                    parent_role="strategist",
                    parent_task_id="root",
                )
                reply_txt = strip_internal_verdict_markers(
                    run_out.get("prose_reply") or run_out["verdict"].get("summary") or ""
                )
                self.memory.add_msg("user", str(user_prompt))
                self.memory.add_msg("assistant", reply_txt)
                self._last_execution_route = "skill_fork"
                self._last_verifier_tier = "none"
                self.artifact_store.flush()
                summary = self.aggregate_metrics()
                if callable(self.emit_event):
                    self.emit_event(redact_object({
                        "type": "agent_settled",
                        "session_id": self.session_id,
                        "suspended": False,
                        "unverified_tasks": [],
                        "metrics": summary,
                    }))
                return {
                    "reply": reply_txt,
                    "route": "skill_fork",
                    "execution_route": "skill_fork",
                    "verifier_tier": "none",
                    "suspended": False,
                    "unverified_tasks": [],
                    "metrics": summary,
                    "strategist_tools": [],
                }
            user_prompt = slash_inv["expanded_prompt"]

        self._turn_start_monotonic = time.monotonic()
        self._turn_user_task = str(user_prompt)
        self.work_graph.append_user_spec(user_prompt)
        llm, model_spec = self.llm_builder(role="strategist")
        # V4a Slice B: the routing call is one bounded call (pre-draft ceiling, trial deadline).
        if callable(getattr(type(llm), "bind_stage", None)):
            llm.bind_stage(deadline_monotonic=None, has_draft_fn=None, ceiling_policy=ceiling_policy_from_config(self.config))
        route_hint = classify_turn_routing(user_prompt, dm=self.dm, llm=llm, config=self.config)
        turn_start_tree = snapshot_tree(self.cwd)
        tools = self.build_strategist_tools()

        def _is_mem_suspended(mem):
            attr = getattr(mem, "is_suspended", False)
            return bool(attr() if callable(attr) else attr)

        # Single-Specialist Python Fast-Path (P4): bypass Hop 0 LLM orchestration ceremony on localized tasks.
        can_use_fast_path = (
            bool(self.config.get("force_strategist_delegation", True))
            and bool(self.config.get("enable_fast_path", True))
            and route_hint == "single_specialist"
            and not _is_mem_suspended(self.memory)
            and not (self.cancel_event is not None and self.cancel_event.is_set())
        )

        escalation_note = None
        if can_use_fast_path:
            fp_res = self._try_single_specialist_fast_path(user_prompt, turn_start_tree)
            if fp_res.get("handled"):
                final_reply = strip_internal_verdict_markers(fp_res.get("reply") or "")
                self.memory.add_msg("user", str(user_prompt))
                self.memory.add_msg("assistant", final_reply)
                self._last_execution_route = "fast_path"
                self._last_verifier_tier = str(fp_res.get("verifier_tier") or "tier1")
                self.artifact_store.flush()
                summary = self.aggregate_metrics()
                if callable(self.emit_event):
                    self.emit_event(redact_object({
                        "type": "agent_settled",
                        "session_id": self.session_id,
                        "suspended": False,
                        "unverified_tasks": [],
                        "metrics": summary,
                    }))
                return {
                    "reply": final_reply,
                    "route": route_hint,
                    "execution_route": self._last_execution_route,
                    "verifier_tier": self._last_verifier_tier,
                    "suspended": False,
                    "unverified_tasks": [],
                    "metrics": summary,
                    "strategist_tools": [t.name for t in tools],
                }
            escalation_note = fp_res.get("escalation_note")

        # Full Hop 0 Thin Strategist Loop (for planned_dag, direct_answer, monolithic-50k, or escalated fast-path).
        self._last_execution_route = "hop0_escalated" if escalation_note else "hop0"
        self._last_verifier_tier = "none"

        prompt_for_mem = str(user_prompt)
        if escalation_note:
            prompt_for_mem = (
                "%s\n\n[Fast-Path Escalation Context - prior specialist attempt needs orchestration/repair]:\n%s"
                % (user_prompt, escalation_note)
            )
        self.memory.add_msg("user", prompt_for_mem)

        hop_caps = list(self.config.get("hop_max_iterations") or [44, 44, 16, 8])
        max_iters = hop_caps[0]

        orch_prompt = (
            str((self.team_config.get("orchestrator") or {}).get("system_prompt") or "").strip()
            if self.team_config
            else ""
        )
        role_spec = {
            "role": "strategist",
            "hop": 0,
            "disposition": (
                orch_prompt
                or load_role_disposition("strategist", cwd=self.cwd, home_dir=self.home_dir, zone1_frozen=True)
                if self.config.get("force_strategist_delegation", True)
                else load_role_disposition("builder", cwd=self.cwd, home_dir=self.home_dir, zone1_frozen=True)
            ),
        }

        agent = self._make_hop0_agent(
            llm,
            model_spec,
            tools,
            role_spec,
            self._build_zone2_strategist_context(route_hint),
            max_iters,
        )

        self.memory = agent(self.memory)

        # Deterministic Root Completion Gate (enforced when force_strategist_delegation is True).
        gate_attempts = 0
        while (
            self.config.get("force_strategist_delegation", True)
            and not _is_mem_suspended(self.memory)
            and not (self.cancel_event is not None and self.cancel_event.is_set())
            and gate_attempts < int(max_gate_retries)
        ):
            unverified = self.work_graph.unverified_mutating_tasks()
            changed_since_turn = tree_changes(self.cwd, turn_start_tree) if turn_start_tree else []
            any_passed_verifier = any(
                (r["role"] == "verifier" and r["verdict"]["status"] == "passed")
                for r in self.gateway.completed_runs
            ) or any(
                r.get("role") == "verifier_tier1" and r.get("status") == "passed"
                for r in (self.work_graph.state.get("runs") or [])
            )
            if not unverified and (not changed_since_turn or any_passed_verifier):
                break

            gate_attempts += 1
            pending_ids = [t["id"] for t in unverified] or ["workspace_delta"]
            mut_files = []
            for t in unverified:
                for p in t.get("mutated_paths") or []:
                    p_str = p.get("path") if isinstance(p, dict) else str(p)
                    if p_str and p_str not in mut_files:
                        mut_files.append(p_str)
            for p in changed_since_turn:
                p_str = p.get("path") if isinstance(p, dict) else str(p)
                if p_str and p_str not in mut_files:
                    mut_files.append(p_str)

            gate_msg = (
                "[Completion Gate Blocked] Mutating tasks %s modified files (%s) without a fresh "
                "'verifier' status='passed' verdict. Dispatch a fresh 'verifier' specialist (and 'debugger' "
                "if verification fails) before concluding your response."
                % (", ".join(pending_ids), ", ".join(mut_files) or "workspace")
            )
            # Eval profile: same model-visible text as V4a, tagged as a control record.
            add_control_record(self.memory, gate_msg, "completion_gate", interactive=False)
            self.memory = agent(self.memory)

        if any(r["role"] == "verifier" for r in self.gateway.completed_runs):
            self._last_verifier_tier = "tier2"
        elif any(r.get("role") == "verifier_tier1" for r in (self.work_graph.state.get("runs") or [])):
            self._last_verifier_tier = "tier1"

        self._fold_strategist_stats(agent)

        last_msg = self.memory.last_asst_msg()
        if isinstance(last_msg, dict):
            final_reply = str(last_msg.get("content") or "")
        else:
            final_reply = str(last_msg or "")
        if not final_reply.strip() and self.gateway.completed_runs:
            for prev_run in reversed(self.gateway.completed_runs):
                cand_txt = str(prev_run.get("prose_reply") or (prev_run.get("verdict") or {}).get("summary") or "").strip()
                if cand_txt:
                    final_reply = cand_txt
                    break
        still_unverified = (
            self.work_graph.unverified_mutating_tasks()
            if self.config.get("force_strategist_delegation", True)
            else []
        )

        self.artifact_store.flush()
        suspended_flag = _is_mem_suspended(self.memory)
        summary = self.aggregate_metrics()
        if callable(self.emit_event):
            self.emit_event(redact_object({
                "type": "agent_settled",
                "session_id": self.session_id,
                "suspended": suspended_flag,
                "unverified_tasks": [t["id"] for t in still_unverified],
                "metrics": summary,
            }))

        stop_res = self.hook_bus.emit("before_stop", {"session_id": self.session_id, "route": self._last_execution_route})
        self.capability_manager.clear_human_turn_token()
        clean_reply = strip_internal_verdict_markers(final_reply)
        if stop_res.get("notes"):
            clean_reply = clean_reply + "\n\n[Hook Notes]\n" + "\n".join(stop_res["notes"])
        return {
            "reply": clean_reply,
            "route": route_hint,
            "execution_route": self._last_execution_route,
            "verifier_tier": self._last_verifier_tier,
            "suspended": suspended_flag,
            "unverified_tasks": still_unverified,
            "metrics": summary,
            "strategist_tools": [t.name for t in tools],
        }

    def aggregate_metrics(self):
        """Aggregate token, cache, peak-cap compliance, route, and specialist run metrics across all hops."""
        runs = list(self.gateway.completed_runs)
        total_prompt = int(self.strategist_stats["prompt_tokens"])
        total_comp = int(self.strategist_stats["completion_tokens"])
        total_cached = int(self.strategist_stats["cached_tokens"])
        total_cost = float(self.strategist_stats["cost_usd"])
        max_peak = int(self.strategist_stats["peak_tokens"])
        cap = int(self.config.get("per_agent_context_cap_tokens") or 50000)

        for r in runs:
            st = r.get("stats") or {}
            total_prompt += int(st.get("prompt_tokens") or 0)
            total_comp += int(st.get("completion_tokens") or 0)
            total_cached += int(st.get("cached_tokens") or 0)
            total_cost += float(st.get("cost_usd") or 0.0)
            if int(st.get("peak_tokens") or 0) > max_peak:
                max_peak = int(st["peak_tokens"])

        return {
            "execution_route": self._last_execution_route,
            "verifier_tier": self._last_verifier_tier,
            "strategist_stats": dict(self.strategist_stats),
            "specialist_runs": len(runs),
            "roles_invoked": [r["role"] for r in runs],
            "max_hop_used": max([0] + [int(r.get("hop") or 0) for r in runs]),
            "total_prompt_tokens": total_prompt,
            "total_completion_tokens": total_comp,
            "total_cached_tokens": total_cached,
            "cache_hit_ratio": round(float(total_cached) / float(total_prompt), 4) if total_prompt > 0 else 0.0,
            "max_agent_peak_tokens": max_peak,
            "per_agent_cap_tokens": cap,
            "cap_compliant": bool(max_peak <= cap),
            "total_cost_usd": round(total_cost, 6),
        }
