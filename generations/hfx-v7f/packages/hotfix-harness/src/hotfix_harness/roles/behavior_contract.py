"""V7f Behavior Contract: a runnable acceptance check written from the spec before the build.

The hypothesis. On local-tier tasks, a small executable contract written from the
task text *before* any implementation exists is a better completion signal than the
one-call Completion Critic. A failing assertion buys one focused warm repair, and a
passing contract closes the turn without the critic, the Lane A bounce, or a debugger.

The mechanism, in three steps that the Strategist wires in ``roles/strategist.py``:

1. ``prepare_behavior_contract`` (before the builder runs). The dormant
   ``acceptance_author`` role writes ONE script (``/tmp/behavior_contract.py``, which
   maps to ``<scratch>/behavior_contract.py``) that checks one to three behaviors the
   task states. The script is run once against the UNCHANGED workspace and classified.
   Only a contract that fails there (``status == "valid"``) is allowed to close the turn,
   because a contract that already passes cannot tell a finished build from an empty one.
2. The builder runs exactly as in V7A.
3. ``close_with_behavior_contract`` (inside ``run_verify_repair_rounds``, in the branch
   where Tier-1 passed). Run the contract on the candidate. Pass: done. Fail: one warm
   repair with the failing output, guarded by the same rollback idea V7A uses for
   repairs (never keep a repair that makes things worse).

With the kill switch ``enable_behavior_contract=False``, or when the contract is missing
or not ``valid``, ``run_verify_repair_rounds`` follows the V7A path byte for byte.

This module imports only the standard library at the top level. Helpers from
``roles.strategist`` and its neighbors are imported inside functions, which avoids an
import cycle (``strategist`` imports this module lazily too).

Telemetry events. ``hotfix_behavior_contract`` (with ``status``) after authoring. Then exactly
one of two outcomes per eligible-or-not mutating turn:

- ``hotfix_behavior_contract_close`` (with ``tier``): the contract closed the turn.
- ``hotfix_behavior_contract_fallback`` (with ``reason``): the contract was abandoned and the
  turn closes the V7A way. Reasons: ``kill_switch``, ``lane_not_eligible``, ``no_author_role``,
  ``host_cannot_run_checks``, ``author_failed``, ``invalid_contract``, ``validator_rejected``,
  ``env_blocked``, ``budget``, ``tier1_not_passed``, ``no_mutation``.

The author may write ``behavior_contract.py`` (what the objective asks for) or
``acceptance_probe.py`` (what the built-in role prompt still says). Both names are accepted,
in that order, and nothing else is looked at. The name that was used is recorded as
``source_file`` on the result and on the ``hotfix_behavior_contract`` event.
"""

import ast
import os
import re
import sys
import tempfile
import time

# Final line the contract script prints, for example ``CONTRACT_RESULT passed=2 failed=1``.
_RESULT_RE = re.compile(r"CONTRACT_RESULT\s+passed=(\d+)\s+failed=(\d+)")
# First line of a missing-import traceback, used to tell a missing dependency from a missing target.
_MISSING_MODULE_RE = re.compile(r"ModuleNotFoundError: No module named '([\w\.]+)'")
# Exception class on the last line of a traceback.
_LAST_EXCEPTION_RE = re.compile(r"^([A-Za-z_][\w\.]*)(?::|$)")

# Failures that mean "the thing the task asks for does not exist yet", which is what an
# honest contract written before the build should hit.
_MISSING_TARGET_ERRORS = ("ModuleNotFoundError", "ImportError", "AttributeError")

# Directories never searched when asking "does module X exist in this workspace".
_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", ".hotfix", ".tfc"})

# Token and time floors below which a repair is not worth starting (mirrors the V7A debugger guard).
_MIN_REPAIR_TOKENS = 4000

