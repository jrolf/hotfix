"""Dual-Axis Stage Clock: cooperative wall-clock and token stage reservations (Hotfix V5).

V3c gave every specialist the same trial-wide deadline. V4a added wall-time stage floors,
but left ``trial_token_budget`` unsplit, causing 59.9% of V4c repair stages to abort in
0.0s once the builder consumed the entire trial token budget.

Hotfix V5 plans BOTH wall seconds and trial tokens up front with identical floor semantics:

  - ``plan_stages`` turns ``(budget_s, stages, ..., token_budget=..., token_finish_ratio=0.96)``
    into a plain plan dict containing per-stage ``seconds`` and ``tokens`` allocations plus
    ``end`` (monotonic wall deadline) and ``token_end`` (effective trial token ceiling).
  - ``stage_deadline`` returns the monotonic wall deadline for stage ``name`` starting at
    ``now``, clipped so every later stage keeps its reserved seconds.
  - ``stage_token_cap`` returns the cumulative trial token ceiling for stage ``name``, clipped
    so every later stage keeps its reserved token floor. Earlier stages that finish early
    automatically donate unused seconds and tokens to verification and warm repair.

Example (V5 12% dual-axis reservation at a 570s wall and 1,000,000 token ceiling)::

    >>> plan = plan_stages(
    ...     570,
    ...     [{"name": "build", "role": "builder"}, {"name": "verify", "role": "verifier", "share": 0.12}],
    ...     start_monotonic=0.0,
    ...     token_budget=1000000,
    ...     token_finish_ratio=0.96,
    ... )
    >>> [s["seconds"] for s in plan["stages"]]
    [501.6, 68.4]
    >>> [s["tokens"] for s in plan["stages"]]
    [844800, 115200]
    >>> stage_token_cap(plan, "build")
    844800
    >>> stage_token_cap(plan, "verify")
    960000

A plan built without budgets (interactive CLI sessions) has ``end=None`` and ``token_end=None``,
so every deadline and token helper returns ``None``.
"""

import time


def plan_stages(budget_s, stages, start_monotonic=None, token_budget=None, token_finish_ratio=0.96):
    """Split cooperative wall and token budgets into ordered stages with reserved and flexible shares.

    Parameters:
      - ``budget_s``: total cooperative wall seconds for the turn, or ``None`` when unbounded.
      - ``stages``: ordered list of plain dicts with ``name``, optional ``role``, and optional
        ``share`` in ``(0, 1)`` reserving that fraction of both wall seconds and effective tokens.
      - ``start_monotonic``: monotonic start anchor (defaults to ``time.monotonic()``).
      - ``token_budget``: raw trial token ceiling (e.g. ``1000000``), or ``None`` when unbounded.
      - ``token_finish_ratio``: single finish ceiling multiplier applied once to ``token_budget``
        (default ``0.96`` -> ``960000`` of ``1000000``).
    """
    start = float(start_monotonic) if start_monotonic is not None else time.monotonic()
    bounded_wall = budget_s is not None and float(budget_s) > 0.0
    wall_total = float(budget_s) if bounded_wall else None

    bounded_tok = token_budget is not None and float(token_budget) > 0.0
    ratio = float(token_finish_ratio) if (token_finish_ratio is not None and float(token_finish_ratio) > 0.0) else 0.96
    tok_total = int(round(float(token_budget) * ratio)) if bounded_tok else None

    planned = []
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
            "tokens": None,
        })

    if wall_total is not None:
        reserved_wall = 0.0
        for stage in planned:
            if stage["share"] is None:
                continue
            wanted = stage["share"] * wall_total
            granted = min(wanted, max(0.0, wall_total - reserved_wall))
            stage["seconds"] = round(granted, 3)
            reserved_wall += granted
        leftover_wall = max(0.0, wall_total - reserved_wall)
        flex_wall = (leftover_wall / flexible_count) if flexible_count else 0.0
        for stage in planned:
            if stage["share"] is None:
                stage["seconds"] = round(flex_wall, 3)

    if tok_total is not None:
        reserved_tok = 0
        for stage in planned:
            if stage["share"] is None:
                continue
            wanted_tok = int(round(stage["share"] * tok_total))
            granted_tok = min(wanted_tok, max(0, tok_total - reserved_tok))
            stage["tokens"] = granted_tok
            reserved_tok += granted_tok
        leftover_tok = max(0, tok_total - reserved_tok)
        flex_tok = (leftover_tok // flexible_count) if flexible_count else 0
        remainder = (leftover_tok - flex_tok * flexible_count) if flexible_count else 0
        seen_flex = 0
        for stage in planned:
            if stage["share"] is None:
                seen_flex += 1
                extra = remainder if seen_flex == flexible_count else 0
                stage["tokens"] = flex_tok + extra

    return {
        "start": start,
        "end": (start + wall_total) if wall_total is not None else None,
        "budget_s": wall_total,
        "token_end": tok_total,
        "token_budget": int(token_budget) if bounded_tok else None,
        "token_finish_ratio": ratio if bounded_tok else None,
        "stages": planned,
    }


def _find_stage(plan, name):
    """Return ``(index, stage_dict)`` for ``name`` in ``plan``, or ``(None, None)``."""
    for idx, stage in enumerate((plan or {}).get("stages") or []):
        if stage["name"] == name:
            return idx, stage
    return None, None


def stage_deadline(plan, name, now=None):
    """Return the absolute monotonic deadline for stage ``name`` if it starts at ``now``.

    The deadline is ``now + stage seconds``, clipped so every LATER stage still keeps its
    full planned seconds before ``plan["end"]``. Earlier stages that finished early donate
    their unused time to whatever comes after.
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


def stage_token_cap(plan, name):
    """Return the cumulative trial token ceiling permitted for stage ``name`` (or ``None``).

    Every stage after ``name`` keeps its full planned token floor below ``plan["token_end"]``.
    Thus ``stage_token_cap(plan, "build")`` stops ``build`` at ``token_end - verify_tokens``,
    guaranteeing that pre-stop verification and warm repair always have reserved tokens.
    """
    if not plan or plan.get("token_end") is None:
        return None
    idx, stage = _find_stage(plan, name)
    if stage is None:
        return None
    later_tokens = 0
    for later in plan["stages"][idx + 1:]:
        later_tokens += int(later.get("tokens") or 0)
    return max(0, int(plan["token_end"]) - later_tokens)


def remaining_after(plan, now=None):
    """Return seconds left before ``plan["end"]`` (never negative), or ``None`` when unbounded."""
    if not plan or plan.get("end") is None:
        return None
    now_s = float(now) if now is not None else time.monotonic()
    return max(0.0, float(plan["end"]) - now_s)


def remaining_tokens_after(plan, tokens_used=0):
    """Return tokens left before ``plan["token_end"]`` (never negative), or ``None`` when unbounded."""
    if not plan or plan.get("token_end") is None:
        return None
    return max(0, int(plan["token_end"]) - max(0, int(tokens_used or 0)))


def stage_seconds(plan, name):
    """Return the planned seconds for stage ``name`` (``None`` when unbounded or unknown)."""
    _idx, stage = _find_stage(plan, name)
    if stage is None:
        return None
    return stage.get("seconds")


def stage_tokens(plan, name):
    """Return the planned tokens for stage ``name`` (``None`` when unbounded or unknown)."""
    _idx, stage = _find_stage(plan, name)
    if stage is None:
        return None
    return stage.get("tokens")
