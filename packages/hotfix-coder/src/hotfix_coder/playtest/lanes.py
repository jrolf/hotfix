"""Run a playtest batch across lanes, with a budget, a deadline, and resume.

Each session runs in its own child process, because ``run_scenario`` changes
environment variables. A session is killed only when it outlives its own
cap plus 60 seconds. Silence is not a reason to kill a session.
"""

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request

from hotfix_coder.playtest.session import (
    _append_batch_log,
    _finish_batch,
    _record_failure,
    _stop_from_facts,
    apply_defaults,
    load_scenario,
    write_resolved_scenario,
)
from hotfix_coder.playtest.debrief import write_across
from hotfix_coder.playtest.world import (
    PlaytestError,
    container_name,
    default_cache_dir,
    default_vault_dir,
    session_deadline_s,
)


MAX_LANES = 5


def deal_lanes(items, lanes):
    """Deal ``items`` to ``lanes`` lists in order.

    Scenario 0 goes to lane 0, scenario 1 to lane 1, and so on.
    """
    count = int(lanes or 1)
    if count < 1:
        count = 1
    if count > MAX_LANES:
        count = MAX_LANES
    buckets = [[] for _ in range(count)]
    for index, item in enumerate(items):
        buckets[index % count].append(item)
    return buckets


def finished_ids(vault, batch_id):
    """Return scenario ids that already have a line in this batch's log."""
    path = os.path.join(vault, "debriefs", batch_id, "batch.log")
    found = []
    if not os.path.isfile(path):
        return found
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            ident = line.split("\t", 1)[0].strip()
            if ident and ident not in found:
                found.append(ident)
    return found