# Verbatim author objective. The body of the contract rules is part of the experiment, so
# it is a module constant and tests pin it.
AUTHOR_OBJECTIVE_TEMPLATE = (
    "## Verbatim Task Specification\n"
    "{task}\n"
    "\n"
    "## Your job\n"
    "Write ONE self-contained Python file at /tmp/behavior_contract.py that checks 1 to 3 observable behaviors this task requires.\n"
    "Rules:\n"
    "1. Above every check, quote in a comment the sentence or example from the task it comes from.\n"
    "2. Assert only behavior the task states or shows in an example. If an expected value is not stated, do not assert it.\n"
    "3. Import the code under test the way the task names it.\n"
    "4. Do not open, copy, or imitate existing test files.\n"
    "5. Put each check in its own function, run them all, count passes and failures, print each failure's traceback,\n"
    "   print exactly one final line \"CONTRACT_RESULT passed=<n> failed=<m>\", and exit 1 if any check failed, else 0."
)


def resolve_close_lane(gateway, lane):
    """Return the workspace lane the close step should use.

    A non-empty ``lane`` is returned unchanged (the fast path already knows it). An empty
    lane, which is what interactive and ``run_verified_build_workflow`` callers pass,
    is resolved the same way the fast path resolves it: probe the workspace and take the
    first element of ``select_workspace_lane(...)``.

    Example: ``resolve_close_lane(gw, "B") == "B"``; ``resolve_close_lane(gw, "")`` on a small
    workspace returns ``"A"``.
    """
    if lane:
        return lane
    from hotfix_harness.roles.specialists import probe_workspace_environment
    from hotfix_harness.roles.strategist import select_workspace_lane

    env_info = probe_workspace_environment(gateway.cwd) if gateway.cwd else {}
    resolved = select_workspace_lane(env_info, True, gateway.config)
    return resolved[0]


def _host_can_run_checks(gateway):
    """Return True when the host can execute a plain Python script against this workspace.

    This is the exact runnable rule ``_run_blind_acceptance_author_probe`` uses: a
    ``tb_exec`` container wrapper counts as runnable, otherwise the host must have no
    unbuilt native extension, no import error, and no required external service.
    """
    from hotfix_harness.roles.specialists import probe_workspace_environment

    env_info = probe_workspace_environment(gateway.cwd) if gateway.cwd else {}
    if env_info.get("has_tb_exec"):
        return True
    return bool(
        not env_info.get("has_unbuilt_native_ext")
        and not env_info.get("host_import_error")
        and not env_info.get("requires_external_services")
    )


def ineligible_reason(gateway, lane):
    """Return why this turn cannot use a behavior contract, or ``""`` when it can.

    Checked in this order, and the first failure wins: ``kill_switch`` (``enable_behavior_contract``
    is off), ``lane_not_eligible`` (``lane`` is not in ``behavior_contract_lanes``),
    ``no_author_role`` (the registry is missing or lacks ``acceptance_author``; gateways built
    without a registry, such as scripted tests, simply opt out), ``host_cannot_run_checks``.
    """
    cfg = gateway.config or {}
    if not bool(cfg.get("enable_behavior_contract", True)):
        return "kill_switch"
    if str(lane or "") not in [str(x) for x in (cfg.get("behavior_contract_lanes") or [])]:
        return "lane_not_eligible"
    registry = getattr(gateway, "agent_registry", None)
    if registry is None or not registry.has("acceptance_author"):
        return "no_author_role"
    if not _host_can_run_checks(gateway):
        return "host_cannot_run_checks"
    return ""


def contract_eligible(gateway, lane):
    """Return True when this turn should author and close with a behavior contract.

    All of these must hold: the kill switch ``enable_behavior_contract`` is on, ``lane`` is
    in ``behavior_contract_lanes``, the registry has the ``acceptance_author`` role, and the
    host can run a Python check. ``ineligible_reason`` says which one failed.
    """
    return ineligible_reason(gateway, lane) == ""


def emit_contract_fallback(gateway, task_id, reason, **extra):
    """Emit ``hotfix_behavior_contract_fallback``: the turn closes the V7A way, and ``reason`` says why.

    Callers guarantee this runs at most once per turn (see ``resolve_unused_contract`` for the
    contract-in-hand cases). ``extra`` adds context fields such as ``lane`` or ``status``.
    """
    payload = {"type": "hotfix_behavior_contract_fallback", "task_id": task_id, "reason": reason}
    payload.update(extra)
    gateway._emit(payload)


