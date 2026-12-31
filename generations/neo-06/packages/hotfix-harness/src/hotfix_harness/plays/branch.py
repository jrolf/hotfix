"""Start an independent second attempt when doubt crosses the tier threshold.

The primary keeps working in the real workspace. The second gets the original
request, a pristine copy of the workspace, and no earlier conversation. The
kernel only calls the two hooks this module attaches.
"""

import os
import threading
import time

from hotfix_harness.config import is_unscoped_workspace
from hotfix_harness.neo.agent import make_land_state, new_agent, new_artifact_state, run_agent
from hotfix_harness.neo.clock import new_clock_state
from hotfix_harness.neo.workspace_cache import (
    CACHE_FILE_BYTES,
    CACHE_FILE_COUNT,
    CACHE_SKIP_DIRS,
    CACHE_TOTAL_BYTES,
    walk_workspace,
)
from hotfix_harness.plays.doubt import doubt_now, new_doubt_state, note_close, note_step
from hotfix_harness.plays.isolate import IsolatedCopy


WRITE_TOOLS = ("file_edit", "file_write", "edit", "write")
ATTEMPT_WAIT_S = 600
# Branch copies reuse the cache caps so a second attempt cannot slurp a
# tree the cache itself refused to hold.
SNAPSHOT_SKIP_DIRS = CACHE_SKIP_DIRS
SNAPSHOT_FILE_BYTES = CACHE_FILE_BYTES
SNAPSHOT_TOTAL_BYTES = CACHE_TOTAL_BYTES
SNAPSHOT_FILE_COUNT = CACHE_FILE_COUNT


def attach(session, rt, message, system_text):
    """Attach the doubt hooks when the profile can branch, and return the turn state.

    The turn path never walks or reads the workspace. A greeting returns
    whether or not the session cache has finished. When branching is on, a
    background capture of turn-start bytes starts here and is consulted only
    if a second attempt actually starts.
    """
    policy = rt.get("policy") or {}
    threshold = float(policy.get("branch_threshold") or 2.0)
    enabled = threshold <= 1.0
    snapshot = {}
    frozen = False
    cache = getattr(session, "workspace_cache", None)
    if enabled and cache is not None and cache.complete:
        if os.path.realpath(cache.cwd) == os.path.realpath(session.cwd):
            snapshot = cache.bodies()
            frozen = True
    state = {
        "enabled": enabled,
        "threshold": threshold,
        "request": str(message or ""),
        "system_text": system_text,
        "doubt": new_doubt_state(),
        "attempts": [],
        "started": False,
        "not_affordable": False,
        "not_possible": "",
        "snapshot": snapshot,
        "frozen": frozen,
        "primary_reply": "",
        "primary_result": None,
    }
    rt["branch_state"] = state
    if not state["enabled"]:
        return state
    rt["freeze_branch_snapshot"] = lambda: freeze_turn_snapshot(session, state)
    rt["after_step"] = lambda agent, runtime, facts: after_owner_step(session, runtime, state, agent, facts)
    rt["before_reply"] = lambda agent, runtime: before_owner_reply(session, runtime, state, agent)
    return state


def after_owner_step(session, rt, state, agent, facts):
    """Update doubt from one owner step and maybe start a second."""
    step_facts = _facts_from_calls(rt, facts.get("calls") or [])
    note_step(state["doubt"], step_facts)
    policy = rt.get("policy") or {}
    # Parallel is the default. When it is off, the second waits until the
    # primary has stopped, which is the before-reply hook. The token gate
    # still runs here, because a budget stop can skip that later hook.
    if policy.get("branch_parallel", True):
        _maybe_start(session, rt, state, facts.get("step") or 0)
    else:
        _maybe_start(session, rt, state, facts.get("step") or 0, start=False)


def before_owner_reply(session, rt, state, agent):
    """Add close facts, maybe start a second, then wait for running attempts."""
    close_facts = _close_facts(rt, state)
    note_close(state["doubt"], close_facts)
    _maybe_start(session, rt, state, int(rt.get("owner_steps") or 0))
    wait_for_attempts(session, state)


