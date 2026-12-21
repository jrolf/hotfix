"""Per-model V7c adoption metrics, aggregated from ``hotfix_adoption_metrics`` events.

Every finished specialist emits one ``hotfix_adoption_metrics`` event (``roles/gateway.py``
``_emit_adoption_metrics``, counters from ``MMUAgent.adoption_metrics``). This module folds
any list of those events, from one playtest or from a whole certification run, into one
row per model with the six rates the V7c master plan compares:

    parallelism ratio       = multi-call turns / tool turns
    duplicate-search rate   = search-memo hits / memo-eligible lookups (grep, find, ls, read_slice, ...)
    empty-handoff rate      = empty first handoffs / specialist runs
    refusal-retry rate      = repeated refusals / tagged refusals
    broad-search rate       = narrowed (broad or overflow) answers / grep-and-find calls
    calls before first edit = median over runs that edited

The function is pure and takes plain dicts, so sage-bench and the playtest fact sheet can
both call it without importing anything else from the harness.
"""


def _ratio(numerator, denominator):
    """Return ``numerator / denominator`` rounded to 4 places, or ``0.0`` when nothing was counted."""
    if not denominator:
        return 0.0
    return round(float(numerator) / float(denominator), 4)


def _median(values):
    """Return the median of ``values``, or ``None`` for an empty list."""
    ordered = sorted(values)
    if not ordered:
        return None
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def summarize_adoption_metrics(events):
    """Return ``{model: row}`` for every model that appears in ``events``.

    ``events`` is any iterable of event dicts; entries whose ``type`` is not
    ``hotfix_adoption_metrics`` are ignored, so a raw ``events.jsonl`` list can be passed
    as is. Each row holds the raw totals (``runs``, ``tool_turns``, ...) and the six rates.

    >>> rows = summarize_adoption_metrics([
    ...     {"type": "hotfix_adoption_metrics", "model": "m", "tool_turns": 4,
    ...      "multi_call_turns": 2, "lookup_calls": 5, "memo_hits": 1,
    ...      "calls_before_first_edit": 3, "empty_handoff": False},
    ... ])
    >>> rows["m"]["parallelism_ratio"], rows["m"]["duplicate_search_rate"]
    (0.5, 0.2)
    """
    totals = {}
    for event in events or []:
        if not isinstance(event, dict) or event.get("type") != "hotfix_adoption_metrics":
            continue
        model = str(event.get("model") or "unknown")
        row = totals.get(model)
        if row is None:
            row = {
                "runs": 0,
                "tool_turns": 0,
                "multi_call_turns": 0,
                "search_calls": 0,
                "lookup_calls": 0,
                "memo_hits": 0,
                "broad_search_answers": 0,
                "refusals": 0,
                "refusal_retries": 0,
                "empty_handoffs": 0,
                "first_edit_calls": [],
            }
            totals[model] = row
        row["runs"] += 1
        for key in ("tool_turns", "multi_call_turns", "search_calls", "lookup_calls", "memo_hits",
                    "broad_search_answers", "refusals", "refusal_retries"):
            row[key] += int(event.get(key) or 0)
        if event.get("empty_handoff"):
            row["empty_handoffs"] += 1
        if event.get("calls_before_first_edit") is not None:
            row["first_edit_calls"].append(int(event["calls_before_first_edit"]))

    summary = {}
    for model, row in totals.items():
        first_edit = row.pop("first_edit_calls")
        out = dict(row)
        out["parallelism_ratio"] = _ratio(row["multi_call_turns"], row["tool_turns"])
        out["duplicate_search_rate"] = _ratio(row["memo_hits"], row["lookup_calls"] or row["search_calls"])
        out["empty_handoff_rate"] = _ratio(row["empty_handoffs"], row["runs"])
        out["refusal_retry_rate"] = _ratio(row["refusal_retries"], row["refusals"])
        out["broad_search_rate"] = _ratio(row["broad_search_answers"], row["search_calls"])
        out["median_calls_before_first_edit"] = _median(first_edit)
        summary[model] = out
    return summary