def resolve_unused_contract(gateway, contract, task_id, reason):
    """Emit the fallback event for a valid contract that never closed the turn.

    Does nothing for ``None``, for a contract that is not ``valid`` (its fallback was already
    emitted when it was authored), or for one already resolved by a close or an earlier fallback.
    Marks the contract resolved so the single-event guarantee holds across the several places a
    turn can end (no mutation, Tier-1 never passing, time guard, kill switch).
    """
    if not isinstance(contract, dict) or not contract.get("valid") or contract.get("resolved"):
        return
    contract["resolved"] = True
    emit_contract_fallback(gateway, task_id, reason, status=contract.get("status", ""))


def _workspace_has_module(cwd, top_name):
    """Return True when ``top_name.py`` or a directory ``top_name/`` exists under ``cwd``.

    The walk is bounded (it skips vendored and cache directories and stops after a few
    thousand entries) because it only answers "is this import a missing dependency or a
    module the workspace owns".
    """
    if not cwd or not os.path.isdir(cwd):
        return False
    seen = 0
    for root, dirs, files in os.walk(cwd):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        if top_name in dirs or ("%s.py" % top_name) in files:
            return True
        seen += len(dirs) + len(files)
        if seen > 5000:
            break
    return False


def _count_check_functions(path):
    """Return how many top-level functions the contract file defines (at least 1).

    A contract that crashes before printing ``CONTRACT_RESULT`` has failed every check it
    holds. This count stands in for "every check", so a crash is never mistaken for an
    improvement over a partial failure when the repair guard compares failure counts.
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
    except (OSError, SyntaxError, ValueError):
        return 1
    count = 0
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name != "main":
            count += 1
    return max(1, count)


def _last_exception_name(output):
    """Return the exception class named on the last traceback line of ``output`` ('' if none)."""
    lines = [line.strip() for line in str(output or "").splitlines() if line.strip()]
    for line in reversed(lines):
        match = _LAST_EXCEPTION_RE.match(line)
        if match and ("Error" in match.group(1) or "Exception" in match.group(1)):
            return match.group(1).rsplit(".", 1)[-1]
    return ""


def classify_contract_run(rc, output, cwd, task_text=""):
    """Classify the first run of a contract against the unchanged workspace.

    Returns ``(status, passed_n, failed_n)`` where ``status`` is one of ``not_discriminating``,
    ``env_blocked``, ``invalid_probe``, or ``valid`` (``probe_file_not_written`` and compile
    failures are decided earlier, by the caller). The rules:

    - A ``CONTRACT_RESULT`` line decides it. Zero checks, or a nonzero exit with no failures,
      is ``invalid_probe``. Exit 0 with no failures is ``not_discriminating`` (it passes on code
      that has not been built yet, so it cannot tell done from not done). Any failures is ``valid``.
    - No result line and a timeout, launch failure, or exit 0 is ``invalid_probe``.
    - No result line and ``ModuleNotFoundError`` for a module that exists nowhere in the workspace
      is ``env_blocked`` (a missing third-party dependency), unless the task text itself names that
      module. A module the task names is a target the build is meant to create, so it is ``valid``.
    - No result line and an ``ImportError`` or ``AttributeError`` is ``valid``: the module or
      function under test does not exist yet, which is exactly what a pre-build contract should hit.
    - Any other crash before a result line (a typo inside the contract itself) is ``invalid_probe``.
    """
    text = str(output or "")
    matches = _RESULT_RE.findall(text)
    if matches:
        passed_n, failed_n = int(matches[-1][0]), int(matches[-1][1])
        if passed_n + failed_n == 0:
            return "invalid_probe", passed_n, failed_n
        if failed_n > 0:
            return "valid", passed_n, failed_n
        if rc == 0:
            return "not_discriminating", passed_n, failed_n
        return "invalid_probe", passed_n, failed_n

    if rc in (0, 124, 127):
        return "invalid_probe", 0, 0

    missing = _MISSING_MODULE_RE.search(text)
    if missing:
        top_name = missing.group(1).split(".")[0]
        named_by_task = re.search(r"\b%s\b" % re.escape(top_name), str(task_text or "")) is not None
        if not named_by_task and not _workspace_has_module(cwd, top_name):
            return "env_blocked", 0, 0
    if _last_exception_name(text) in _MISSING_TARGET_ERRORS:
        return "valid", 0, 0
    return "invalid_probe", 0, 0


# The two file names the author may use, in lookup order. The objective asks for the first;
# the built-in ``acceptance_author`` role prompt (which we do not edit) asks for the second.
CONTRACT_FILE_NAMES = ("behavior_contract.py", "acceptance_probe.py")


def _adopt_contract_file(scratch_dir):
    """Find the author's file in ``scratch_dir`` and make sure it ends up as ``behavior_contract.py``.

    Looks at ``behavior_contract.py`` first, then ``acceptance_probe.py``, and nothing else.
    When only the latter exists it is renamed to ``behavior_contract.py`` so the rest of the
    mechanism (and the V7A acceptance probe, which owns ``acceptance_probe.py``) sees one
    unambiguous contract. Returns the name that was found (``""`` when neither exists). If the
    rename fails the original file is left in place and the caller runs it from there.
    """
    for name in CONTRACT_FILE_NAMES:
        found = os.path.join(scratch_dir, name)
        if not os.path.isfile(found):
            continue
        if name != CONTRACT_FILE_NAMES[0]:
            try:
                os.replace(found, os.path.join(scratch_dir, CONTRACT_FILE_NAMES[0]))
            except OSError:
                pass
        return name
    return ""


def _fallback_reason_for_status(status, budget_spent):
    """Map a failed authoring ``status`` to the fallback ``reason`` string.

    ``probe_file_not_written`` is ``budget`` when the author's wall or token allowance ran out
    (``budget_spent``), otherwise ``author_failed``. ``invalid_probe`` is ``invalid_contract``,
    ``not_discriminating`` is ``validator_rejected``, and ``env_blocked`` stays as it is.
    """
    if status == "probe_file_not_written":
        return "budget" if budget_spent else "author_failed"
    if status == "invalid_probe":
        return "invalid_contract"
    if status == "not_discriminating":
        return "validator_rejected"
    return status


def author_behavior_contract(gateway, task_id, task_text, plan):
    """Author the behavior contract before any edit, run it on the unchanged workspace, classify it.

    Runs the ``acceptance_author`` role with a scratch-only lease, under a small budget:
    wall is ``min(behavior_contract_max_wall_s, behavior_contract_wall_ratio * plan total)``
    (just the cap when the turn has no wall budget) and tokens are ``behavior_contract_max_tokens``
    counted from what the trial has already spent, clipped to the build stage token cap.

    Returns ``{"valid", "status", "path", "baseline_failed", "baseline_passed",
    "output_prefix", "source_file", "run_record"}``. ``valid`` is True only for ``status == "valid"``:
    the contract exists, compiles, and fails on the unchanged code. ``source_file`` names the file
    the author wrote (``behavior_contract.py`` or ``acceptance_probe.py``, see ``_adopt_contract_file``).
    Emits ``hotfix_behavior_contract`` and, when the contract is unusable, one
    ``hotfix_behavior_contract_fallback``.
    """
    from hotfix_harness.config import trial_tokens_used
    from hotfix_harness.roles.stage_clock import stage_deadline, stage_token_cap
    from hotfix_harness.roles.strategist import _run_readonly_check_cmd
    from hotfix_harness.tools.common import resolve_scratch_root

    cfg = gateway.config or {}
    scratch_dir = resolve_scratch_root(config=cfg)
    if not scratch_dir:
        scratch_dir = os.path.join(tempfile.gettempdir(), "hotfix_behavior_%s" % task_id)
    os.makedirs(scratch_dir, exist_ok=True)
    path = os.path.join(scratch_dir, "behavior_contract.py")

    # A stale file from an earlier turn would be mistaken for this turn's contract, under
    # either accepted name.
    for stale_name in CONTRACT_FILE_NAMES:
        stale_path = os.path.join(scratch_dir, stale_name)
        if os.path.exists(stale_path):
            try:
                os.remove(stale_path)
            except OSError:
                pass

    # Wall: the smaller of the absolute cap and a share of the whole turn.
    wall_s = float(cfg.get("behavior_contract_max_wall_s", 45))
    plan_total = (plan or {}).get("budget_s")
    if plan_total:
        wall_s = min(wall_s, float(cfg.get("behavior_contract_wall_ratio", 0.08)) * float(plan_total))
    deadline = time.monotonic() + wall_s
    build_deadline = stage_deadline(plan, "build")
    if build_deadline is not None:
        deadline = min(deadline, build_deadline)

    # Tokens: an allowance on top of what is already spent, never past the build stage cap.
    token_limit = trial_tokens_used(cfg) + int(cfg.get("behavior_contract_max_tokens", 40000))
    build_token_cap = stage_token_cap(plan, "build")
    if build_token_cap is not None:
        token_limit = min(token_limit, build_token_cap)

    # The author's lease is scratch only; pointing scratch_root at our directory is what makes
    # the role's /tmp/behavior_contract.py land at ``path``.
    old_config = gateway.config
    gateway.config = dict(cfg, scratch_root=scratch_dir)
    try:
        author_out = gateway.run_ephemeral_specialist(
            {
                "task_id": "%s_contract" % task_id,
                "role": "acceptance_author",
                "objective": AUTHOR_OBJECTIVE_TEMPLATE.format(task=str(task_text or "").strip()),
                "allowed_paths": ["@scratch/**"],
                "acceptance_checks": ["Write /tmp/behavior_contract.py matching the task specification."],
            },
            parent_hop=0,
            parent_role="strategist",
            parent_task_id=task_id,
            deadline_monotonic=deadline,
            token_limit=token_limit,
            stage="behavior_contract",
            max_iterations_override=int(cfg.get("behavior_contract_max_iters", 4)),
        )
    finally:
        gateway.config = old_config

    result = {
        "valid": False,
        "status": "probe_file_not_written",
        "path": path,
        "baseline_failed": 0,
        "baseline_passed": 0,
        "output_prefix": "",
        "source_file": "",
        "run_record": author_out,
    }

    source_file = _adopt_contract_file(scratch_dir)
    result["source_file"] = source_file
    if source_file:
        # ``_adopt_contract_file`` leaves the contract at ``path`` unless a rename failed.
        if not os.path.isfile(path):
            path = os.path.join(scratch_dir, source_file)
            result["path"] = path

        # ``compile`` checks syntax in memory, so no bytecode file is written next to the contract.
        try:
            with open(path, "r", encoding="utf-8") as handle:
                compile(handle.read(), path, "exec")
            compiles = True
        except (SyntaxError, OSError, ValueError) as exc:
            compiles = False
            result["status"] = "invalid_probe"
            result["output_prefix"] = str(exc)[:240]

        if compiles:
            rc, output = _run_readonly_check_cmd(
                gateway.cwd,
                [sys.executable, path],
                use_shell=False,
                timeout_s=int(cfg.get("behavior_contract_run_timeout_s", 20)),
            )
            status, passed_n, failed_n = classify_contract_run(rc, output, gateway.cwd, task_text=task_text)
            if status == "valid" and failed_n == 0:
                # A crash on a missing target: every check in the file is failing.
                failed_n = _count_check_functions(path)
            result["status"] = status
            result["valid"] = status == "valid"
            result["baseline_failed"] = failed_n
            result["baseline_passed"] = passed_n
            result["output_prefix"] = str(output or "").strip()[:240]

    gateway._emit({
        "type": "hotfix_behavior_contract",
        "task_id": task_id,
        "status": result["status"],
        "valid": result["valid"],
        "baseline_failed": result["baseline_failed"],
        "baseline_passed": result["baseline_passed"],
        "output_prefix": result["output_prefix"],
        "source_file": result["source_file"],
    })

    # An unusable contract means the turn closes the V7A way. Say so once, with the reason.
    if not result["valid"]:
        budget_spent = time.monotonic() >= deadline or trial_tokens_used(cfg) >= token_limit
        emit_contract_fallback(
            gateway,
            task_id,
            _fallback_reason_for_status(result["status"], budget_spent),
            status=result["status"],
            source_file=result["source_file"],
        )
    return result


def prepare_behavior_contract(gateway, task_id, task_text, plan, lane=""):
    """Author a contract when this turn is eligible, else emit a fallback event and return ``None``.

    The single pre-build hook shared by the fast path (which knows its lane) and
    ``run_verified_build_workflow`` (which passes ``""`` and lets ``resolve_close_lane`` decide).
    The kill switch is checked first so a disabled generation never probes the workspace.
    The caller keeps the result in a local variable and passes it to ``run_verify_repair_rounds``.
    """
    cfg = gateway.config or {}
    if not bool(cfg.get("enable_behavior_contract", True)):
        emit_contract_fallback(gateway, task_id, "kill_switch")
        return None
    resolved_lane = resolve_close_lane(gateway, lane)
    reason = ineligible_reason(gateway, resolved_lane)
    if reason:
        # One event per mutating turn, so lane B/C/T turns are visible without being noisy.
        emit_contract_fallback(gateway, task_id, reason, lane=str(resolved_lane or ""))
        return None
    return author_behavior_contract(gateway, task_id, task_text, plan)


def run_behavior_contract(gateway, contract):
    """Run the contract against the current workspace and count its checks.

    Returns ``{"passed", "passed_n", "failed_n", "output"}``. ``passed`` needs exit code 0,
    a parsed ``CONTRACT_RESULT`` line, at least one passing check, and ``failed_n == 0``.
    A run with no result line (crash, timeout) counts every check as failed, so a repair that
    breaks imports reads as worse than one that fails a single assertion.
    """
    from hotfix_harness.roles.strategist import _run_readonly_check_cmd

    cfg = gateway.config or {}
    path = contract["path"]
    rc, output = _run_readonly_check_cmd(
        gateway.cwd,
        [sys.executable, path],
        use_shell=False,
        timeout_s=int(cfg.get("behavior_contract_run_timeout_s", 20)),
    )
    matches = _RESULT_RE.findall(str(output or ""))
    if matches:
        passed_n, failed_n = int(matches[-1][0]), int(matches[-1][1])
        parsed = True
    else:
        passed_n, failed_n = 0, _count_check_functions(path)
        parsed = False
    passed = bool(rc == 0 and parsed and failed_n == 0 and passed_n > 0)
    return {
        "passed": passed,
        "passed_n": passed_n,
        "failed_n": failed_n,
        "output": str(output or "").strip()[:1500],
    }


def _emit_close(gateway, contract, task_id, tier, passed, repairs_used, result):
    """Emit ``hotfix_behavior_contract_close`` with the final tier and counts, and mark the contract resolved."""
    contract["resolved"] = True
    gateway._emit({
        "type": "hotfix_behavior_contract_close",
        "task_id": task_id,
        "tier": tier,
        "passed": passed,
        "repairs_used": repairs_used,
        "passed_n": result["passed_n"],
        "failed_n": result["failed_n"],
    })


def close_with_behavior_contract(gateway, contract, warm_handle, plan, tier1_fn, task_id, base_tree):
    """Close the turn on the behavior contract, with up to ``behavior_contract_max_repairs`` warm repairs.

    ``tier1_fn`` is a zero-argument callable returning a Tier-1 result dict (the caller's
    ``_tier1``). ``base_tree`` is accepted for symmetry with the caller (which recomputes the
    mutated paths against it); rollbacks restore the snapshot taken just before each repair.

    Returns ``{"passed", "tier", "runs", "rolled_back"}`` where ``tier`` is one of
    ``contract_verified``, ``contract_verified_after_repair``, ``contract_repair_rolled_back``,
    or ``contract_failed``. Only the first two are passes. A failed or rolled-back close is
    reported as not passed, because the evidence still shows a failing requirement.
    """
    from hotfix_harness.graph.undo import restore_tree, snapshot_tree
    from hotfix_harness.config import trial_tokens_used
    from hotfix_harness.roles.stage_clock import remaining_after, remaining_tokens_after, stage_token_cap

    cfg = gateway.config or {}
    max_repairs = max(0, int(cfg.get("behavior_contract_max_repairs", 1)))
    min_repair_s = float(cfg.get("min_verifier_seconds", 15))
    warm_iters = int(cfg.get("warm_tier1_repair_max_iters", 6))
    runs = []

    result = run_behavior_contract(gateway, contract)
    if result["passed"]:
        _emit_close(gateway, contract, task_id, "contract_verified", True, 0, result)
        return {"passed": True, "tier": "contract_verified", "runs": runs, "rolled_back": False}

    repairs_used = 0
    for _attempt in range(max_repairs):
        # A repair needs the builder's warm context and enough wall and tokens to finish.
        if warm_handle is None:
            break
        left_s = remaining_after(plan)
        tokens_left = remaining_tokens_after(plan, trial_tokens_used(cfg))
        if left_s is not None and left_s < min_repair_s:
            break
        if tokens_left is not None and tokens_left < _MIN_REPAIR_TOKENS:
            break

        # Remember where we stood so a worse repair can be undone.
        pre_tree = snapshot_tree(gateway.cwd) if gateway.cwd else None
        pre_failed = result["failed_n"]
        pre_t1_passed = bool(tier1_fn().get("passed"))

        repair_prompt = (
            "A behavior contract written from the task specification fails on your change.\n"
            "Contract output:\n%s\n\n"
            "Make those checks pass without editing the contract file, keep every behavior that "
            "already works, run a check that shows the fix, then give your final summary."
            % result["output"]
        )
        warm_kwargs = {
            "max_extra_iters": warm_iters,
            "deadline_monotonic": (plan or {}).get("end"),
            "stage": "repair",
        }
        token_cap = stage_token_cap(plan, "verify")
        if token_cap is not None:
            warm_kwargs["token_limit"] = token_cap
        warm_out = gateway.continue_warm_specialist(warm_handle, repair_prompt, **warm_kwargs)
        if warm_out is None:
            break
        repairs_used += 1
        runs.append(warm_out)

        # Guard 1: a repair never keeps a Tier-1 regression.
        t1_after = tier1_fn()
        if pre_t1_passed and not bool(t1_after.get("passed")):
            if pre_tree and gateway.cwd:
                restore_tree(gateway.cwd, pre_tree)
            _emit_close(gateway, contract, task_id, "contract_repair_rolled_back", False, repairs_used, result)
            return {"passed": False, "tier": "contract_repair_rolled_back", "runs": runs, "rolled_back": True}

        result = run_behavior_contract(gateway, contract)
        if result["passed"]:
            _emit_close(gateway, contract, task_id, "contract_verified_after_repair", True, repairs_used, result)
            return {"passed": True, "tier": "contract_verified_after_repair", "runs": runs, "rolled_back": False}

        # Guard 2: a repair never keeps a higher contract failure count.
        if result["failed_n"] > pre_failed:
            if pre_tree and gateway.cwd:
                restore_tree(gateway.cwd, pre_tree)
            _emit_close(gateway, contract, task_id, "contract_repair_rolled_back", False, repairs_used, result)
            return {"passed": False, "tier": "contract_repair_rolled_back", "runs": runs, "rolled_back": True}

    _emit_close(gateway, contract, task_id, "contract_failed", False, repairs_used, result)
    return {"passed": False, "tier": "contract_failed", "runs": runs, "rolled_back": False}