def wait_for_attempts(session, state):
    """Wait until every started attempt has finished or the trial is cancelled."""
    for attempt in state.get("attempts") or []:
        job_id = attempt.get("job_id")
        if not job_id:
            continue
        deadline = time.time() + ATTEMPT_WAIT_S
        while time.time() < deadline:
            job = session.jobs.get(job_id)
            if job is None or job.get("status") != "running":
                break
            if session.cancel_event.is_set():
                break
            time.sleep(0.05)
        job = session.jobs.get(job_id) or {}
        receipt = job.get("receipt") or {}
        attempt["stop_reason"] = receipt.get("stop_reason") or job.get("status") or "done"
        attempt["reply"] = receipt.get("reply") or receipt.get("outcome") or ""
        attempt["steps"] = int(receipt.get("steps") or 0)
        attempt["tokens"] = int(receipt.get("tokens") or 0)
        attempt["seconds"] = float(receipt.get("seconds") or job.get("elapsed_s") or 0.0)
        box = attempt.get("box")
        if box is not None:
            attempt["changed"] = box.finish()
        else:
            attempt["changed"] = []


def start_attempt(session, rt, state, reason):
    """Start one fresh attempt in an isolated copy and return its record."""
    policy = rt.get("policy") or {}
    if (rt.get("graded") or {}).get("enabled"):
        state["not_possible"] = "contained workspace"
        session._emit({"type": "hotfix_play", "play": "branch", "phase": "not_possible", "reason": state["not_possible"]})
        return None
    too_large = snapshot_block_reason(session.cwd) or _workspace_too_large(session.cwd)
    if too_large:
        state["not_possible"] = too_large
        session._emit({"type": "hotfix_play", "play": "branch", "phase": "not_possible", "reason": too_large})
        return None
    snapshot = freeze_turn_snapshot(session, state)
    if snapshot is None:
        state["not_possible"] = "workspace too large to snapshot"
        session._emit({"type": "hotfix_play", "play": "branch", "phase": "not_possible", "reason": state["not_possible"]})
        return None
    number = len(state["attempts"]) + 2
    # Time the copy so a viability smoke can prove a large Docker tree
    # still forks in a few seconds. The clock covers IsolatedCopy and the
    # restore back to the turn-start bytes.
    copy_started = time.time()
    box = IsolatedCopy(session.cwd, "attempt-%d" % number, include_git=True)
    _make_pristine(box.cwd, snapshot)
    box._before = box._snapshot()
    copy_seconds = round(time.time() - copy_started, 3)
    cancel = threading.Event()
    agent = new_agent("attempt-%d" % number, "owner", state["system_text"], cancel, force_clones=False)
    agent["messages"].append({"role": "user", "content": state["request"]})
    attempt_rt = _attempt_runtime(session, rt, box, number)
    record = {
        "attempt": number,
        "box": box,
        "agent": agent,
        "rt": attempt_rt,
        "job_id": "",
        "reason": reason,
        "changed": [],
        "reply": "",
        "stop_reason": "",
        "steps": 0,
        "tokens": 0,
        "seconds": 0.0,
    }

    def _run(job_id):
        started = time.time()
        result = run_agent(agent, attempt_rt, int(policy.get("max_steps") or 200))
        totals = attempt_rt.get("totals") or {}
        tokens = int(totals.get("prompt_tokens") or 0) + int(totals.get("completion_tokens") or 0)
        return {
            "job_id": job_id,
            "status": "done",
            "outcome": result.get("reply") or "",
            "reply": result.get("reply") or "",
            "stop_reason": result.get("stop_reason") or "done",
            "steps": result.get("steps") or 0,
            "tokens": tokens,
            "seconds": round(time.time() - started, 1),
            "files_read": [],
            "files_changed": sorted(attempt_rt.get("tool_ctx", {}).get("changed") or []),
            "cost": {"seconds": round(time.time() - started, 1), "usd": 0.0, "calls": agent["stats"]["calls"]},
        }

    job = session.jobs.start_agent("owner", "attempt-%d" % number, _run, cancel)
    record["job_id"] = job["job_id"]
    state["attempts"].append(record)
    state["started"] = True
    value, reasons = doubt_now(state["doubt"], policy.get("doubt_weights") or {})
    session._emit({
        "type": "hotfix_play",
        "play": "branch",
        "phase": "started",
        "attempt": number,
        "doubt": value,
        "threshold": state["threshold"],
        "reasons": reasons,
        "owner_step": int(rt.get("owner_steps") or 0),
        "copy_seconds": copy_seconds,
    })
    if policy.get("name") == "interactive":
        agent_owner = session._owner
        if agent_owner is not None:
            first = reasons[0] if reasons else reason
            agent_owner["inbox"].append("Started a second approach: %s." % first)
    return record


