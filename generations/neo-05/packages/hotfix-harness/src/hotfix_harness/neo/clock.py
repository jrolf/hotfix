"""NEO-03A convergence clock: the harness decides when a turn has stopped paying.

Turns that run to the token ceiling take most of the money and almost never
pass, and the model has no sense of how much budget is gone. The clock watches
one number, the share of the wall or token budget already used, and enforces
three lines on the owner:

- **Write deadline.** No file changed by 35 percent: one notice, six more steps, then stop.
- **Idle.** No file changed for 10 percent of the budget: one notice. At 15 percent: stop.
- **Cap.** At 50 percent of the budget: one notice. At 60 percent: stop.

The first values come from replaying recorded trials. Passing trials made their
last shipped edit at a median of 3 percent of the budget and a 90th percentile
of 34 percent.

The clock acts only on what the harness can prove. In a contained workspace the
agent may edit inside the container, which the host cannot see, so only the cap
applies there. An edit made by a shell command does not register as a tool
change, so ``git status`` is consulted before any deadline or idle action. With
no budget set (interactive sessions) the used share is zero and nothing fires.
"""

import os
import subprocess

WRITE_DEADLINE = 0.35
WRITE_GRACE_STEPS = 6
IDLE_NOTICE = 0.10
IDLE_STOP = 0.15
CAP_NOTICE = 0.50
CAP_STOP = 0.60
STOP_REASONS = ("clock_no_write", "clock_idle", "clock_cap")


def clock_lines(rt):
    """Return the six clock values in force for this turn.

    Each value comes from the resolved policy when present, else from the
    module default that ``neo-04b`` used.
    """
    policy = (rt or {}).get("policy") or {}
    return {
        "clock_write_deadline": policy.get("clock_write_deadline", WRITE_DEADLINE),
        "clock_write_grace_steps": policy.get("clock_write_grace_steps", WRITE_GRACE_STEPS),
        "clock_idle_notice": policy.get("clock_idle_notice", IDLE_NOTICE),
        "clock_idle_stop": policy.get("clock_idle_stop", IDLE_STOP),
        "clock_cap_notice": policy.get("clock_cap_notice", CAP_NOTICE),
        "clock_cap_stop": policy.get("clock_cap_stop", CAP_STOP),
    }


def new_clock_state(policy, contained=False):
    """Return the per-turn clock state. ``contained`` limits the clock to its cap."""
    return {
        "enabled": bool((policy or {}).get("convergence_clock")),
        "contained": bool(contained),
        "tool_signature": (),
        "tree_signature": (),
        "first_change": None,
        "last_change": None,
        "deadline_step": None,
        "idle_notified": False,
        "write_deadline_hit": False,
        "idle_notice_sent": False,
        "cap_notice_sent": False,
    }


def _file_marks(cwd, labels):
    """Return a sorted tuple of ``(label, size, mtime_ns)``; a missing file is marked with zeros."""
    marks = []
    for label in sorted(labels):
        try:
            info = os.stat(os.path.join(cwd, label))
            marks.append((label, info.st_size, info.st_mtime_ns))
        except OSError:
            marks.append((label, 0, 0))
    return tuple(marks)


