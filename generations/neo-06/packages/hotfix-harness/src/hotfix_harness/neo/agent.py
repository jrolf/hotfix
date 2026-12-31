"""The one agent loop, shared by the owner and its clones, plus the delegation gate.

An agent is a plain dict::

    {"id": "owner" | "j4", "kind": "owner" | "clone", "depth": 0 | 1 | 2,
     "capability": "full" | "read", "messages": [...], "cancel": threading.Event(),
     "ledger": {"files_read": [], "files_changed": [], "commands": []},
     "stats": {"calls": 0, "prompt_tokens": 0, ...}, "inbox": []}

``run_agent(agent, rt)`` delivers notices, fits context, calls the model, and
runs tools until a reply or an explicit stop. ``rt`` is the per-turn runtime:

    make_llm, price, emit, jobs, tool_ctx, system_text, policy, params,
    cap_tokens, started_s, totals, clones.
"""

import copy
import inspect
import json
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from hotfix_harness.neo import events
from hotfix_harness.neo.clock import STOP_REASONS as CLOCK_STOPS
from hotfix_harness.neo.clock import clock_check, clock_note_step
from hotfix_harness.neo.context import fit_context, wire_messages
from hotfix_harness.neo.graded import graded_refuse_note, maybe_emit_delivery, note_mirror_edits
from hotfix_harness.neo.policy import MUTATING_TOOLS, PolicyError, frame_for, resolve_path
from hotfix_harness.neo.tools import READ_TOOLS, allowed_tool_names, canonical_name, receipt_text, run_tool, shown_name, tool_schemas

WARN_FRACTION = 0.85
CLONE_OUTCOME_CHARS = 3000
# How often a waiting agent looks up from a clone wait to check cancel, budget, and steering.
CLONE_WAIT_SLICE_S = 0.25
NOTICE_HEADER = "[Harness notice]"
# Inbox items that came from the person start with this; delivery is reported back to the client.
STEERING_PREFIX = "Steering from the person: "
# A completion that hits the output cap is not an answer. Ask the model to
# continue with a tool call; stop only after this many cut-off replies.
LENGTH_RETRY_LIMIT = 3


def length_notice(frame):
    """Return the notice sent after a reply cut off at the output limit, naming the frame's write tools."""
    writer = shown_name("file_write", frame)
    editor = shown_name("file_edit", frame)
    return (
        "Your last reply was cut off at the output token limit, so it is not a finished answer. "
        "Do not paste a whole file as text. Call %s or %s to change files, or give a short reply." % (writer, editor)
    )
# Source extensions used to decide whether a workspace is a multi-file repo task.
SOURCE_EXTS = (
    ".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".c", ".h",
    ".cc", ".cpp", ".hpp", ".rb", ".php", ".cs", ".swift", ".kt",
)
SOURCE_SKIP_DIRS = (".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache")
# Midpoint of the 12-16 step exploration window named in the 01B doctrine.
EXPLORE_STEP_TRIGGER = 14
_FILE_TOKEN_RE = re.compile(r"[A-Za-z0-9_./-]+\.(?:py|js|jsx|ts|tsx|go|rs|java|c|h|cc|cpp|hpp|rb|php|cs)")
# Path-like tokens in TASK.md or the task text. Source files only; tests are not write targets.
_NAMED_PATH_RE = re.compile(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9]+")
_LAND_SOURCE_EXTS = (
    ".py", ".js", ".ts", ".jsx", ".tsx", ".rs", ".go", ".java", ".c", ".cc", ".cpp",
    ".h", ".hpp", ".rb", ".php", ".cs", ".swift", ".kt", ".m", ".mm",
)
_LAND_SKIP_WALK = (".git", "__pycache__", "node_modules", ".venv", "venv")
# Owner skip receipt: ``skip indexes.py`` or ``SKIP: sphinx/domains/cpp.py``.
_SKIP_RE = re.compile(r"\bskip(?:ping)?\s*:?\s*[`'\"]?([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)", re.I)
ARTIFACT_DONE_NOTE = (
    "You are finishing without having changed %s, the file this task grades. Write it now."
)
EMPTY_DONE_NOTE = (
    "You are finishing without having changed any file. Write the change now. "
    "A reply that only explains why no change is needed is not enough."
)

def new_agent(agent_id, kind, system_text, cancel=None, depth=None, force_clones=True):
    """Return a fresh agent dict.

    Owner is depth 0 and full capability. With ``force_clones`` on (NEO-01B),
    a clone is a full agent: depth 1 may delegate, depth 2 is the leaf. With
    the switch off, clones keep neo-01a behavior: depth 1 and read capability.

    Example::

        >>> owner = new_agent("owner", "owner", "You are Hotfix.")
        >>> owner["depth"], owner["capability"], owner["messages"][0]["role"]
        (0, 'full', 'system')
    """
    is_clone = kind == "clone"
    force_clones = bool(force_clones)
    if is_clone:
        use_depth = 1 if depth is None else int(depth)
        if not force_clones:
            use_depth = 1
        capability = "full" if force_clones else "read"
    else:
        use_depth = 0
        capability = "full"
    return {
        "id": agent_id,
        "kind": kind,
        "depth": use_depth,
        "capability": capability,
        "force_clones": force_clones,
        "messages": [{"role": "system", "content": system_text}],
        "ledger": {"files_read": [], "files_changed": [], "commands": []},
        "stats": {
            "calls": 0,
            "steps": 0,
            "tool_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cached_tokens": 0,
            "cost_usd": 0.0,
            "started_s": time.time(),
        },
        "cancel": cancel or threading.Event(),
        "inbox": [],
        "explore_steps": 0,
    }

# ---------------------------------------------------------------------- model call

def call_model(llm, messages, tools, params, cancel, on_event):
    """Stream one chat completion and return the final assistant message dict.

    Works with a plain ThoughtFlow ``LLM`` (``chat`` returns an event generator)
    and with wrappers whose ``chat`` takes ``on_stream_event`` and returns the
    final ``done`` event (Hotfix's deadline wrapper). Raises what the client
    raises; the caller decides whether to retry.
    """
    final = {}

    def _handle(event):
        if not isinstance(event, dict):
            return
        if event.get("type") == "done":
            final["message"] = event.get("message") or {}
            return
        on_event(event)

    wire = wire_messages(messages)
    accepts_callback = "on_stream_event" in inspect.signature(llm.chat).parameters
    if accepts_callback:
        out = llm.chat(wire, tools=tools, params=params, stream=True, cancel=cancel, on_stream_event=_handle)
    else:
        out = llm.chat(wire, tools=tools, params=params, stream=True, cancel=cancel)
    if isinstance(out, dict):
        return out
    if "message" not in final:
        for event in out or []:
            _handle(event)
    return final.get("message") or {}