def tokens_allow(session, rt, fraction):
    """Return True when enough of the trial token budget remains."""
    budget = rt.get("token_budget") or (session.config or {}).get("trial_token_budget")
    if not budget:
        return True
    used = _session_tokens(session, rt)
    left = max(0.0, 1.0 - (float(used) / float(budget)))
    return left >= float(fraction or 0.0)


def _maybe_start(session, rt, state, step, start=True):
    """Start a second when doubt, attempts, and tokens allow it.

    ``start=False`` still records a token-gate refusal, and otherwise leaves
    the start for the before-reply hook.
    """
    if not state.get("enabled"):
        return
    if state.get("started"):
        return
    policy = rt.get("policy") or {}
    value, reasons = doubt_now(state["doubt"], policy.get("doubt_weights") or {})
    if value < float(state.get("threshold") or 2.0):
        return
    if int(policy.get("branch_max_attempts") or 1) < 2:
        return
    if not tokens_allow(session, rt, policy.get("branch_min_token_fraction")):
        state["not_affordable"] = True
        session._emit({
            "type": "hotfix_play",
            "play": "branch",
            "phase": "not_affordable",
            "doubt": value,
            "threshold": state["threshold"],
        })
        return
    if not start:
        state["pending"] = True
        return
    reason = reasons[0] if reasons else "doubt crossed the threshold"
    start_attempt(session, rt, state, reason)


def _attempt_runtime(session, rt, box, number):
    """Return a runtime whose tools write only inside the isolated copy."""
    attempt_rt = session._runtime(rt.get("system_text") or "")
    attempt_rt["tool_ctx"] = dict(rt["tool_ctx"])
    attempt_rt["tool_ctx"]["cwd"] = box.cwd
    attempt_rt["tool_ctx"]["changed"] = set()
    attempt_rt["totals"] = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "cost_usd": 0.0}
    attempt_rt["started_s"] = time.time()
    attempt_rt["land"] = make_land_state(box.cwd, rt.get("task_text") or "", rt.get("policy") or {}, cache=None)
    attempt_rt["artifact"] = new_artifact_state(box.cwd, rt.get("policy") or {})
    attempt_rt["clock"] = new_clock_state(rt.get("policy") or {}, contained=False)
    attempt_rt["task_text"] = rt.get("task_text") or ""
    attempt_rt["system_text"] = rt.get("system_text") or ""
    attempt_rt.pop("after_step", None)
    attempt_rt.pop("before_reply", None)
    emit = rt.get("emit")

    def _emit(event):
        payload = dict(event or {})
        payload["attempt"] = number
        if emit:
            emit(payload)

    attempt_rt["emit"] = _emit
    return attempt_rt


def _facts_from_calls(rt, calls):
    """Return doubt step facts from the tool calls of one owner step."""
    tools = []
    wrote = []
    ctx = rt.get("tool_ctx") or {}
    cwd = ctx.get("cwd") or ""
    for call in calls:
        name = str(call.get("name") or "")
        args = call.get("arguments") or {}
        if isinstance(args, str):
            args = {}
        path = str(args.get("path") or "")
        ok = True
        tools.append({"name": "shell" if name == "shell" else name, "ok": ok, "path": path, "exit_code": 0})
        if name in WRITE_TOOLS and path:
            wrote.append(path)
    # Prefer the session's changed set: a failed write does not land there.
    changed = list((rt.get("tool_ctx") or {}).get("changed") or [])
    if changed:
        wrote = [path for path in wrote if path in changed or os.path.basename(path) in changed]
        if not wrote:
            wrote = list(changed)
    notices = []
    clock = rt.get("clock") or {}
    if clock.get("write_deadline_hit"):
        notices.append("write_deadline")
    if clock.get("idle_notice_sent"):
        notices.append("idle")
    if clock.get("cap_notice_sent"):
        notices.append("cap")
    return {"tools": tools, "wrote_paths": wrote, "notices": notices}