def _tree_marks(rt):
    """Return marks for every path ``git status`` reports beyond the turn's baseline."""
    cwd = rt["tool_ctx"]["cwd"]
    try:
        proc = subprocess.run(["git", "status", "--porcelain"], cwd=cwd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ()
    if proc.returncode != 0:
        return ()
    baseline = set(str(rt.get("git_baseline") or "").splitlines())
    labels = []
    for line in proc.stdout.splitlines():
        if line not in baseline:
            labels.append(line[3:].split(" -> ")[-1].strip('"'))
    return _file_marks(cwd, labels)


def _record_change(state, rt, fraction):
    """Mark ``fraction`` as the time of the latest file change and reopen the idle window."""
    if state["first_change"] is None:
        state["first_change"] = fraction
    state["last_change"] = fraction
    state["idle_notified"] = False
    state["tree_signature"] = _tree_marks(rt)


def _changed_by_shell(state, rt, fraction):
    """Return True, and record it, when the tree changed since the last recorded change."""
    marks = _tree_marks(rt)
    if marks and marks != state["tree_signature"]:
        _record_change(state, rt, fraction)
        return True
    return False


def clock_note_step(agent, rt, fraction):
    """After the owner's tool calls, record a change made by ``edit`` or ``write`` (clones included)."""
    state = rt.get("clock")
    if not state or not state["enabled"] or agent["depth"] > 0:
        return
    marks = _file_marks(rt["tool_ctx"]["cwd"], rt["tool_ctx"]["changed"])
    if marks and marks != state["tool_signature"]:
        state["tool_signature"] = marks
        _record_change(state, rt, fraction)


def clock_check(agent, rt, fraction, step):
    """Before an owner step, return a stop reason or ``""``; notices go to the owner's inbox.

    ``fraction`` is the larger of the wall share and the token share already used.
    """
    state = rt.get("clock")
    if not state or not state["enabled"] or agent["depth"] > 0:
        return ""
    lines = clock_lines(rt)
    if fraction >= lines["clock_cap_stop"]:
        return "clock_cap"
    if not state["contained"]:
        if state["last_change"] is None:
            reason = _check_deadline(agent, rt, state, fraction, step)
        else:
            reason = _check_idle(agent, rt, state, fraction)
        if reason:
            return reason
    if fraction >= lines["clock_cap_notice"] and not state["cap_notice_sent"]:
        state["cap_notice_sent"] = True
        agent["inbox"].append(
            "%d%% of the budget is used. Finish the edit in hand, run one check, and reply. This turn ends at %d%%."
            % (int(fraction * 100), int(lines["clock_cap_stop"] * 100))
        )
    return ""


def _check_deadline(agent, rt, state, fraction, step):
    """Handle a turn that has not changed any file yet."""
    lines = clock_lines(rt)
    deadline = lines["clock_write_deadline"]
    # A single-file task may use its own write line when the profile turns that on.
    if (rt.get("policy") or {}).get("single_file_write_deadline") and rt.get("single_file"):
        deadline = lines["clock_write_deadline"]
    if fraction < deadline or _changed_by_shell(state, rt, fraction):
        return ""
    if state["deadline_step"] is None:
        state["deadline_step"] = step
        state["write_deadline_hit"] = True
        agent["inbox"].append(
            "Write deadline: %d%% of the budget is used and no file has changed. You have %d steps to make your best "
            "change to the most likely file. After that this turn ends." % (int(fraction * 100), lines["clock_write_grace_steps"])
        )
        return ""
    if step - state["deadline_step"] >= lines["clock_write_grace_steps"]:
        return "clock_no_write"
    return ""


def _check_idle(agent, rt, state, fraction):
    """Handle a turn whose latest file change is getting old."""
    lines = clock_lines(rt)
    idle = fraction - state["last_change"]
    if idle < lines["clock_idle_notice"] or (state["idle_notified"] and idle < lines["clock_idle_stop"]):
        return ""
    if _changed_by_shell(state, rt, fraction):
        return ""
    # One large step can cross both lines. The owner still gets the notice before the stop.
    if idle >= lines["clock_idle_stop"] and state["idle_notified"]:
        return "clock_idle"
    state["idle_notified"] = True
    state["idle_notice_sent"] = True
    agent["inbox"].append(
        "No file has changed for %d%% of the budget. If the work is done, reply with your summary now. "
        "Otherwise make the next change." % int(idle * 100)
    )
    return ""


def clock_summary(rt, stop_reason, fraction):
    """Return the turn's clock record, or ``None`` when the switch is off."""
    state = rt.get("clock")
    if not state or not state["enabled"]:
        return None

    def _rounded(value):
        return None if value is None else round(value, 4)

    return {
        "first_change_fraction": _rounded(state["first_change"]),
        "last_change_fraction": _rounded(state["last_change"]),
        "final_fraction": _rounded(fraction),
        "write_deadline_hit": state["write_deadline_hit"],
        "idle_notice_sent": state["idle_notice_sent"],
        "cap_notice_sent": state["cap_notice_sent"],
        "stop": stop_reason if stop_reason in STOP_REASONS else "",
        "profile": ((rt or {}).get("policy") or {}).get("profile") or "neo-05",
        "clock_write_deadline": clock_lines(rt)["clock_write_deadline"],
        "clock_write_grace_steps": clock_lines(rt)["clock_write_grace_steps"],
        "clock_idle_notice": clock_lines(rt)["clock_idle_notice"],
        "clock_idle_stop": clock_lines(rt)["clock_idle_stop"],
        "clock_cap_notice": clock_lines(rt)["clock_cap_notice"],
        "clock_cap_stop": clock_lines(rt)["clock_cap_stop"],
    }