def _model_step(agent, rt, llm, tools):
    """Call the model once (one retry on a retryable error or timeout); return the message or raise.

    ``ResilientTimeoutLLM`` raises ``TimeoutError`` after a slow (>=60s) call
    and does not retry it. The kernel retries that timeout once when the trial
    wall still has more than 2 seconds left.
    """
    emit = rt["emit"]

    voice = rt.get("voice") if agent["depth"] == 0 else None
    gate = [None]

    def _say(text):
        if text:
            emit(events.text_delta_event(agent, text, "text"))

    def _on_event(event):
        kind = event.get("type")
        if kind == "text_delta" and event.get("delta"):
            if voice is None:
                _say(event["delta"])
                return
            if gate[0] is None:
                gate[0] = voice()
            _say(gate[0].feed(event["delta"]))
        elif kind == "reasoning_delta" and event.get("delta"):
            emit(events.text_delta_event(agent, event["delta"], "thinking"))

    def _ask():
        gate[0] = None
        message = call_model(llm, agent["messages"], tools, params, agent["cancel"], _on_event)
        if voice is None:
            return message
        # The session's speech gate covers what is streamed and what is kept.
        if gate[0] is not None:
            _say(gate[0].finish())
        if message.get("content"):
            spoken = voice()
            message = dict(message, content=spoken.feed(message["content"]) + spoken.finish())
        return message

    params = dict(rt.get("params") or {})
    reply_cap = int((rt.get("policy") or {}).get("max_reply_tokens") or 0)
    if reply_cap > 0:
        params["max_tokens"] = reply_cap
    try:
        return _ask()
    except Exception as exc:
        text = str(exc).lower()
        timed_out = isinstance(exc, TimeoutError) or "timeout" in text or "timed out" in text
        wall_s = rt.get("wall_s")
        wall_ok = (not wall_s) or (time.time() - rt["started_s"]) < float(wall_s) - 2.0
        if agent["cancel"].is_set() or not (getattr(exc, "retryable", False) or timed_out) or not wall_ok:
            raise
        time.sleep(1.0)
        return _ask()

def _record_usage(agent, rt, message):
    """Add one call's usage to the agent and session totals and emit telemetry."""
    usage = message.get("usage") or {}
    cost = float(rt["price"](usage) or 0.0)
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    cached = int(usage.get("cached_tokens") or usage.get("cache_read_input_tokens") or 0)
    stats = agent["stats"]
    stats["calls"] += 1
    stats["prompt_tokens"] += prompt
    stats["completion_tokens"] += completion
    stats["cached_tokens"] += cached
    stats["cost_usd"] += cost
    with rt["lock"]:
        totals = rt["totals"]
        totals["calls"] += 1
        totals["prompt_tokens"] += prompt
        totals["completion_tokens"] += completion
        totals["cached_tokens"] += cached
        totals["cost_usd"] += cost
    rt["emit"](events.telemetry_event(agent, usage, cost))

def _wire_arguments(call):
    """Return tool-call arguments as a JSON object string safe to send back.

    CoreWeave rejects the next request when ``function.arguments`` is truncated
    JSON (Nemotron SciCode trials hit HTTP 400 after an 8192-token write). History
    therefore stores the parsed object, or ``{}`` when the parse failed.
    """
    raw = call.get("raw_arguments")
    parsed = call.get("arguments")
    if not isinstance(parsed, dict):
        parsed = {}
    if call.get("arguments_error"):
        return json.dumps(parsed)
    if raw is None:
        return json.dumps(parsed)
    try:
        loaded = json.loads(raw)
    except (TypeError, ValueError):
        return json.dumps(parsed)
    if not isinstance(loaded, dict):
        return json.dumps(parsed)
    return raw

def _history_message(message):
    """Return the assistant message in OpenAI wire shape for the agent's history."""
    out = {"role": "assistant", "content": message.get("content") or ""}
    calls = []
    for call in message.get("tool_calls") or []:
        calls.append({
            "id": call.get("id") or "",
            "type": "function",
            "function": {"name": call.get("name") or "", "arguments": _wire_arguments(call)},
        })
    if calls:
        out["tool_calls"] = calls
    return out

# ---------------------------------------------------------------------- tools

def _run_calls(agent, rt, calls, step):
    """Run one step's tool calls (independent reads in parallel) and append their results.

    Returns True when every call succeeded and was marked ``rides_reply``: a call
    that only decorates the reply written beside it, so the turn needs no
    further model step.
    """
    ctx = dict(rt["tool_ctx"])
    ctx["agent"] = agent
    ctx["cancel"] = agent["cancel"]
    force = bool(rt["policy"].get("writable_clones", rt["policy"].get("neo_force_clones", True)))
    leaf_depth = 2 if force else 1
    if agent["depth"] < leaf_depth:
        ctx["delegate"] = lambda args: delegate(agent, rt, args)
    box = agent.get("box")
    if box:
        # An isolated clone works in its own folder, under its own edit rules.
        ctx["cwd"] = box["cwd"]
        ctx["before_tool"] = box["before_tool"](ctx.get("before_tool"))
        ctx["changed"] = box.get("changed", ctx["changed"])
    emit = rt["emit"]
    # Calls arrive under the names the frame shows; the kernel works in its own names.
    calls = [dict(call, name=canonical_name(call.get("name") or "", agent)) for call in calls]
    if any(call.get("name") != "delegate" for call in calls):
        # Any look at the workspace, even in the same step, unlocks delegation.
        rt["looked"] = True
    for call in calls:
        emit(events.tool_start_event(agent, call, step, len(calls), cwd=ctx["cwd"]))
    _checkpoint_before_change(agent, rt, calls)
    parallel_names = set(READ_TOOLS)
    for entry in agent.get("extra_tools") or []:
        if entry.get("parallel"):
            parallel_names.add(entry["schema"]["function"]["name"])

    def _move(outcome):
        # A tool that moved the workspace applies to the very next call, not the next message.
        if outcome.get("cwd") and agent["depth"] == 0:
            ctx["cwd"] = rt["tool_ctx"]["cwd"] = outcome["cwd"]

    def _one(call):
        started = time.monotonic()
        if call.get("arguments_error"):
            outcome = {
                "text": "Your arguments for %s were not valid JSON (%s). Retry with valid JSON."
                % (call.get("name"), call["arguments_error"]),
                "is_error": True,
                "error_code": "bad_args",
                "exit_code": None,
                "job_id": "",
            }
        elif (call.get("name") or "") == "file_search":
            blocked = _search_block_text(agent, rt)
            if blocked:
                outcome = {
                    "text": blocked,
                    "is_error": True,
                    "error_code": "search_blocked",
                    "exit_code": None,
                    "job_id": "",
                }
            else:
                outcome = run_tool(ctx, call.get("name") or "", call.get("arguments") or {})
        else:
            if (call.get("name") or "") in ("file_edit", "file_write"):
                _snapshot_original(rt, (call.get("arguments") or {}).get("path"))
            outcome = run_tool(ctx, call.get("name") or "", call.get("arguments") or {})
        _move(outcome)
        return outcome, time.monotonic() - started

    parallel = len(calls) > 1 and all(call.get("name") in parallel_names for call in calls)
    if parallel:
        with ThreadPoolExecutor(max_workers=min(8, len(calls))) as pool:
            results = list(pool.map(_one, calls))
    else:
        results = [_one(call) for call in calls]

    for call, (outcome, elapsed) in zip(calls, results):
        emit(events.tool_end_event(agent, call, outcome, elapsed))
        if outcome.get("repair"):
            note_surface_repair(agent, rt, outcome["repair"])
        if outcome.get("suspend") and agent["depth"] == 0:
            # Only the owner talks to the person; the loop ends the turn after this batch.
            rt["suspended"] = outcome.get("question") or outcome["text"]
        if outcome.get("job_id"):
            job = rt["jobs"].get(outcome["job_id"])
            if job is not None and (job["status"] == "running" or job["kind"] == "agent"):
                emit({
                    "type": "hotfix_neo_job",
                    "agent_id": agent["id"],
                    "job_id": job["job_id"],
                    "kind": job["kind"],
                    "status": job["status"],
                    "subject": str(job["subject"])[:200],
                    "elapsed_s": job["elapsed_s"],
                })
        agent["messages"].append({"role": "tool", "tool_call_id": call.get("id") or "", "content": outcome["text"]})
    agent["stats"]["tool_calls"] += len(calls)
    _sync_land_write(agent, rt)
    return all(outcome.get("rides_reply") and not outcome.get("is_error") for outcome, _ in results)

