"""The memory ladder and the admission step, as pure functions.

A turn is started only when the worst case still fits. The ladder is the
backstop when memory grows after a turn has already started.
"""


def ladder(total_mb, values):
    """Return ``normal``, ``hold``, ``trim``, or ``kill`` for the current total.

    The lines come from settings: at or above ``admit_line_mb`` is hold, at or
    above ``trim_line_mb`` is trim, at or above ``kill_line_mb`` is kill.
    """
    admit_line = values.get("admit_line_mb", 3584)
    trim_line = values.get("trim_line_mb", 4096)
    kill_line = values.get("kill_line_mb", 4608)
    if total_mb >= kill_line:
        return "kill"
    if total_mb >= trim_line:
        return "trim"
    if total_mb >= admit_line:
        return "hold"
    return "normal"


def admit(chat, world, values):
    """Return one reason string for whether this chat may start or send a turn.

    Reasons are checked in this order: paused, held by Coder, busy, spend
    limit, rate limit, send to a resident worker, turn limit, memory wait,
    otherwise start a worker.
    """
    if chat.get("paused"):
        return "paused"
    if world.get("lease") != "server":
        return "held-by-coder"
    if world.get("busy"):
        return "busy"
    spent = world.get("spent_today") or 0
    limit = values.get("daily_spend_limit_usd", 5.0)
    if spent >= limit:
        return "spend-limit"
    turns_last_hour = world.get("turns_last_hour") or 0
    rate = values.get("turns_per_chat_per_hour", 30)
    if turns_last_hour >= rate:
        return "rate-limit"
    if world.get("has_worker"):
        return "send-to-worker"
    running = world.get("running_turns") or 0
    max_running = values.get("max_running_turns", 2)
    if running >= max_running:
        return "turn-limit"
    total_mb = world.get("total_mb") or 0
    worker_cap = values.get("worker_cap_mb", 1536)
    admit_line = values.get("admit_line_mb", 3584)
    if total_mb + worker_cap > admit_line:
        return "memory-wait"
    return "start-worker"


def pick_idle(workers):
    """Return the key of the least recently used idle worker, or ``""``."""
    chosen = ""
    chosen_used = None
    for key, info in (workers or {}).items():
        if not isinstance(info, dict):
            continue
        if info.get("busy"):
            continue
        last_used = info.get("last_used") or 0
        if chosen_used is None or last_used < chosen_used:
            chosen = key
            chosen_used = last_used
    return chosen


def pick_largest(workers):
    """Return the key of the worker with the largest ``rss_mb``, or ``""``."""
    chosen = ""
    chosen_rss = None
    for key, info in (workers or {}).items():
        if not isinstance(info, dict):
            continue
        rss = info.get("rss_mb") or 0
        if chosen_rss is None or rss > chosen_rss:
            chosen = key
            chosen_rss = rss
    return chosen
