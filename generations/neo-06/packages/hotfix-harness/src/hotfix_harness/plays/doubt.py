"""A pure doubt meter for one coding turn.

Doubt is evidence the harness can see: exploration before the first write,
rewrites, failed runs, clock notices, and how well the close was checked.
Nothing here names a benchmark, a model, or a task type. The functions do
no I/O and make no model call, so a lab can import them and replay a
recorded trial.
"""


# Caps keep one noisy signal from saturating the meter by itself.
_CAPS = {
    "explore_step": 0.30,
    "rewrite": 0.45,
    "failed_run": 0.30,
}


def new_doubt_state():
    """Return a fresh doubt state with empty counters and reasons."""
    return {
        "steps": 0,
        "explore_steps": 0,
        "wrote": False,
        "writes": {},
        "rewrites": 0,
        "failed_runs": 0,
        "clock_notices": [],
        "close": {},
        "reasons": [],
    }


def note_step(state, facts):
    """Add one owner step to the doubt state.

    ``facts`` is ``{"tools": [...], "wrote_paths": [...], "notices": [...]}``.
    Each tool row may carry ``name``, ``ok``, ``error_code``, ``path``, and
    ``exit_code``.
    """
    state["steps"] = int(state.get("steps") or 0) + 1
    wrote_paths = list(facts.get("wrote_paths") or [])
    tools = list(facts.get("tools") or [])
    wrote_now = False
    for path in wrote_paths:
        if path:
            wrote_now = True
            break
    if not state.get("wrote") and not wrote_now:
        state["explore_steps"] = int(state.get("explore_steps") or 0) + 1
    for path in wrote_paths:
        if not path:
            continue
        counts = state.setdefault("writes", {})
        previous = int(counts.get(path) or 0)
        counts[path] = previous + 1
        if previous >= 1:
            state["rewrites"] = int(state.get("rewrites") or 0) + 1
        state["wrote"] = True
    if state.get("wrote"):
        for tool in tools:
            name = str(tool.get("name") or "")
            if name != "shell":
                continue
            exit_code = tool.get("exit_code")
            ok = tool.get("ok")
            failed = False
            if exit_code is not None:
                failed = int(exit_code) != 0
            elif ok is False:
                failed = True
            if failed:
                state["failed_runs"] = int(state.get("failed_runs") or 0) + 1
    notices = state.setdefault("clock_notices", [])
    for notice in facts.get("notices") or []:
        text = str(notice or "")
        if text and text not in notices:
            notices.append(text)
    return state


def note_close(state, facts):
    """Record the close facts used at the moment the owner says it is done."""
    state["close"] = {
        "ran_after_last_write": bool(facts.get("ran_after_last_write")),
        "last_run_ok": facts.get("last_run_ok"),
        "files_changed": int(facts.get("files_changed") or 0),
        "existing_test_ran_clean": bool(facts.get("existing_test_ran_clean")),
    }
    return state


def _add(value, reasons, amount, phrase):
    """Add a signed amount and keep a plain reason when the amount is nonzero."""
    if not amount:
        return value
    reasons.append(phrase)
    return value + float(amount)


def doubt_now(state, weights):
    """Return ``(value, reasons)`` with value clamped to 0..1.

    Reasons are short plain phrases such as ``"3 rewrites of solution.py"``.
    """
    weights = weights or {}
    reasons = []
    value = 0.0

    explore = int(state.get("explore_steps") or 0)
    extra = max(0, explore - 4)
    if extra and not state.get("wrote"):
        amount = min(_CAPS["explore_step"], extra * float(weights.get("explore_step") or 0.0))
        value = _add(value, reasons, amount, "%d explore steps before a write" % extra)
    elif extra and state.get("wrote"):
        # Exploration before the first write still counts after the write lands.
        amount = min(_CAPS["explore_step"], extra * float(weights.get("explore_step") or 0.0))
        value = _add(value, reasons, amount, "%d explore steps before a write" % extra)

    if state.get("wrote"):
        value = _add(value, reasons, float(weights.get("first_write") or 0.0), "the turn changed a file")

    rewrites = int(state.get("rewrites") or 0)
    if rewrites:
        amount = min(_CAPS["rewrite"], rewrites * float(weights.get("rewrite") or 0.0))
        path = ""
        writes = state.get("writes") or {}
        if writes:
            path = sorted(writes, key=lambda name: (-int(writes[name]), name))[0]
        if path:
            phrase = "%d rewrites of %s" % (rewrites, path)
        else:
            phrase = "%d rewrites" % rewrites
        value = _add(value, reasons, amount, phrase)

    failed = int(state.get("failed_runs") or 0)
    if failed:
        amount = min(_CAPS["failed_run"], failed * float(weights.get("failed_run") or 0.0))
        value = _add(value, reasons, amount, "%d failed runs after a write" % failed)

    notices = list(state.get("clock_notices") or [])
    if notices:
        amount = len(notices) * float(weights.get("clock_notice") or 0.0)
        value = _add(value, reasons, amount, "%d clock notices" % len(notices))

    close = state.get("close") or {}
    if close and state.get("wrote"):
        if not close.get("ran_after_last_write"):
            value = _add(
                value,
                reasons,
                float(weights.get("close_unchecked") or 0.0),
                "no command ran after the last write",
            )
        elif close.get("last_run_ok") is False:
            value = _add(
                value,
                reasons,
                float(weights.get("close_failing") or 0.0),
                "the last command after the last write failed",
            )
        if close.get("ran_after_last_write") and not close.get("existing_test_ran_clean"):
            value = _add(
                value,
                reasons,
                float(weights.get("close_self_checked") or 0.0),
                "no existing test ran clean after the last write",
            )
        if int(close.get("files_changed") or 0) > 1:
            value = _add(
                value,
                reasons,
                float(weights.get("close_multi_file") or 0.0),
                "more than one file changed",
            )
        if close.get("existing_test_ran_clean"):
            value = _add(
                value,
                reasons,
                float(weights.get("close_existing_test_clean") or 0.0),
                "an existing test ran clean after the last write",
            )

    if value < 0.0:
        value = 0.0
    if value > 1.0:
        value = 1.0
    state["reasons"] = list(reasons)
    return value, reasons
