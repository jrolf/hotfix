"""The one agent loop, shared by the owner and its clones, plus the delegation gate.

An agent is a plain dict::

    {"id": "owner" | "j4", "kind": "owner" | "clone", "depth": 0 | 1,
     "capability": "full" | "read", "messages": [...], "cancel": threading.Event(),
     "ledger": {"files_read": [], "files_changed": [], "commands": []},
     "stats": {"calls": 0, "prompt_tokens": 0, ...}, "inbox": []}

``run_agent(agent, rt)`` delivers notices, fits context, calls the model, and
runs tools until a reply or an explicit stop. ``rt`` is the per-turn runtime:

    make_llm, price, emit, jobs, tool_ctx, system_text, policy, params,
    cap_tokens, started_s, totals, clones.
"""

import inspect
import json
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from hotfix_harness.neo import events
from hotfix_harness.neo.context import fit_context, wire_messages
from hotfix_harness.neo.policy import PolicyError, resolve_path
from hotfix_harness.neo.tools import READ_TOOLS, receipt_text, run_tool, tool_schemas

WARN_FRACTION = 0.85
CLONE_OUTCOME_CHARS = 3000
NOTICE_HEADER = "[Harness notice]"
# A completion that hits the output cap is not an answer. Ask the model to
# continue with a tool call; stop only after this many cut-off replies.
LENGTH_RETRY_LIMIT = 3
LENGTH_NOTICE = (
    "Your last reply was cut off at the output token limit, so it is not a finished answer. "
    "Do not paste a whole file as text. Call write or edit to change files, or give a short reply."
)
# Path-like tokens in TASK.md or the task text. Source files only; tests are not write targets.
_NAMED_PATH_RE = re.compile(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9]+")
_SOURCE_EXTS = (
    ".py", ".js", ".ts", ".jsx", ".tsx", ".rs", ".go", ".java", ".c", ".cc", ".cpp",
    ".h", ".hpp", ".rb", ".php", ".cs", ".swift", ".kt", ".m", ".mm",
)
_SKIP_WALK = (".git", "__pycache__", "node_modules", ".venv", "venv")
# Owner skip receipt: ``skip indexes.py`` or ``SKIP: sphinx/domains/cpp.py``.
_SKIP_RE = re.compile(r"\bskip(?:ping)?\s*:?\s*[`'\"]?([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)", re.I)
EMPTY_DONE_NOTE = (
    "You are finishing without having changed any file. Write the change now. "
    "A reply that only explains why no change is needed is not enough."
)

