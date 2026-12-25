"""Event records the NEO kernel emits, in the shapes every Hotfix client already reads.

The kernel never prints. It hands plain dicts to one emitter callable, and the
conversation engine stamps and fans them out (TUI, JSONL, SAGE adapter):

    message_update        streamed text or thinking deltas (role, hop, channel)
    tool_execution_start  one tool call begins (toolCallId, toolName, args, turn)
    tool_execution_end    one tool call ends (isError, error_code, elapsed_s, job_id)
    hotfix_mmu_telemetry  token and dollar usage of one model call
    hotfix_neo_*          kernel-specific records (route, job, delegate, notice, write_commit, graded_sync, skill, close)
"""

import os
import re
import threading


# Shell commands that reach the network. SAGE counts these attempts, so the
# start event flags them; the pattern is deliberately coarse.
_NETWORK_PATTERN = re.compile(
    r"\b(curl|wget|pip3? install|uv (pip|add|sync)|npm (i|install|ci)|pnpm (i|install|add)|"
    r"yarn (add|install)|git (clone|fetch|pull)|cargo (fetch|install)|go get)\b"
)

RESULT_PREFIX_CHARS = 200
RESULT_EVENT_CHARS = 4000


def make_emitter(fn=None):
    """Return ``emit(event)`` that forwards to ``fn`` and never raises into the kernel.

    ``fn`` may be ``None`` (events are dropped). The lock keeps events from clone
    threads and the owner thread from interleaving inside one listener call.

    Example::

        >>> seen = []
        >>> emit = make_emitter(seen.append)
        >>> emit({"type": "hotfix_neo_close"})
        >>> seen[0]["type"]
        'hotfix_neo_close'
    """
    lock = threading.Lock()

    def emit(event):
        if fn is None:
            return
        with lock:
            try:
                fn(event)
            except Exception:
                # A broken listener must never break a turn.
                pass

    return emit


def agent_role(agent):
    """Return ``("owner", 0)`` or ``("clone", 1)`` for an agent dict."""
    if agent["kind"] == "clone":
        return "clone", 1
    return "owner", 0


def text_delta_event(agent, delta, channel="text"):
    """Return a ``message_update`` record for one streamed delta (``channel`` text or thinking)."""
    role, hop = agent_role(agent)
    return {
        "type": "message_update",
        "agent_id": agent["id"],
        "role": role,
        "hop": hop,
        "delta": delta,
        "channel": channel,
    }


def trace_args(name, args, cwd=None):
    """Return the short argument summary SAGE prints in trajectories for one tool call.

    Absolute workspace paths become relative when ``cwd`` is given, so a trial
    directory named ``...scicode...`` is not counted as a benchmark search.
    """
    keep = ("path", "pattern", "command", "id", "goal", "glob", "start", "limit")
    out = {}
    for key in keep:
        if key in args:
            value = args[key]
            if key == "path" and cwd and isinstance(value, str):
                value = _relative_trace_path(value, cwd)
            if isinstance(value, str) and len(value) > 300:
                value = value[:300] + "..."
            out[key] = value
    return out


def _relative_trace_path(path, cwd):
    """Return ``path`` relative to ``cwd`` when it resolves inside the workspace."""
    raw = str(path or "").strip()
    if not raw:
        return raw
    real = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(cwd, raw))
    root = os.path.realpath(cwd)
    if real == root or real.startswith(root + os.sep):
        return os.path.relpath(real, root)
    return raw


def is_network_command(command):
    """Return True when a shell command looks like it reaches the network."""
    return bool(_NETWORK_PATTERN.search(str(command or "")))


def tool_start_event(agent, call, step, batch_size, cwd=None):
    """Return a ``tool_execution_start`` record for one parsed tool call dict."""
    role, hop = agent_role(agent)
    args = call.get("arguments") or {}
    return {
        "type": "tool_execution_start",
        "agent_id": agent["id"],
        "role": role,
        "hop": hop,
        "turn": step,
        "batch_size": batch_size,
        "toolCallId": call.get("id") or "",
        "toolName": call.get("name") or "",
        "args": args,
        "trace_args": trace_args(call.get("name") or "", args, cwd=cwd),
        "network_attempt": call.get("name") == "shell" and is_network_command(args.get("command")),
    }


def tool_end_event(agent, call, outcome, elapsed_s):
    """Return a ``tool_execution_end`` record from a tool outcome dict (see ``tools.run_tool``)."""
    role, hop = agent_role(agent)
    text = outcome.get("text") or ""
    return {
        "type": "tool_execution_end",
        "agent_id": agent["id"],
        "role": role,
        "hop": hop,
        "toolCallId": call.get("id") or "",
        "toolName": call.get("name") or "",
        "isError": bool(outcome.get("is_error")),
        "exit_code": outcome.get("exit_code"),
        "error_code": outcome.get("error_code") or "",
        "result_prefix": text[:RESULT_PREFIX_CHARS],
        "result": text[:RESULT_EVENT_CHARS],
        "elapsed_s": round(float(elapsed_s), 3),
        "job_id": outcome.get("job_id") or "",
    }


def telemetry_event(agent, usage, cost_usd):
    """Return a ``hotfix_mmu_telemetry`` record for one model call's usage dict."""
    usage = usage or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    cached = int(usage.get("cached_tokens") or usage.get("cache_read_input_tokens") or 0)
    ratio = 0.0
    if prompt:
        ratio = round(cached / float(prompt), 4)
    role, hop = agent_role(agent)
    return {
        "type": "hotfix_mmu_telemetry",
        "agent_id": agent["id"],
        "role": role,
        "hop": hop,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "step_total_tokens": prompt + completion,
        "cached_tokens": cached,
        "cache_hit_ratio": ratio,
        "cost_usd": round(float(cost_usd or 0.0), 6),
    }
