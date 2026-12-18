"""Stage Clock: one cooperative turn budget split into per-stage deadlines (V4a Slice A).

V3c gave every specialist the same trial-wide deadline. A builder could therefore spend
the whole trial and leave the verifier, warm repair, and debugger nothing, so the
clean-room verifier almost never ran. V4a plans the turn budget once, up front, and
hands each stage its own deadline.

The contract is deliberately small and plain-data:

  - ``plan_stages`` turns ``(budget_s, stages)`` into a plan dict. Stages that declare a
    ``share`` reserve ``share * budget_s`` seconds. Stages without a share split whatever
    is left equally. The plan records its absolute ``start`` and ``end`` on the monotonic
    clock.
  - ``stage_deadline`` answers "if stage X starts now, when must it stop?". The answer is
    ``now + stage seconds``, but never later than the plan end minus the reservations of
    every later stage. That makes a reservation a FLOOR, not a cap: when an earlier stage
    finishes early, the unused time rolls forward to whatever runs afterwards.

Example (the V4a fast path at the HARNESS 600s wall, cooperative budget 570s)::

    >>> plan = plan_stages(570, [
    ...     {"name": "build", "role": "builder"},
    ...     {"name": "verify", "role": "verifier", "share": 0.20},
    ... ], start_monotonic=0.0)
    >>> [s["seconds"] for s in plan["stages"]]
    [456.0, 114.0]
    >>> stage_deadline(plan, "build", now=5.0)      # routing used 5s; build still ends at 456
    456.0
    >>> stage_deadline(plan, "verify", now=200.0)   # builder finished early; verify keeps 114s
    314.0
    >>> remaining_after(plan, now=314.0)            # repair inherits everything that is left
    256.0

A plan built without a budget (interactive CLI sessions) has ``end=None`` and every
deadline helper returns ``None``, so callers fall back to V3c behavior unchanged.
"""

import time


def plan_stages(budget_s, stages, start_monotonic=None):
    """Split a cooperative wall budget into ordered stages with reserved and flexible shares.

    Parameters:
      - ``budget_s``: total cooperative seconds for the turn (for example the HARNESS
        ``trial_wall_budget_seconds`` of 570 at a 600s wall). ``None`` or ``<= 0`` builds an
        unbounded plan whose deadlines are all ``None``.
      - ``stages``: ordered list of plain dicts. Each needs ``name``; ``role`` is optional
        and informational; ``share`` (0 < share < 1) reserves that fraction of the budget.
      - ``start_monotonic``: absolute ``time.monotonic()`` anchor for the plan. Defaults to
        now. The strategist passes its turn start so time spent routing counts against the
        first stage, not against later reservations.

    Returns a plain dict::

        {
            "start": 1000.0, "end": 1570.0, "budget_s": 570.0,
            "stages": [
                {"name": "build", "role": "builder", "share": None, "seconds": 456.0},
                {"name": "verify", "role": "verifier", "share": 0.2, "seconds": 114.0},
            ],
        }

    Reserved shares are clamped so they can never sum past the whole budget; flexible
    stages then split the remainder (possibly zero) equally.
    """
    start = float(start_monotonic) if start_monotonic is not None else time.monotonic()
    bounded = budget_s is not None and float(budget_s) > 0.0
    budget = float(budget_s) if bounded else None

    planned = []
    reserved_total = 0.0
    flexible_count = 0
    for raw in stages or []:
        share = raw.get("share")
        share = float(share) if share is not None else None
        if share is not None and not (0.0 < share < 1.0):
            share = None
        if share is None:
            flexible_count += 1
        planned.append({
            "name": str(raw.get("name") or raw.get("role") or "stage"),
            "role": raw.get("role"),
            "share": share,
            "seconds": None,
        })

    if budget is None:
        return {"start": start, "end": None, "budget_s": None, "stages": planned}

    # Reserved stages come off the top, in declaration order, until the budget is spent.
    for stage in planned:
        if stage["share"] is None:
            continue
        wanted = stage["share"] * budget
        granted = min(wanted, max(0.0, budget - reserved_total))
        stage["seconds"] = round(granted, 3)
        reserved_total += granted

    # Flexible stages split whatever the reservations left behind.
    leftover = max(0.0, budget - reserved_total)
    flexible_each = (leftover / flexible_count) if flexible_count else 0.0
    for stage in planned:
        if stage["share"] is None:
            stage["seconds"] = round(flexible_each, 3)

    return {"start": start, "end": start + budget, "budget_s": budget, "stages": planned}


def _find_stage(plan, name):
    """Return ``(index, stage_dict)`` for ``name`` in ``plan``, or ``(None, None)``."""
    for idx, stage in enumerate((plan or {}).get("stages") or []):
        if stage["name"] == name:
            return idx, stage
    return None, None


def stage_deadline(plan, name, now=None):
    """Return the absolute monotonic deadline for stage ``name`` if it starts at ``now``.

    The deadline is ``now + stage seconds``, clipped so every LATER stage still keeps its
    full planned seconds before the plan end. Earlier stages that finished early therefore
    donate their unused time to whatever comes after (floor semantics for reservations).

    Returns ``None`` for unbounded plans or unknown stage names, which callers read as
    "no stage deadline; use the trial deadline only".
    """
    if not plan or plan.get("end") is None:
        return None
    idx, stage = _find_stage(plan, name)
    if stage is None:
        return None
    now_s = float(now) if now is not None else time.monotonic()
    later_seconds = 0.0
    for later in plan["stages"][idx + 1:]:
        later_seconds += float(later["seconds"] or 0.0)
    latest_allowed = float(plan["end"]) - later_seconds
    return min(now_s + float(stage["seconds"] or 0.0), latest_allowed)


def remaining_after(plan, now=None):
    """Return seconds left before ``plan["end"]`` (never negative), or ``None`` when unbounded."""
    if not plan or plan.get("end") is None:
        return None
    now_s = float(now) if now is not None else time.monotonic()
    return max(0.0, float(plan["end"]) - now_s)


def stage_seconds(plan, name):
    """Return the planned seconds for stage ``name`` (``None`` when unbounded or unknown)."""
    _idx, stage = _find_stage(plan, name)
    if stage is None:
        return None
    return stage.get("seconds")