def new_agent(agent_id, kind, system_text, cancel=None):
    """Return a fresh agent dict; clones get depth 1 and read capability.

    Example::

        >>> owner = new_agent("owner", "owner", "You are Hotfix.")
        >>> owner["depth"], owner["capability"], owner["messages"][0]["role"]
        (0, 'full', 'system')
    """
    is_clone = kind == "clone"
    return {
        "id": agent_id,
        "kind": kind,
        "depth": 1 if is_clone else 0,
        "capability": "read" if is_clone else "full",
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

    def _on_event(event):
        kind = event.get("type")
        if kind == "text_delta" and event.get("delta"):
            emit(events.text_delta_event(agent, event["delta"], "text"))
        elif kind == "reasoning_delta" and event.get("delta"):
            emit(events.text_delta_event(agent, event["delta"], "thinking"))

    params = dict(rt.get("params") or {})
    try:
        return call_model(llm, agent["messages"], tools, params, agent["cancel"], _on_event)
    except Exception as exc:
        text = str(exc).lower()
        timed_out = isinstance(exc, TimeoutError) or "timeout" in text or "timed out" in text
        wall_s = rt.get("wall_s")
        wall_ok = (not wall_s) or (time.time() - rt["started_s"]) < float(wall_s) - 2.0
        if agent["cancel"].is_set() or not (getattr(exc, "retryable", False) or timed_out) or not wall_ok:
            raise
        time.sleep(1.0)
        return call_model(llm, agent["messages"], tools, params, agent["cancel"], _on_event)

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
    """Run one step's tool calls (independent reads in parallel) and append their results."""
    ctx = dict(rt["tool_ctx"])
    ctx["agent"] = agent
    ctx["cancel"] = agent["cancel"]
    if agent["depth"] == 0:
        ctx["delegate"] = lambda args: delegate(agent, rt, args)
    emit = rt["emit"]
    for call in calls:
        emit(events.tool_start_event(agent, call, step, len(calls), cwd=ctx["cwd"]))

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
        elif (call.get("name") or "") == "search":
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
            if (call.get("name") or "") in ("edit", "write"):
                _snapshot_original(rt, (call.get("arguments") or {}).get("path"))
            outcome = run_tool(ctx, call.get("name") or "", call.get("arguments") or {})
        return outcome, time.monotonic() - started

    parallel = len(calls) > 1 and all(call.get("name") in READ_TOOLS for call in calls)
    if parallel:
        with ThreadPoolExecutor(max_workers=min(8, len(calls))) as pool:
            results = list(pool.map(_one, calls))
    else:
        results = [_one(call) for call in calls]

    for call, (outcome, elapsed) in zip(calls, results):
        emit(events.tool_end_event(agent, call, outcome, elapsed))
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
    with rt["lock"]:
        inbox = list(agent["inbox"])
        agent["inbox"][:] = []
    parts.extend(inbox)
    if not parts:
        return 0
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
    """Return True when the NEO-01D land-write switch is on for this turn."""
    land = rt.get("land") or {}
    if land:
        return bool(land.get("enabled"))
    return bool((rt.get("policy") or {}).get("land_write"))


def _is_source_label(label):
    """Return True when ``label`` is a source file the land-write gate may police.

    Test files, ``TASK.md``, and the baseline manifest are not write targets.
    """
    path = str(label or "").replace("\\", "/").lstrip("./")
    if not path or path == "TASK.md" or path.endswith("/TASK.md"):
        return False
    base = os.path.basename(path)
    if path.startswith("tests/") or "/tests/" in path or base.startswith("test_") or base.endswith("_test.py"):
        return False
    lower = path.lower()
    for ext in _SOURCE_EXTS:
        if lower.endswith(ext):
            return True
    return False


def parse_named_source_files(cwd, *texts):
    """Return workspace source files named in ``TASK.md`` or the given task texts.

    A token matches when that relative path exists, or when exactly the files
    with that basename exist under ``cwd``. Example: ``indexes.py`` in TASK.md
    names ``astropy/table/indexes.py`` when that is the workspace file.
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
    for root, dirs, names in os.walk(cwd):
        dirs[:] = [name for name in dirs if name not in _SKIP_WALK]
        for name in names:
            rel = os.path.relpath(os.path.join(root, name), cwd).replace("\\", "/")
            if not _is_source_label(rel):
                continue
            by_base.setdefault(name, []).append(rel)
    for match in _NAMED_PATH_RE.findall(blob):
        label = match.lstrip("./")
        candidates = []
        direct = os.path.join(cwd, label)
        if os.path.isfile(direct) and _is_source_label(label):
            candidates.append(label.replace("\\", "/"))
        else:
            candidates.extend(by_base.get(os.path.basename(label), []))
        for rel in candidates:
            if rel not in seen:
                seen.add(rel)
                found.append(rel)
    return found


def make_land_state(cwd, task_text, policy):
    """Return the per-turn land-write state dict.

    ``enabled`` follows ``policy["land_write"]``. Named files are parsed once
    at turn start from ``TASK.md`` and the person's task text.
    """
    enabled = bool((policy or {}).get("land_write"))
    named = parse_named_source_files(cwd, task_text) if enabled else []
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
    if rt["policy"]["require_change"] and not _workspace_changed(rt):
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
        if fraction >= WARN_FRACTION and not warned:
            warned = True
            agent["inbox"].append("Budget warning: %d%% of this task's time or token budget is used. Converge now." % int(fraction * 100))
        if step == max_steps - 1:
            agent["inbox"].append("This is your last step. Answer now with what you have; do not call tools.")
        _deliver_notices(agent, rt)
        fit_context(agent["messages"], rt["cap_tokens"])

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
                agent["inbox"].append(LENGTH_NOTICE)
                continue
        if calls:
            _run_calls(agent, rt, calls, step)
            if cut_off:
                # The truncated call is in history as valid JSON now, but the
                # model still needs to be told not to paste the whole file again.
                length_hits += 1
                if length_hits > LENGTH_RETRY_LIMIT:
                    return _stop(agent, rt, reply, "length", step)
                agent["inbox"].append(LENGTH_NOTICE)
            continue

        if not checked_finish:
            checked_finish = True
            note = _finish_check(agent, rt)
            if note:
                agent["inbox"].append(note)
                continue
        if agent["depth"] == 0:
            reply = _finish(agent, rt, reply)
        return _stop(agent, rt, reply, "done", step)

def _finish(agent, rt, reply):
    """End the owner's turn: stop its clones, reap or keep its shell jobs, and return the reply.

    A reply ends the turn, so running clones are stopped (their partial receipts
    stay in the job table). Under a reaping policy (eval) shell jobs are stopped
    too. Otherwise they keep running, and a harness-written footer naming them is
    appended to the reply and streamed, so the person knows what is still going.
    """
    jobs = rt["jobs"]
    for job in jobs.list(owner=agent["id"], kind="agent", running_only=True):
        jobs.stop(job["job_id"], "owner finished")
    live = jobs.list(owner=agent["id"], kind="shell", running_only=True)
    if not live:
        return reply
    if rt["policy"]["reap_jobs_at_reply"]:
        jobs.stop_owner(agent["id"], "owner finished")
        return reply
    rows = []
    for job in live:
        rows.append("%s `%s` (%.0fs)" % (job["job_id"], str(job["subject"])[:80], job["elapsed_s"]))
    footer = "\n\nStill running: %s. Results arrive with your next message; type /status to check." % "; ".join(rows)
    rt["emit"](events.text_delta_event(agent, footer))
    return reply + footer

def _stop(agent, rt, reply, reason, step):
    """Finish a run: stop the agent's jobs when it was cancelled, and return the result dict.

    Any stop other than ``done`` appends ``Stopped before finishing (...)`` so
    earlier prose cannot hide a budget, step, length, or model-error stop.
    """
    if reason == "cancelled":
        rt["jobs"].stop_owner(agent["id"], "owner cancelled")
    if reason == "token_budget" and agent["depth"] == 0:
        _keep_last_diff(rt)
    if reason != "done":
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

def delegate(owner, rt, args):
    """The delegation gate: decide in the harness whether a clone may start, then start it.

    Refused: an empty goal, a caller that is itself a clone, more clones than
    the policy allows at once or per request, or a request past 75% of its
    wall budget. A goal identical to an earlier clone's returns that clone's
    handle or receipt instead of a second clone.
    """
    goal = str(args.get("goal") or "").strip()
    policy = rt["policy"]
    if not goal:
        return _refuse(rt, owner, goal, "the brief needs a goal.")
    if owner["depth"] > 0:
        return _refuse(rt, owner, goal, "clones cannot delegate.")
    key = _normalize_goal(goal)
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

    brief = render_brief(args)
    where = [str(path) for path in (args.get("where") or []) if str(path).strip()]
    clone_cancel = threading.Event()

    def _run_clone(job_id):
        clone = new_agent(job_id, "clone", rt["system_text"], clone_cancel)
        clone["messages"].append({"role": "user", "content": brief})
        result = run_agent(clone, rt, int(policy["clone_max_steps"]))
        return build_receipt(job_id, clone, result)

    job = rt["jobs"].start_agent(owner["id"], goal, _run_clone, clone_cancel, paths=where)
    rt["clones"][key] = job["job_id"]
    rt["emit"]({"type": "hotfix_neo_delegate", "agent_id": owner["id"], "decision": "started", "job_id": job["job_id"], "goal": goal[:200]})
    text = "Started clone %s on: %s\nIts receipt arrives as a notice. Keep working on the main line." % (job["job_id"], goal)
    return {"text": text, "is_error": False, "error_code": "", "exit_code": None, "job_id": job["job_id"]}

def render_brief(args):
    """Return the first user message a clone receives, built from the delegate arguments."""
    lines = [
        "You are a clone: a read-only investigator working for another agent. You have read and search only.",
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
        "cost": {
            "seconds": round(time.time() - stats["started_s"], 1),
            "usd": round(stats["cost_usd"], 6),
            "calls": stats["calls"],
        },
    }