def openrouter_usage():
    """Return OpenRouter total usage, or None when the request fails.

    The key is resolved and never printed.
    """
    from hotfix_harness.sovereignty.secrets import resolve_secret_with_source

    key, _source = resolve_secret_with_source("OPENROUTER_API_KEY")
    if not key:
        return None
    request = urllib.request.Request(
        "https://openrouter.ai/api/v1/credits",
        headers={"Authorization": "Bearer " + key},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8")).get("data") or {}
    except Exception:
        return None
    usage = data.get("total_usage")
    if usage is None:
        return None
    return float(usage)


def run_lanes(
    batch_path,
    cache_dir=None,
    vault_dir=None,
    lanes=1,
    budget_usd=None,
    deadline_minutes=None,
    resume=False,
    session_fn=None,
    usage_fn=None,
):
    """Run a batch across lanes and return the debrief paths.

    ``session_fn`` is a test injection. Production starts a child process
    for each session. ``usage_fn`` is a test injection for the budget check.
    """
    path = os.path.abspath(batch_path)
    with open(path, "r", encoding="utf-8") as handle:
        document = json.load(handle)
    batch_id = str(document.get("id") or time.strftime("%Y%m%d-%H%M%S"))
    defaults = document.get("defaults") or {}
    cache = os.path.abspath(cache_dir or default_cache_dir())
    vault = os.path.abspath(vault_dir or default_vault_dir())
    items = list(document.get("scenarios") or [])
    skip = set(finished_ids(vault, batch_id)) if resume else set()
    lock = threading.Lock()
    state = {
        "debrief_paths": [],
        "scenario_ids": [],
        "failures": [],
        "stop_starting": False,
        "budget_logged": False,
        "usage_start": None,
    }
    started_batch = time.monotonic()
    usage_reader = usage_fn or openrouter_usage
    if budget_usd is not None:
        state["usage_start"] = usage_reader()
        if state["usage_start"] is None and not state["budget_logged"]:
            sys.stderr.write("OpenRouter usage could not be read. The batch will keep going.\n")
            state["budget_logged"] = True

    def may_start():
        """Return False when the budget or the deadline says to start no more."""
        if state["stop_starting"]:
            return False
        if deadline_minutes is not None:
            elapsed_min = (time.monotonic() - started_batch) / 60.0
            if elapsed_min >= float(deadline_minutes):
                state["stop_starting"] = True
                return False
        if budget_usd is not None:
            usage = usage_reader()
            if usage is None:
                if not state["budget_logged"]:
                    sys.stderr.write("OpenRouter usage could not be read. The batch will keep going.\n")
                    state["budget_logged"] = True
            elif state["usage_start"] is not None:
                spent = float(usage) - float(state["usage_start"])
                if spent >= float(budget_usd):
                    state["stop_starting"] = True
                    return False
        return True

    def play_one(item):
        """Play one scenario and record the outcome under the lock."""
        scenario_path = item if os.path.isabs(item) else os.path.join(os.path.dirname(path), item)
        started = time.monotonic()
        try:
            scenario = apply_defaults(load_scenario(scenario_path), defaults)
        except (OSError, ValueError, PlaytestError) as exc:
            scenario_id = os.path.splitext(os.path.basename(scenario_path))[0]
            with lock:
                _record_failure(vault, batch_id, scenario_id, started, exc, state["failures"], cache=cache)
            return
        scenario_id = str(scenario.get("id") or os.path.basename(scenario_path))
        if scenario_id in skip:
            return
        record = os.path.join(cache, batch_id, scenario_id)
        os.makedirs(record, exist_ok=True)
        merged = write_resolved_scenario(scenario, record)
        try:
            if session_fn is not None:
                debrief_path = session_fn(merged, scenario, cache, vault, batch_id, scenario_path)
            else:
                debrief_path = _run_child(
                    merged,
                    scenario,
                    cache,
                    vault,
                    batch_id,
                    scenario_path,
                )
        except PlaytestError as exc:
            with lock:
                _record_failure(vault, batch_id, scenario_id, started, exc, state["failures"], cache=cache)
            return
        with lock:
            state["debrief_paths"].append(debrief_path)
            state["scenario_ids"].append(scenario_id)
            outcome = _stop_from_facts(cache, batch_id, scenario_id) or "finished"
            _append_batch_log(
                vault,
                batch_id,
                scenario_id,
                time.monotonic() - started,
                outcome,
                debrief_path,
            )

    buckets = deal_lanes(items, lanes)

    def lane_worker(bucket):
        """Play this lane's scenarios one after another."""
        for item in bucket:
            with lock:
                allowed = may_start()
            if not allowed:
                return
            play_one(item)

    threads = []
    for bucket in buckets:
        thread = threading.Thread(target=lane_worker, args=(bucket,))
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join()

    if items:
        across = os.path.join(vault, "debriefs", batch_id, "across.md")
        os.makedirs(os.path.dirname(across), exist_ok=True)
        write_across(
            batch_id,
            state["scenario_ids"],
            state["debrief_paths"],
            across,
            failures=state["failures"],
        )
        _finish_batch(cache, vault, batch_id, state["scenario_ids"])
    return state["debrief_paths"]


def _run_child(merged, scenario, cache, vault, batch_id, origin):
    """Run one session in a child process and return the debrief path."""
    deadline = float(session_deadline_s(scenario)) + 60.0
    argv = [
        sys.executable,
        "-m",
        "hotfix_coder.playtest",
        "run",
        merged,
        "--batch-id",
        batch_id,
        "--cache",
        cache,
        "--vault",
        vault,
        "--origin",
        origin,
    ]
    process = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        text=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=deadline)
    except subprocess.TimeoutExpired:
        _kill_session(process, batch_id, origin)
        raise PlaytestError("Playtest session exceeded %s seconds and was killed." % int(deadline))
    if process.returncode != 0:
        detail = (stderr or stdout or "session failed").strip().splitlines()
        message = detail[-1] if detail else "session failed"
        raise PlaytestError(message)
    lines = [line.strip() for line in (stdout or "").splitlines() if line.strip()]
    if not lines:
        raise PlaytestError("The session finished without a debrief path.")
    return lines[-1]


def _kill_session(process, batch_id, origin):
    """Kill the session process group, then the Docker container if one exists."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except OSError:
        process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            process.kill()
        process.wait(timeout=5)
    name = container_name(batch_id, origin)
    subprocess.run(["docker", "kill", name], check=False, capture_output=True)