def _checkpoint_before_change(agent, rt, calls):
    """Call the session's checkpoint hook once, before the first tool that can change something."""
    hook = rt.get("checkpoint")
    freeze = rt.get("freeze_branch_snapshot")
    if (hook is None and freeze is None) or rt.get("checkpointed"):
        return
    mutating = set(MUTATING_TOOLS)
    for entry in agent.get("extra_tools") or []:
        if entry.get("mutating"):
            mutating.add(entry["schema"]["function"]["name"])
    if not any(call.get("name") in mutating for call in calls):
        return
    rt["checkpointed"] = True
    if freeze is not None:
        try:
            freeze()
        except Exception as exc:  # a failed freeze skips branching later, never the write
            rt["emit"]({"type": "hotfix_notice", "text": "Branch snapshot failed: %s" % exc})
    if hook is None:
        return
    try:
        hook("before_change")
    except Exception as exc:  # a failed snapshot is reported, never fatal to the work
        rt["emit"]({"type": "hotfix_notice", "text": "Checkpoint failed: %s" % exc})


# ---------------------------------------------------------------------- notices

def _job_notice(rt, job):
    """Return the notice text for one finished job."""
    if job["kind"] == "agent":
        return receipt_text(job)
    output = rt["jobs"].output_text(job["job_id"]).rstrip()
    if len(output) > 3000:
        output = "...\n" + output[-3000:]
    status = "exit %s" % job["exit_code"]
    if job["status"] in ("killed", "stopped"):
        status = "%s (%s)" % (job["status"], job["reason"])
    return "[job %s finished: %s after %.0fs] %s\n%s" % (
        job["job_id"],
        status,
        job["elapsed_s"],
        job["subject"],
        output or "(no output)",
    )

def _deliver_notices(agent, rt):
    """Append one notice message with finished jobs and inbox items; return how many were delivered."""
    parts = []
    jobs = rt["jobs"].take_notices(agent["id"])
    for job in jobs:
        parts.append(_job_notice(rt, job))
        if job["kind"] == "agent" and agent["depth"] == 0:
            # A clone that outlived an earlier turn still counts toward this turn's changes.
            rt["tool_ctx"]["changed"].update((job.get("receipt") or {}).get("files_changed") or [])
    with rt["lock"]:
        inbox = list(agent["inbox"])
        agent["inbox"][:] = []
    parts.extend(inbox)
    if not parts:
        return 0
    for item in inbox:
        if item.startswith(STEERING_PREFIX):
            rt["emit"]({"type": "steering_applied", "text": item[len(STEERING_PREFIX):]})
    agent["messages"].append({"role": "user", "content": NOTICE_HEADER + "\n" + "\n\n".join(parts)})
    rt["emit"]({
        "type": "hotfix_neo_notice",
        "agent_id": agent["id"],
        "job_ids": [job["job_id"] for job in jobs],
        "items": len(parts),
    })
    return len(parts)

def _budget_state(rt):
    """Return ``(fraction_used, reason)``: the larger of wall and token use, and a stop reason at 100%."""
    fraction = 0.0
    reason = ""
    wall_s = rt.get("wall_s")
    if wall_s:
        wall_fraction = (time.time() - rt["started_s"]) / float(wall_s)
        fraction = max(fraction, wall_fraction)
        if wall_fraction >= 1.0:
            reason = "wall_budget"
    token_budget = rt.get("token_budget")
    if token_budget:
        used = rt["totals"]["prompt_tokens"] + rt["totals"]["completion_tokens"]
        token_fraction = used / float(token_budget)
        fraction = max(fraction, token_fraction)
        if token_fraction >= 1.0 and not reason:
            reason = "token_budget"
    return fraction, reason

