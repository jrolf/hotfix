"""Pure helpers for the per-turn ``hotfix_time_ledger`` telemetry event (HFX-V7D Part C)."""

import time


LEDGER_FIELD_NAMES = (
    "execution_route",
    "wall_s",
    "strategist_llm_s",
    "specialist_llm_s",
    "tool_s_by_tool",
    "tier1_gate_s",
    "specialist_seconds_sum",
    "overlapped_specialist_seconds",
    "max_concurrent_specialists",
    "delegations_by_role",
    "dispatch_batches",
    "wave_count",
    "recon_splits",
    "parallel_builder_batches",
    "fallback_used",
)


def _run_interval(run):
    """Return (start, end) monotonic bounds for one specialist run record, or None when missing."""
    start = run.get("start_monotonic")
    end = run.get("end_monotonic")
    if start is not None and end is not None:
        return float(start), float(end)
    duration = run.get("duration_s")
    if duration is not None and start is not None:
        return float(start), float(start) + float(duration)
    return None


def _overlap_metrics(runs):
    """Sweep specialist run intervals and return overlapped seconds and peak concurrency."""
    events = []
    for run in runs or []:
        interval = _run_interval(run)
        if interval is None:
            continue
        start, end = interval
        if end <= start:
            continue
        events.append((start, 1))
        events.append((end, -1))
    if not events:
        return 0.0, 0

    events.sort(key=lambda pair: (pair[0], pair[1]))
    active = 0
    max_active = 0
    overlapped = 0.0
    prev_t = None
    for t, delta in events:
        if prev_t is not None and active >= 2:
            overlapped += max(0.0, t - prev_t)
        active += delta
        if active > max_active:
            max_active = active
        prev_t = t
    return round(overlapped, 4), int(max_active)


def _merge_tool_seconds(runs, extra_tool_s_by_tool=None):
    """Merge per-run ``tool_seconds`` dicts into one tool-name to seconds map."""
    merged = {}
    for run in runs or []:
        tool_map = run.get("tool_seconds")
        if not isinstance(tool_map, dict):
            continue
        for name, seconds in tool_map.items():
            key = str(name or "")
            if not key:
                continue
            merged[key] = round(float(merged.get(key) or 0) + float(seconds or 0), 4)
    if isinstance(extra_tool_s_by_tool, dict):
        for name, seconds in extra_tool_s_by_tool.items():
            key = str(name or "")
            if not key:
                continue
            merged[key] = round(float(merged.get(key) or 0) + float(seconds or 0), 4)
    return merged


def _sum_specialist_llm_s(runs):
    """Sum ``llm_wall_s`` from run stats when present, else ``duration_s`` as a coarse fallback."""
    total = 0.0
    for run in runs or []:
        stats = run.get("stats") or {}
        if stats.get("llm_wall_s") is not None:
            total += float(stats.get("llm_wall_s") or 0)
            continue
        if run.get("llm_wall_s") is not None:
            total += float(run.get("llm_wall_s") or 0)
            continue
    return round(total, 4)


def _sum_duration_s(runs):
    """Sum ``duration_s`` on runs that recorded wall time for the specialist body."""
    total = 0.0
    for run in runs or []:
        if run.get("duration_s") is not None:
            total += float(run.get("duration_s") or 0)
        else:
            interval = _run_interval(run)
            if interval is not None:
                total += max(0.0, interval[1] - interval[0])
    return round(total, 4)


def _delegations_by_role(runs):
    """Count specialist runs in this turn grouped by role name."""
    counts = {}
    for run in runs or []:
        role = str(run.get("role") or "unknown")
        counts[role] = int(counts.get(role) or 0) + 1
    return counts


def build_time_ledger(
    runs,
    execution_route,
    wall_s,
    strategist_llm_s,
    tier1_gate_s,
    dispatch_batches,
    wave_count,
    recon_splits,
    parallel_builder_batches,
    fallback_used,
    extra_tool_s_by_tool=None,
):
    """Build one plain dict payload for ``hotfix_time_ledger`` from pre-gathered turn data.

    ``runs`` is the list of specialist run records for this turn only. Overlap metrics consider
    only runs that carry ``start_monotonic`` and ``end_monotonic`` (or ``duration_s``).
    """
    run_list = list(runs or [])
    overlapped, max_conc = _overlap_metrics(run_list)
    return {
        "type": "hotfix_time_ledger",
        "execution_route": str(execution_route or ""),
        "wall_s": round(float(wall_s or 0), 4),
        "strategist_llm_s": round(float(strategist_llm_s or 0), 4),
        "specialist_llm_s": _sum_specialist_llm_s(run_list),
        "tool_s_by_tool": _merge_tool_seconds(run_list, extra_tool_s_by_tool=extra_tool_s_by_tool),
        "tier1_gate_s": round(float(tier1_gate_s or 0), 4),
        "specialist_seconds_sum": _sum_duration_s(run_list),
        "overlapped_specialist_seconds": overlapped,
        "max_concurrent_specialists": max_conc,
        "delegations_by_role": _delegations_by_role(run_list),
        "dispatch_batches": int(dispatch_batches or 0),
        "wave_count": int(wave_count or 0),
        "recon_splits": int(recon_splits or 0),
        "parallel_builder_batches": int(parallel_builder_batches or 0),
        "fallback_used": bool(fallback_used),
    }


def wall_seconds_since(turn_start_monotonic):
    """Return elapsed wall seconds since a monotonic turn start, or zero when unset."""
    if turn_start_monotonic is None:
        return 0.0
    return round(max(0.0, time.monotonic() - float(turn_start_monotonic)), 4)