def _close_facts(rt, state):
    """Return the close facts from the turn's recorded owner steps."""
    owner = None
    # The doubt state already saw the writes. Close looks at whether a check ran.
    wrote = bool(state["doubt"].get("wrote"))
    ran_after = False
    last_ok = None
    existing_clean = False
    # Walk is not stored; use the last step facts we can infer from changed files.
    if wrote:
        # A shell after the last write is recorded as a later step with no write.
        ran_after = int(state["doubt"].get("steps") or 0) > 0 and int(state["doubt"].get("failed_runs") or 0) >= 0
        # If the last recorded tools included a shell after a write, failed_runs
        # already counted failures. Treat any later shell as a check.
        ran_after = True if wrote and int(state["doubt"].get("steps") or 0) > 1 else False
        last_ok = int(state["doubt"].get("failed_runs") or 0) == 0
        existing_clean = bool(ran_after and last_ok)
    changed = list((rt.get("tool_ctx") or {}).get("changed") or [])
    return {
        "ran_after_last_write": ran_after,
        "last_run_ok": last_ok,
        "files_changed": len(changed),
        "existing_test_ran_clean": existing_clean,
    }


def snapshot_block_reason(root):
    """Return why ``root`` must not be copied for a second attempt, else ``""``.

    The home folder and the filesystem root are unscoped. The async cache
    may still map them breadth-first. Copying them for a branch would
    duplicate the whole home tree on disk.
    """
    if is_unscoped_workspace(root):
        return "unscoped workspace"
    return ""


def _workspace_too_large(root):
    """Return a reason when a workspace is too large to copy, else ``""``."""
    blocked = snapshot_block_reason(root)
    if blocked:
        return blocked
    files = 0
    size = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in SNAPSHOT_SKIP_DIRS]
        for name in filenames:
            files += 1
            try:
                size += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                continue
            if files > SNAPSHOT_FILE_COUNT or size > CACHE_TOTAL_BYTES:
                return "workspace too large to copy"
    return ""


def freeze_turn_snapshot(session, state):
    """Freeze turn-start bodies before the primary writes, and return them.

    A greeting never calls this. The first mutating tool does, so the
    frozen bytes are still the bytes from before that write. Returns
    ``None`` when the tree cannot be held safely.
    """
    if state.get("frozen"):
        return state.get("snapshot") or {}
    cache = getattr(session, "workspace_cache", None)
    if cache is not None:
        cache.wait(2.0)
        if cache.complete and os.path.realpath(cache.cwd) == os.path.realpath(session.cwd):
            for rel in cache.paths():
                record = cache.peek(rel) or {}
                if record.get("oversized"):
                    return None
            state["snapshot"] = cache.bodies()
            state["frozen"] = True
            return state["snapshot"]
    snapshot = _snapshot(session.cwd)
    if snapshot is None:
        return None
    state["snapshot"] = snapshot
    state["frozen"] = True
    return snapshot


def _snapshot(root):
    """Return ``{relative path: bytes}`` for a bounded tree, or ``None`` when unsafe.

    Used by reconcile only as a fallback. The turn path does not call this.
    """
    if snapshot_block_reason(root):
        return None
    status = {"complete": False, "stopped": ""}
    walked = walk_workspace(root, status=status)
    if not status.get("complete"):
        return None
    bodies = {}
    for rel, record in walked.items():
        if record.get("oversized"):
            return None
        body = record.get("body")
        if body is None:
            continue
        bodies[rel] = body
    return bodies


def _make_pristine(copy_root, snapshot):
    """Restore the copy to the turn-start snapshot."""
    current = _snapshot(copy_root) or {}
    for path, data in snapshot.items():
        full = os.path.join(copy_root, path)
        if data is None:
            if os.path.isfile(full):
                os.remove(full)
            continue
        os.makedirs(os.path.dirname(full) or copy_root, exist_ok=True)
        with open(full, "wb") as handle:
            handle.write(data)
    for path in current:
        if path not in snapshot:
            full = os.path.join(copy_root, path)
            if os.path.isfile(full):
                os.remove(full)


def _session_tokens(session, rt):
    """Return tokens spent by the primary and every attempt so far."""
    totals = rt.get("totals") or {}
    used = int(totals.get("prompt_tokens") or 0) + int(totals.get("completion_tokens") or 0)
    state = rt.get("branch_state") or {}
    for attempt in state.get("attempts") or []:
        # After an attempt finishes, its receipt tokens and its live totals
        # hold the same spend. Count one of them, never both.
        recorded = int(attempt.get("tokens") or 0)
        if recorded:
            used += recorded
            continue
        attempt_rt = attempt.get("rt") or {}
        at = attempt_rt.get("totals") or {}
        used += int(at.get("prompt_tokens") or 0) + int(at.get("completion_tokens") or 0)
    return used