def _workspace_changed(rt):
    """Return True when this turn changed a file (tools, or ``git status`` for shell edits)."""
    if rt["tool_ctx"]["changed"]:
        return True
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=rt["tool_ctx"]["cwd"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 0:
        return False
    baseline = rt.get("git_baseline") or ""
    return proc.stdout.strip() != baseline.strip()


def _land_on(rt):
    """Return True when the ported NEO-01D land-write switch is on for this turn."""
    land = rt.get("land") or {}
    if land:
        return bool(land.get("enabled"))
    return bool((rt.get("policy") or {}).get("land_write"))


def _land_is_source_label(label):
    """Return True when ``label`` is a source file the land-write gate may police.

    Test files, ``TASK.md``, and the baseline manifest are not write targets.
    This helper stays separate from the 01C auto-clone helper ``_is_source_label``.
    """
    path = str(label or "").replace("\\", "/").lstrip("./")
    if not path or path == "TASK.md" or path.endswith("/TASK.md"):
        return False
    base = os.path.basename(path)
    if path.startswith("tests/") or "/tests/" in path or base.startswith("test_") or base.endswith("_test.py"):
        return False
    lower = path.lower()
    for ext in _LAND_SOURCE_EXTS:
        if lower.endswith(ext):
            return True
    return False


def parse_named_source_files(cwd, *texts, cache=None):
    """Return workspace source files named in ``TASK.md`` or the given task texts.

    A token matches when that relative path exists, or when the cache already
    knows exactly the files with that basename. This function never walks the
    tree: a turn must not wait on a full scan. Example: ``indexes.py`` in
    TASK.md names ``astropy/table/indexes.py`` when the cache has mapped it.
    """
    blob = "\n".join(str(text or "") for text in texts)
    task_path = os.path.join(cwd, "TASK.md")
    if os.path.isfile(task_path):
        try:
            with open(task_path, "r", encoding="utf-8", errors="replace") as handle:
                blob += "\n" + handle.read()
        except OSError:
            pass
    found = []
    seen = set()
    by_base = {}
    if cache is not None and cache.has_map():
        for rel in cache.paths():
            if not _land_is_source_label(rel):
                continue
            by_base.setdefault(os.path.basename(rel), []).append(rel)
    for match in _NAMED_PATH_RE.findall(blob):
        label = match.lstrip("./")
        candidates = []
        direct = os.path.join(cwd, label)
        if os.path.isfile(direct) and _land_is_source_label(label):
            candidates.append(label.replace("\\", "/"))
        else:
            candidates.extend(by_base.get(os.path.basename(label), []))
        for rel in candidates:
            if rel not in seen:
                seen.add(rel)
                found.append(rel)
    return found


def make_land_state(cwd, task_text, policy, cache=None):
    """Return the per-turn land-write state dict.

    ``enabled`` follows ``policy["land_write"]``. Named files are parsed once
    at turn start from ``TASK.md`` and the person's task text. ``cache`` is
    the session workspace cache when one is running; a miss skips the
    basename hunt rather than walking the tree.
    """
    enabled = bool((policy or {}).get("land_write"))
    named = parse_named_source_files(cwd, task_text, cache=cache) if enabled else []
    originals = {}
    for label in named:
        full = os.path.join(cwd, label)
        try:
            with open(full, "rb") as handle:
                originals[label] = handle.read()
        except OSError:
            originals[label] = None
    return {
        "enabled": enabled,
        "named": named,
        "opened": [],
        "settled": {},
        "originals": originals,
        "last_bytes": {},
        "empty_done_refused": False,
        "kept_last_diff": False,
    }


def _named_hit(label, named):
    """Return the named-file label that ``label`` refers to, or ``""``."""
    path = str(label or "").replace("\\", "/").lstrip("./")
    for name in named:
        if path == name or path.endswith("/" + name) or name.endswith("/" + path):
            return name
        if os.path.basename(path) == os.path.basename(name) and os.path.basename(name) == path:
            return name
        if os.path.basename(path) == os.path.basename(name) and "/" not in path:
            return name
    return ""


def _unsettled_opened(land):
    """Return opened named files that still have neither a write nor a skip."""
    out = []
    for label in land.get("opened") or []:
        if label not in (land.get("settled") or {}):
            out.append(label)
    return out


def _search_block_text(agent, rt):
    """Return a search-refusal sentence naming the unwritten file, or ``""``."""
    if agent["depth"] > 0 or not _land_on(rt):
        return ""
    pending = _unsettled_opened(rt.get("land") or {})
    if not pending:
        return ""
    names = ", ".join(pending)
    return (
        "Search refused: %s is named by the task and has been read, but it has no write "
        "and no skip receipt. Write that file, or say skip %s, before searching further."
        % (names, pending[0])
    )


def _emit_write_commit(agent, rt, path, action):
    """Emit ``hotfix_neo_write_commit`` once for an opened named file."""
    land = rt.get("land") or {}
    settled = land.setdefault("settled", {})
    if path in settled:
        return
    settled[path] = action
    rt["emit"]({
        "type": "hotfix_neo_write_commit",
        "agent_id": agent["id"],
        "path": path,
        "action": action,
    })


def _note_skip_receipts(agent, rt, message):
    """Treat a harness-recognized owner skip statement as a skip receipt."""
    if agent["depth"] > 0 or not _land_on(rt):
        return
    land = rt.get("land") or {}
    text = str((message or {}).get("content") or "")
    if not text:
        return
    opened = set(land.get("opened") or [])
    for match in _SKIP_RE.findall(text):
        hit = _named_hit(match, land.get("named") or [])
        if hit and hit in opened:
            _emit_write_commit(agent, rt, hit, "skip")


def _snapshot_original(rt, path):
    """Record a file's bytes before the first edit or write of this turn."""
    if not _land_on(rt):
        return
    land = rt.get("land")
    if land is None:
        return
    raw = str(path or "").strip()
    if not raw:
        return
    cwd = rt["tool_ctx"]["cwd"]
    try:
        _, label = resolve_path(rt["tool_ctx"]["policy"], cwd, raw)
    except (PolicyError, OSError, ValueError):
        label = raw.lstrip("./")
    originals = land.setdefault("originals", {})
    if label not in originals:
        originals[label] = _file_bytes(cwd, label)


def _file_bytes(cwd, label):
    """Return the current bytes of ``label``, or ``None`` when it is missing."""
    full = os.path.join(cwd, label)
    if not os.path.isfile(full):
        return None
    try:
        with open(full, "rb") as handle:
            return handle.read()
    except OSError:
        return None


def _sync_land_write(agent, rt):
    """Record named-file opens and writes, and snapshot the last non-empty diff."""
    if agent["depth"] > 0 or not _land_on(rt):
        return
    land = rt.get("land") or {}
    cwd = rt["tool_ctx"]["cwd"]
    named = land.get("named") or []
    opened = land.setdefault("opened", [])
    for label in agent["ledger"]["files_read"]:
        hit = _named_hit(label, named)
        if hit and hit not in opened:
            opened.append(hit)
    originals = land.get("originals") or {}
    for label in named:
        if label not in opened:
            continue
        current = _file_bytes(cwd, label)
        if current != originals.get(label):
            _emit_write_commit(agent, rt, label, "write")
    last_bytes = land.setdefault("last_bytes", {})
    watched = list(rt["tool_ctx"]["changed"])
    for label in named:
        if label not in watched:
            watched.append(label)
    for label in watched:
        data = _file_bytes(cwd, label)
        original = originals.get(label)
        if data is not None and data != original:
            # Keep the last non-original bytes. A later revert must not erase them.
            last_bytes[label] = data


def _keep_last_diff(rt):
    """On token-budget death, keep a real write and restore the last non-empty diff.

    An empty workspace stays empty. Files are never reverted here.
    """
    if not _land_on(rt):
        return
    land = rt.get("land") or {}
    last_bytes = land.get("last_bytes") or {}
    cwd = rt["tool_ctx"]["cwd"]
    originals = land.get("originals") or {}
    live = False
    for label, data in last_bytes.items():
        if _file_bytes(cwd, label) == data and data != originals.get(label):
            live = True
            break
    if live:
        land["kept_last_diff"] = True
        return
    if not last_bytes:
        if _workspace_changed(rt):
            land["kept_last_diff"] = True
        return
    changed = rt["tool_ctx"]["changed"]
    for label, data in last_bytes.items():
        full = os.path.join(cwd, label)
        parent = os.path.dirname(full)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(full, "wb") as handle:
            handle.write(data)
        changed.add(label)
    land["kept_last_diff"] = True


def note_surface_repair(agent, rt, kind):
    """Emit ``hotfix_neo_surface_repair`` the first time each kind of repair happens in a turn.

    Kinds: ``search_listed``, ``regex_literal``, ``artifact_done_refused``.
    """
    seen = rt.setdefault("repairs", set())
    if kind in seen:
        return
    seen.add(kind)
    rt["emit"]({"type": "hotfix_neo_surface_repair", "agent_id": agent["id"], "kind": kind})


def new_artifact_state(cwd, policy, cache=None):
    """Return ``{"label", "original"}`` for a single-file eval task, else ``None``.

    On these tasks only ``solution.py`` is graded, so a stray scratch file must
    not satisfy the rule that a turn has to change something.
    """
    full = os.path.join(cwd, "solution.py")
    if not policy.get("require_change") or not os.path.isfile(full) or is_repo_workspace(cwd, cache=cache):
        return None
    return {"label": "solution.py", "original": _file_bytes(cwd, "solution.py")}


def _artifact_untouched(rt):
    """Return the graded file's label when it still holds its starting bytes, else ``""``."""
    artifact = rt.get("artifact")
    if not artifact:
        return ""
    current = _file_bytes(rt["tool_ctx"]["cwd"], artifact["label"])
    # A deleted file is put back by the session, so it counts as untouched too.
    if current is None or current == artifact["original"]:
        return artifact["label"]
    return ""


def _finish_check(agent, rt):
    """Return a one-time notice when the owner tries to finish too early, else ``""``.

    Two cases: the eval policy expects a change and none happened, or shell
    jobs are still running under a policy that reaps them at the reply (their
    results would be lost). Interactive jobs outlive the reply instead, so they
    get a footer from ``_finish``, not a reminder. With land-write on, the
    empty-diff reminder tells the owner to write and drops the 01A escape
    hatch that let a one-sentence excuse close the turn.
    """
    if agent["depth"] > 0:
        return ""
    notes = []
    untouched = _artifact_untouched(rt)
    if untouched:
        notes.append(ARTIFACT_DONE_NOTE % untouched)
        note_surface_repair(agent, rt, "artifact_done_refused")
        land = rt.get("land")
        if land is not None:
            land["empty_done_refused"] = True
    elif rt["policy"]["require_change"] and not _workspace_changed(rt):
        if _land_on(rt):
            notes.append(EMPTY_DONE_NOTE)
            land = rt.get("land")
            if land is not None:
                land["empty_done_refused"] = True
        else:
            notes.append(
                "You are finishing without having changed any file, and this task expects a change. "
                "Make the change now; if no change is truly needed, say why in one sentence."
            )
    live = rt["jobs"].list(owner=agent["id"], kind="shell", running_only=True)
    if live and rt["policy"]["reap_jobs_at_reply"]:
        ids = ", ".join(job["job_id"] for job in live)
        notes.append("Jobs %s are still running and will be stopped when you reply. Wait for them with job, or stop them, before you finish." % ids)
    return " ".join(notes)


def _graded_finish_note(agent, rt):
    """Return the one-time Terminal-Bench delivery refusal, else ``""``.

    This gate is independent of ``checked_finish``: an earlier empty-change
    reminder must not skip the mirror-sync refusal after a later write.
    """
    if agent["depth"] > 0:
        return ""
    state = rt.get("graded")
    ctx = rt.get("tool_ctx") or {}
    note_mirror_edits(state, ctx.get("cwd") or "", ctx.get("changed"))
    return graded_refuse_note(state)

# ---------------------------------------------------------------------- the loop

def run_agent(agent, rt, max_steps):
    """Run ``agent`` until it answers or must stop; return ``{"reply", "stop_reason", "steps"}``.

    The person's message (or a clone's brief) must already be the last entry
    in ``agent["messages"]``.
    """
    llm = rt["make_llm"]()
    if hasattr(llm, "bind_cancel_event"):
        llm.bind_cancel_event(agent["cancel"])
    rt["jobs"].register_owner(agent["id"], agent["cancel"])
    if rt.get("extra_tools") is not None:
        agent["extra_tools"] = list(rt["extra_tools"](agent) or [])
    if rt.get("custom_agents"):
        agent["agent_names"] = sorted(rt["custom_agents"])
    # The frame decides the tool names the model sees and the wording of tool results.
    agent["frame"] = frame_for(rt["policy"])
    if agent["depth"] == 0:
        rt["owner_max_steps"] = int(max_steps)
        rt["owner_steps"] = 0
        rt.setdefault("auto_clone_started", False)
        if rt["policy"].get("close_sweep") and "files_at_start" not in rt:
            rt["files_at_start"] = _files_now(rt["tool_ctx"]["cwd"])
    tools = tool_schemas(agent, rt["tool_ctx"].get("denied") or ())
    reply = ""
    checked_finish = False
    warned = False
    length_hits = 0
    step = 0
    while True:
        if agent["cancel"].is_set():
            return _stop(agent, rt, reply, "cancelled", step)
        fraction, budget_reason = _budget_state(rt)
        if budget_reason:
            return _stop(agent, rt, reply, budget_reason, step)
        if step >= max_steps:
            return _stop(agent, rt, reply, "step_limit", step)
        clock_reason = clock_check(agent, rt, fraction, step)
        if clock_reason:
            # Clones share the budget and would keep writing after the owner has stopped.
            reply = _finish(agent, rt, reply)
            return _stop(agent, rt, reply, clock_reason, step)
        warn_at = rt["policy"].get("budget_warn_fraction", WARN_FRACTION)
        if fraction >= warn_at and not warned:
            warned = True
            agent["inbox"].append("Budget warning: %d%% of this task's time or token budget is used. Converge now." % int(fraction * 100))
        if step == max_steps - 1:
            agent["inbox"].append("This is your last step. Answer now with what you have; do not call tools.")
        _deliver_notices(agent, rt)
        fit_context(agent["messages"], rt["cap_tokens"], rt.get("policy"))

        try:
            message = _model_step(agent, rt, llm, tools)
        except Exception as exc:
            if agent["cancel"].is_set():
                return _stop(agent, rt, reply, "cancelled", step)
            fail = "The model call failed: %s" % str(exc)[:300]
            reply = (reply.rstrip() + "\n" + fail) if reply.strip() else fail
            return _stop(agent, rt, reply, "model_error", step)
        step += 1
        agent["stats"]["steps"] = step
        _record_usage(agent, rt, message)
        for call in message.get("tool_calls") or []:
            # Normalized before history is written, so the model sees the names its frame shows.
            kernel = canonical_name(call.get("name") or "", agent)
            call["name"] = shown_name(kernel, agent.get("frame") or "delegate_first")
        agent["messages"].append(_history_message(message))
        _note_skip_receipts(agent, rt, message)
        if message.get("content"):
            reply = str(message["content"])
        if message.get("finish_reason") == "aborted" or agent["cancel"].is_set():
            return _stop(agent, rt, reply, "cancelled", step)

        calls = list(message.get("tool_calls") or [])
        cut_off = message.get("finish_reason") == "length"
        if cut_off:
            for call in calls:
                call["arguments_error"] = "the reply hit the output token limit, so the arguments may be cut off"
            if not calls:
                # Truncated prose is not a turn end. SciCode trials were closing
                # after two 8192-token dumps and leaving the stub solution.py.
                length_hits += 1
                if length_hits > LENGTH_RETRY_LIMIT:
                    return _stop(agent, rt, reply, "length", step)
                agent["inbox"].append(length_notice(agent["frame"]))
                continue
        if calls:
            rides_reply = _run_calls(agent, rt, calls, step)
            clock_note_step(agent, rt, _budget_state(rt)[0])
            _note_explore_step(agent, calls)
            if agent["depth"] == 0:
                rt["owner_steps"] = step
                maybe_auto_clone(agent, rt)
            if agent["depth"] == 0 and rt.get("after_step"):
                rt["after_step"](agent, rt, {"calls": calls, "step": step})
            if agent["depth"] == 0 and rt.get("suspended"):
                return _stop(agent, rt, reply, "suspended", step)
            if cut_off:
                # The truncated call is in history as valid JSON now, but the
                # model still needs to be told not to paste the whole file again.
                length_hits += 1
                if length_hits > LENGTH_RETRY_LIMIT:
                    return _stop(agent, rt, reply, "length", step)
                agent["inbox"].append(length_notice(agent["frame"]))
            # Asking again after buttons that came with the reply only costs a call
            # and lets a filler line replace the real answer.
            if cut_off or not (rides_reply and str(message.get("content") or "").strip()):
                continue

        # NEO-03A eval: the reply ends the turn and _finish stops any running clone.
        if _clone_rule(rt) != "stop" and _await_clones(agent, rt):
            continue
        if not checked_finish:
            checked_finish = True
            note = _finish_check(agent, rt)
            if note:
                agent["inbox"].append(note)
                continue
        graded_note = _graded_finish_note(agent, rt)
        if graded_note:
            agent["inbox"].append(graded_note)
            continue
        if agent["depth"] == 0 and rt.get("before_reply"):
            rt["before_reply"](agent, rt)
        if agent["depth"] == 0:
            reply = _finish(agent, rt, reply)
        return _stop(agent, rt, reply, "done", step)

def _clone_rule(rt):
    """Return the policy's ``clones_at_reply``: ``stop``, ``collect``, or ``outlive``."""
    return str(rt["policy"].get("clones_at_reply") or "collect")


def _clones_outlive(agent, rt):
    """Return True when this agent may reply while its clones keep working.

    Only the owner of an interactive session may. A clone always collects its
    own clones, or their receipts would be lost when it finishes.
    """
    return agent["depth"] == 0 and _clone_rule(rt) == "outlive"


def _await_clones(agent, rt):
    """Return True when the agent must take another step before it may finish.

    An unread receipt always earns a step. When clones may not outlive the
    reply, this also blocks until one finishes, the person steers, or the
    budget runs out. Clones are never stopped silently at a reply.
    """
    jobs = rt["jobs"]
    while True:
        mine = jobs.list(owner=agent["id"], kind="agent")
        if any(job["status"] != "running" and not job["delivered"] for job in mine):
            return True
        running = [job for job in mine if job["status"] == "running"]
        if not running or _clones_outlive(agent, rt):
            return False
        if agent["cancel"].is_set() or _budget_state(rt)[1] or agent["inbox"]:
            return True
        jobs.wait(running[0]["job_id"], CLONE_WAIT_SLICE_S, agent["cancel"])


def _finish(agent, rt, reply):
    """End the owner's turn: settle its clones and shell jobs, and return the reply.

    Interactive clones and shell jobs keep running, and a harness-written footer
    naming them is appended to the reply and streamed, so the person knows what
    is still going. Under the ``stop`` rule (eval) every running clone is
    stopped, as in NEO-03A. Otherwise any clone still running (only possible
    after a budget stop) is stopped, and a reaping policy stops shell jobs too.
    """
    jobs = rt["jobs"]
    footer = ""
    if _clones_outlive(agent, rt):
        working = jobs.list(kind="agent", running_only=True)
        if working:
            rows = ["%s (%s)" % (job["job_id"], str(job["subject"])[:80]) for job in working]
            footer += "\n\nStill working in the background: %s. I will follow up when they finish." % "; ".join(rows)
    else:
        # Every clone in the tree, including grandchildren owned by a depth-1 clone.
        for job in jobs.list(kind="agent", running_only=True):
            jobs.stop(job["job_id"], "owner finished")
    live = jobs.list(owner=agent["id"], kind="shell", running_only=True)
    if live and rt["policy"]["reap_jobs_at_reply"]:
        jobs.stop_owner(agent["id"], "owner finished")
    elif live:
        rows = []
        for job in live:
            rows.append("%s `%s` (%.0fs)" % (job["job_id"], str(job["subject"])[:80], job["elapsed_s"]))
        footer += "\n\nStill running: %s. Results arrive with your next message; type /status to check." % "; ".join(rows)
    if footer:
        rt["emit"](events.text_delta_event(agent, footer))
    return reply + footer

SWEEP_SKIP_DIRS = (".git", "node_modules", ".venv", "venv", "__pycache__")


def sweep_binaries(rt):
    """Delete binary files this turn created that git does not track and the task does not name.

    A compiled file or other build product left in the workspace can make a
    correct patch fail to apply when it is graded. Only files that did not
    exist when the turn began are considered, only files holding a zero byte
    in their first 8,000 bytes count as binary, and a file named in
    ``TASK.md`` is kept. Returns the labels removed.
    """
    cwd = rt["tool_ctx"]["cwd"]
    before = rt.get("files_at_start") or set()
    task_text = _read_text(cwd, "TASK.md")
    removed = []
    for folder, dirs, files in os.walk(cwd):
        dirs[:] = [name for name in dirs if name not in SWEEP_SKIP_DIRS]
        for name in files:
            full = os.path.join(folder, name)
            label = os.path.relpath(full, cwd)
            if label in before or name in task_text or label in task_text:
                continue
            try:
                with open(full, "rb") as handle:
                    head = handle.read(8000)
            except OSError:
                continue
            if b"\0" not in head:
                continue
            try:
                os.remove(full)
            except OSError:
                continue
            removed.append(label)
    return sorted(removed)


def _files_now(cwd):
    """Return the set of file labels under ``cwd``, skipping caches and ``.git``."""
    found = set()
    for folder, dirs, files in os.walk(cwd):
        dirs[:] = [name for name in dirs if name not in SWEEP_SKIP_DIRS]
        for name in files:
            found.add(os.path.relpath(os.path.join(folder, name), cwd))
    return found


def _stop(agent, rt, reply, reason, step):
    """Finish a run: stop the agent's jobs when it was cancelled, and return the result dict.

    ``suspended`` is a pause for the person's answer, not a failure. Any other
    stop than ``done`` appends ``Stopped before finishing (...)`` so
    earlier prose cannot hide a budget, step, length, or model-error stop.
    """
    if reason == "cancelled":
        rt["jobs"].stop_owner(agent["id"], "owner cancelled")
    if (reason == "token_budget" or reason in CLOCK_STOPS) and agent["depth"] == 0:
        _keep_last_diff(rt)
    if agent["depth"] == 0 and rt["policy"].get("close_sweep"):
        removed = sweep_binaries(rt)
        if removed:
            reply = reply.rstrip() + "\n\nRemoved build files this turn created: %s." % ", ".join(removed)
    # Deliver the graded tree on every owner stop after a mirror edit, including
    # budget death: sage_tbench_001 edited the mirror and then hit token_budget.
    if agent["depth"] == 0:
        maybe_emit_delivery(rt)
    session = rt.get("session")
    interrupted = getattr(session, "interrupted_reply", None) if session is not None else None
    # A person interrupt already has the shown text. Do not append the generic stop line.
    skip_notice = reason == "cancelled" and interrupted is not None
    if reason not in ("done", "suspended") and not skip_notice:
        notice = "Stopped before finishing (%s)." % reason.replace("_", " ")
        if reply.strip():
            if notice not in reply:
                reply = reply.rstrip() + "\n" + notice
        else:
            reply = notice
    return {"reply": reply, "stop_reason": reason, "steps": step}

# ---------------------------------------------------------------------- delegation

def _normalize_goal(text):
    """Return a goal string folded for duplicate detection."""
    return " ".join(str(text or "").lower().split())

def _refuse(rt, owner, goal, reason):
    """Emit a refused-delegation record and return the outcome the model reads."""
    rt["emit"]({"type": "hotfix_neo_delegate", "agent_id": owner["id"], "decision": "refused", "reason": reason, "goal": goal[:200]})
    return {"text": "Delegation refused: %s" % reason, "is_error": True, "error_code": "delegate_refused", "exit_code": None, "job_id": ""}

def delegate(owner, rt, args, source="owner"):
    """The delegation gate: decide in the harness whether a clone may start, then start it.

    Refused: an empty goal, a caller at the leaf depth, more clones than the
    policy allows at once or per request, or a request past 75% of its wall
    budget. A goal identical to an earlier clone's returns that clone's handle
    or receipt instead of a second clone.

    ``source`` is ``owner`` for a voluntary delegate and ``harness`` for
    auto-clone. With ``neo_force_clones`` on, the clone is a full
    agent that inherits a warm copy of the parent spine; with it off, neo-01a
    read-only white-room clones return.
    """
    goal = str(args.get("goal") or "").strip()
    policy = rt["policy"]
    force = bool(policy.get("writable_clones", policy.get("neo_force_clones", True)))
    if not goal:
        return _refuse(rt, owner, goal, "the brief needs a goal.")
    if force:
        if owner["depth"] >= 2:
            return _refuse(rt, owner, goal, "grandchildren cannot delegate.")
    elif owner["depth"] > 0:
        return _refuse(rt, owner, goal, "clones cannot delegate.")
    chosen = str(args.get("specialist") or args.get("agent") or "").strip()
    roster = list(policy.get("specialists") or [])
    if args.get("specialist"):
        if chosen not in roster:
            names = ", ".join(roster) if roster else "none"
            return _refuse(rt, owner, goal, "specialist %r is not on this profile's roster (%s)." % (chosen, names))
    definition = (rt.get("custom_agents") or {}).get(chosen)
    if chosen and definition is None:
        return _refuse(rt, owner, goal, "there is no custom agent named %r." % chosen)
    if policy.get("look_before_delegate") and source == "owner" and owner["depth"] == 0:
        # The first action of a turn cannot be a delegation: the owner has not
        # yet seen what the task splits into. One look is enough.
        if int(owner["stats"].get("tool_calls") or 0) == 0 and not rt.get("looked"):
            return _refuse(rt, owner, goal, "look at the task first: read the task file or the code before delegating.")
    key = _normalize_goal("%s %s" % (chosen, goal))
    known = rt["clones"].get(key)
    if known:
        job = rt["jobs"].get(known)
        if job["status"] == "running":
            text = "Clone %s is already working on this goal; its receipt will arrive as a notice." % known
            return {"text": text, "is_error": False, "error_code": "", "exit_code": None, "job_id": known}
        job["delivered"] = True
        return {"text": receipt_text(job), "is_error": False, "error_code": "", "exit_code": None, "job_id": known}
    running = rt["jobs"].list(owner=owner["id"], kind="agent", running_only=True)
    if len(running) >= int(rt.get("max_parallel_clones") or policy["max_parallel_clones"]):
        return _refuse(rt, owner, goal, "%d clones are already running. Wait for a receipt or do this yourself." % len(running))
    if len(rt["clones"]) >= int(policy["max_clones_per_request"]):
        return _refuse(rt, owner, goal, "this request already used its %d clones. Do this yourself." % len(rt["clones"]))
    wall_s = rt.get("wall_s")
    if wall_s and time.time() - rt["started_s"] > float(wall_s) * float(policy["delegate_wall_fraction"]):
        return _refuse(rt, owner, goal, "too little time is left for a clone to help. Finish the work yourself.")

    brief = render_brief(args, force_clones=force, frame=owner.get("frame") or "delegate_first")
    where = [str(path) for path in (args.get("where") or []) if str(path).strip()]
    clone_cancel = threading.Event()
    child_depth = int(owner["depth"]) + 1
    capability = "full" if force else "read"
    clone_steps = _clone_step_budget(rt, policy, force)
    # Snapshot on the parent thread so later parent edits cannot rewrite the
    # clone spine. A depth-1 clone that starts a grandchild forks its own
    # messages the same way, which already contain the owner fork plus the
    # clone's work. Switch off keeps the neo-01a white room.
    parent_messages = None
    parent_files_read = None
    parent_files_changed = None
    forked_messages = 0
    warm = str(policy.get("clone_context") or "warm") == "warm"
    if force and warm:
        parent_messages = copy.deepcopy(owner["messages"])
        parent_files_read = list(owner["ledger"]["files_read"])
        parent_files_changed = list(owner["ledger"]["files_changed"])
        forked_messages = len(parent_messages)

    def _run_clone(job_id):
        clone = new_agent(
            job_id,
            "clone",
            rt["system_text"],
            clone_cancel,
            depth=child_depth,
            force_clones=force,
        )
        if force and warm:
            clone["messages"] = copy.deepcopy(parent_messages)
            clone["ledger"]["files_read"] = list(parent_files_read)
            clone["ledger"]["files_changed"] = list(parent_files_changed)
        task = brief
        if definition is not None:
            task = "%s\n\nYou are the custom agent %r. Follow these instructions:\n%s" % (brief, chosen, definition["prompt"])
            if definition.get("tools") is not None:
                clone["allowed_tools"] = allowed_tool_names(definition["tools"])
        box = None
        isolate = rt.get("isolation")
        if isolate is not None and force:
            box = isolate(job_id, where, (owner.get("box") or rt["tool_ctx"])["cwd"])
            clone["box"] = box
            task = "%s\n%s" % (task, box["note"]) if box["note"] else task
        clone["messages"].append({"role": "user", "content": task})
        lane = {
            "type": "hotfix_delegation_node",
            "run_id": job_id,
            "parent_run_id": None if owner["depth"] == 0 else owner["id"],
            "role": "clone",
            "hop": child_depth,
        }
        rt["emit"](dict(lane, phase="started", contract={"role": "clone", "objective": goal}))
        status = "failed"
        try:
            result = run_agent(clone, rt, clone_steps)
            for child in rt["jobs"].list(owner=job_id, kind="agent", running_only=True):
                rt["jobs"].stop(child["job_id"], "clone finished")
            receipt = build_receipt(job_id, clone, result)
            if box is not None:
                receipt = box["finish"](receipt)
                if owner["depth"] == 0:
                    rt["tool_ctx"]["changed"].update(receipt["files_changed"])
            status = receipt["status"]
            return receipt
        finally:
            seconds = round(time.time() - clone["stats"]["started_s"], 1)
            actions = clone["stats"]["tool_calls"]
            rt["emit"](dict(lane, phase="finished", status=status, seconds=seconds, actions=actions))

    job = rt["jobs"].start_agent(owner["id"], goal, _run_clone, clone_cancel, paths=where)
    rt["clones"][key] = job["job_id"]
    event = {
        "type": "hotfix_neo_delegate",
        "agent_id": owner["id"],
        "decision": "started",
        "job_id": job["job_id"],
        "goal": goal[:200],
    }
    if force:
        event["source"] = source
        event["capability"] = capability
        event["context"] = "warm_spine" if warm else "cold"
        event["depth"] = child_depth
        event["forked_messages"] = forked_messages
    rt["emit"](event)
    text = "Started clone %s on: %s\nIts receipt arrives as a notice. Keep working on your remaining slice." % (job["job_id"], goal)
    return {"text": text, "is_error": False, "error_code": "", "exit_code": None, "job_id": job["job_id"]}

def _clone_step_budget(rt, policy, force):
    """Return the clone step budget: remaining owner steps when forced, else the 01A cap."""
    if not force:
        return int(policy["clone_max_steps"])
    owner_max = int(rt.get("owner_max_steps") or policy["max_steps"])
    owner_steps = int(rt.get("owner_steps") or 0)
    remaining = owner_max - owner_steps
    if remaining < 1:
        remaining = 1
    return remaining

def render_brief(args, force_clones=True, frame="delegate_first"):
    """Return the first user message a clone receives, built from the delegate arguments.

    The phrase ``You are a clone`` is the fixture marker. Keep it in both briefs.
    ``frame`` picks the read tool names the brief mentions.
    """
    if force_clones:
        lines = [
            "You are a clone: a full agent working a slice for another agent. You have the same tools as the owner.",
            "Goal: %s" % str(args.get("goal") or "").strip(),
        ]
        if str(args.get("why") or "").strip():
            lines.append("Why it matters: %s" % str(args["why"]).strip())
        where = [str(path) for path in (args.get("where") or []) if str(path).strip()]
        if where:
            lines.append("Start from: %s" % ", ".join(where))
        if str(args.get("done_when") or "").strip():
            lines.append("Done when: %s" % str(args["done_when"]).strip())
        lines.append("Change your slice, run a check that can fail, and report files_changed.")
        lines.append("You have the parent conversation up to spawn. Use it; do not rediscover work already done.")
        return "\n".join(lines)
    lines = [
        "You are a clone: a read-only investigator working for another agent. You have %s and %s only."
        % (shown_name("file_read", frame), shown_name("file_search", frame)),
        "Goal: %s" % str(args.get("goal") or "").strip(),
    ]
    if str(args.get("why") or "").strip():
        lines.append("Why it matters: %s" % str(args["why"]).strip())
    where = [str(path) for path in (args.get("where") or []) if str(path).strip()]
    if where:
        lines.append("Start from: %s" % ", ".join(where))
    if str(args.get("done_when") or "").strip():
        lines.append("Done when: %s" % str(args["done_when"]).strip())
    lines.append("Answer directly with file paths and line numbers, in under 300 words, then stop.")
    return "\n".join(lines)

def build_receipt(job_id, clone, result):
    """Return the receipt dict for a finished clone, built from its ledger and stats."""
    reason = result["stop_reason"]
    status = "done"
    outcome = result["reply"]
    if reason == "cancelled":
        status = "stopped"
    elif reason == "model_error":
        status = "failed"
    elif reason != "done":
        outcome = "(%s; partial) %s" % (reason.replace("_", " "), outcome)
    if len(outcome) > CLONE_OUTCOME_CHARS:
        outcome = outcome[:CLONE_OUTCOME_CHARS] + " [truncated]"
    stats = clone["stats"]
    return {
        "job_id": job_id,
        "status": status,
        "outcome": outcome,
        "files_read": list(clone["ledger"]["files_read"]),
        "files_changed": list(clone["ledger"]["files_changed"]),
        "cost": {
            "seconds": round(time.time() - stats["started_s"], 1),
            "usd": round(stats["cost_usd"], 6),
            "calls": stats["calls"],
        },
    }

# ---------------------------------------------------------------------- auto-clone

def _note_explore_step(agent, calls):
    """Count an owner step that only explored (read, search, shell, job) and wrote nothing."""
    names = [canonical_name(call.get("name") or "") for call in calls]
    mutating = [name for name in names if name in ("file_edit", "file_write")]
    if mutating:
        agent["explore_steps"] = 0
        return
    explore = ("file_read", "file_search", "shell", "job")
    if names and all(name in explore for name in names):
        agent["explore_steps"] = int(agent.get("explore_steps") or 0) + 1

def _is_test_path(label):
    """Return True when ``label`` is a test file or lives under a tests directory."""
    parts = str(label or "").replace("\\", "/").split("/")
    base = parts[-1] if parts else ""
    if "tests" in parts or "test" in parts:
        return True
    if base.startswith("test_") or base.endswith("_test.py"):
        return True
    return False

def _is_source_label(label):
    """Return True when ``label`` is a source file auto-clone may assign as a slice."""
    if _is_test_path(label):
        return False
    base = os.path.basename(str(label or ""))
    if base.upper() == "TASK.MD":
        return False
    _, ext = os.path.splitext(base)
    return ext.lower() in SOURCE_EXTS

def list_source_files(cwd, cache=None):
    """Return workspace-relative source files, skipping tests and vendor trees.

    Prefer the session cache when it already has a map. Otherwise walk with
    the same skip list. Callers on the turn-start path pass the cache so a
    greeting does not wait on a full scan.
    """
    found = []
    if cache is not None and cache.has_map():
        for label in cache.paths():
            if _is_source_label(label):
                found.append(label)
        found.sort()
        return found
    root = os.path.realpath(cwd)
    for dirpath, dirs, names in os.walk(root):
        dirs[:] = [name for name in dirs if name not in SOURCE_SKIP_DIRS]
        for name in names:
            full = os.path.join(dirpath, name)
            label = os.path.relpath(full, root)
            if _is_source_label(label):
                found.append(label)
    found.sort()
    return found

def is_repo_workspace(cwd, cache=None):
    """Return True when the workspace looks like a multi-file repo, not a single-file local task.

    Detection is by shape on disk. Docker is never launched. A workspace whose
    only source file is ``solution.py`` (BigCodeBench / LiveCodeBench) stays
    at an agent headcount of one.
    """
    sources = list_source_files(cwd, cache=cache)
    return len(sources) >= 2

def _task_md_read(agent):
    """Return True when the owner has read TASK.md through the file_read tool."""
    for label in agent["ledger"]["files_read"]:
        if os.path.basename(str(label)).upper() == "TASK.MD":
            return True
    return False

def _read_text(cwd, label):
    """Return the text of a workspace file, or ``""`` when it cannot be read."""
    full = os.path.join(cwd, label)
    try:
        with open(full, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""

def _named_source_files(cwd, text):
    """Return existing source files named in ``text``, in first-seen order."""
    found = []
    root = os.path.realpath(cwd)
    for match in _FILE_TOKEN_RE.findall(str(text or "")):
        raw = match.lstrip("./")
        full = os.path.realpath(os.path.join(root, raw))
        if full != root and not full.startswith(root + os.sep):
            continue
        if not os.path.isfile(full):
            continue
        label = os.path.relpath(full, root)
        if _is_source_label(label) and label not in found:
            found.append(label)
    return found

def _changed_labels(rt, agent):
    """Return the set of files this turn has already written."""
    changed = set(rt["tool_ctx"].get("changed") or [])
    for label in agent["ledger"]["files_changed"]:
        changed.add(label)
    return changed

def _unwritten(labels, changed):
    """Return labels that are not yet in the changed set."""
    out = []
    for label in labels:
        if label not in changed:
            out.append(label)
    return out

def _opened_source_files(agent):
    """Return source files the owner has opened, in ledger order."""
    found = []
    for label in agent["ledger"]["files_read"]:
        if _is_source_label(label) and label not in found:
            found.append(label)
    return found

def _contract_named_files(agent, cwd):
    """Return source files named by TASK.md or by a test file the owner has read."""
    named = []
    task_text = _read_text(cwd, "TASK.md")
    for label in _named_source_files(cwd, task_text):
        if label not in named:
            named.append(label)
    for label in agent["ledger"]["files_read"]:
        if not _is_test_path(label):
            continue
        for named_label in _named_source_files(cwd, _read_text(cwd, label)):
            if named_label not in named:
                named.append(named_label)
    return named

def _auto_clone_slices(agent, rt):
    """Return disjoint source-file slices for auto-clone, or ``[]`` when none can be named."""
    cwd = rt["tool_ctx"]["cwd"]
    changed = _changed_labels(rt, agent)
    named = _unwritten(_contract_named_files(agent, cwd), changed)
    if len(named) >= 2:
        return named
    opened = _unwritten(_opened_source_files(agent), changed)
    if len(opened) >= 2:
        return opened
    listed = _unwritten(list_source_files(cwd, cache=rt.get("workspace_cache")), changed)
    if len(listed) >= 2:
        return listed
    return []

def _auto_clone_trigger(agent, rt):
    """Return True when any 01B auto-clone trigger has fired."""
    cwd = rt["tool_ctx"]["cwd"]
    changed = _changed_labels(rt, agent)
    named = _contract_named_files(agent, cwd)
    unwritten_named = _unwritten(named, changed)
    if len(named) >= 2 and unwritten_named:
        return True
    opened = _opened_source_files(agent)
    if len(opened) >= 2 and not _workspace_changed(rt):
        return True
    trigger = (rt.get("policy") or {}).get("auto_clone_explore_steps", EXPLORE_STEP_TRIGGER)
    if int(agent.get("explore_steps") or 0) >= int(trigger) and not agent["ledger"]["files_changed"]:
        return True
    return False

def maybe_auto_clone(agent, rt):
    """Start auto-clone: writable clones the harness launches when a repo trial is still serial.

    Fires once per turn, after TASK.md is read, on a multi-file workspace, when
    any doctrine trigger is true. The owner keeps the first named slice and
    keeps working. Single-file local tasks run at an agent headcount of one. The switch
    ``neo_force_clones`` turns writable clones and auto-clone off.
    """
    policy = rt["policy"]
    if not bool(policy.get("auto_clone", policy.get("neo_force_clones", True))):
        return
    if rt.get("auto_clone_started"):
        return
    if agent["depth"] != 0:
        return
    if not _task_md_read(agent):
        return
    cwd = rt["tool_ctx"]["cwd"]
    if not is_repo_workspace(cwd, cache=rt.get("workspace_cache")):
        return
    if not _auto_clone_trigger(agent, rt):
        return
    slices = _auto_clone_slices(agent, rt)
    if len(slices) < 2:
        return
    rt["auto_clone_started"] = True
    owner_slice = slices[0]
    started = []
    for path in slices[1:]:
        args = {
            "goal": "Change %s, run a check that can fail, and report files_changed." % path,
            "why": "This file is an independent unwritten slice of the repo task.",
            "where": [path],
            "done_when": "The slice is changed, a check that can fail has been run, and files_changed is reported.",
        }
        outcome = delegate(agent, rt, args, source="harness")
        if outcome.get("job_id") and not outcome.get("is_error"):
            started.append("%s on %s" % (outcome["job_id"], path))
        if outcome.get("is_error"):
            break
    if started:
        note = (
            "Harness started auto-clone. You keep %s. Clones: %s. "
            "Keep working on your remaining slice and collect receipts as notices."
            % (owner_slice, "; ".join(started))
        )
        agent["inbox"].append(note)
