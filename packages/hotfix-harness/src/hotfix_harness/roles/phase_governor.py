"""Deterministic Phase-Budget Governor for ThoughtFlow Coder V3a.

Monitors elapsed wall-clock seconds, cumulative trial tokens, turn count, and mutated
workspace files to emit at most three one-shot steering cues:

  1. ``COMMIT_DRAFT``: Fires if zero workspace files have been mutated once ``turn >= 6``
     or ``elapsed_s >= 35%`` of the wall budget. Breaks endless exploration loops by
     directing the agent to write its best concrete draft to disk and iterate from tests.
  2. ``STABILIZE_VERIFY``: Fires when ``>= 75%`` of wall or token budget has been spent.
  3. ``HARD_WRAP_UP``: Fires when ``>= 90%`` of wall or token budget has been spent so
     the agent exits cleanly with a verified diff before any external hard kill.

All cues fire at most once per run so Zone 4 remains silent on normal turns and prompt
KV-cache prefixes stay byte-immutable.

V4a: ``STABILIZE_VERIFY`` and ``HARD_WRAP_UP`` are disabled by default (config flags
``enable_stabilize_verify`` and ``enable_hard_wrap_up``); per-stage deadlines now own pacing.

V4c: under ``eval_enforcement`` the two ``COMMIT_DRAFT`` cues also watch token pressure, and
``tfc/roles/draft_gate.py`` enforces what the cues only advise.
"""

from hotfix_harness.config import eval_enforced

COMMIT_DRAFT_DIRECTIVE = (
    "Phase Checkpoint (COMMIT_DRAFT): You have completed initial exploration without "
    "modifying any workspace file. On this turn, write your best concrete candidate "
    "implementation to disk using edit or write, then run the relevant local check or "
    "test command to iterate from real execution feedback."
)

COMMIT_DRAFT_HARD_DIRECTIVE = (
    "Phase Checkpoint (COMMIT_DRAFT_HARD): Zero workspace edits have been written after "
    "extended exploration. Stop all read-only inspection immediately and write your minimal "
    "candidate fix to disk on this very turn, then verify it with a concrete test command."
)

STABILIZE_VERIFY_DIRECTIVE_TEMPLATE = (
    "Phase Checkpoint (STABILIZE): >=%d%% of the trial budget has been consumed. Stop "
    "broad exploration. If no file has been edited yet, write your best working solution "
    "immediately; otherwise fix the top failing check, verify cleanly, and prepare a "
    "concise final summary."
)

HARD_WRAP_UP_DIRECTIVE_TEMPLATE = (
    "Phase Checkpoint (HARD_WRAP_UP): >=%d%% of the trial budget has been consumed. "
    "Do not start new exploration. Ensure your best working changes are saved cleanly "
    "on disk, run one fast sanity check if time permits, and return your final summary now."
)

STABILIZE_VERIFY_DIRECTIVE = STABILIZE_VERIFY_DIRECTIVE_TEMPLATE % 75
HARD_WRAP_UP_DIRECTIVE = HARD_WRAP_UP_DIRECTIVE_TEMPLATE % 90


def evaluate_phase_governor(state, config):
    """Evaluate current trial pacing and return a one-shot ``{cue, notice}`` dict.

    Parameters:
      - ``state``: plain dict with ``turn`` (int), ``elapsed_s`` (float),
        ``total_tokens`` (int), ``mutated_files`` (int), and ``emitted_cues`` (set/list).
      - ``config``: plain dict holding budget ceilings and ratio thresholds.
    """
    st = dict(state or {})
    cfg = dict(config or {})

    turn = int(st.get("turn") or 1)
    elapsed_s = max(0.0, float(st.get("elapsed_s") or 0.0))
    total_tokens = max(0, int(st.get("total_tokens") or 0))
    mutated_files = max(0, int(st.get("mutated_files") or 0))
    emitted = set(st.get("emitted_cues") or ())

    wall_budget = cfg.get("trial_wall_budget_seconds")
    token_budget = cfg.get("trial_token_budget")

    wall_ratio = 0.0
    if wall_budget is not None and float(wall_budget) > 0.0:
        wall_ratio = elapsed_s / float(wall_budget)

    token_ratio = 0.0
    if token_budget is not None and float(token_budget) > 0.0:
        token_ratio = float(total_tokens) / float(token_budget)

    pressure = max(wall_ratio, token_ratio)

    # V4c Slice A: under eval enforcement the draft cues watch the larger of wall and token
    # pressure, so a trial that burns tokens without editing is caught before the proxy's
    # token ceiling (HTTP 429) ends it. Without enforcement the V4b wall-only clock is kept.
    draft_clock = pressure if eval_enforced(cfg) else wall_ratio
    draft_clock_known = bool(wall_budget) or (eval_enforced(cfg) and bool(token_budget))

    hard_wrap_ratio = float(cfg.get("hard_wrap_budget_ratio", 0.88))
    stabilize_ratio = float(cfg.get("stabilize_budget_ratio", 0.75))
    first_draft_turns = int(cfg.get("first_draft_max_turns", 6))
    first_draft_wall = float(cfg.get("first_draft_wall_ratio", 0.35))
    hard_draft_turns = int(cfg.get("hard_draft_max_turns", 10))
    hard_draft_wall = float(cfg.get("hard_draft_wall_ratio", 0.55))

    # V4a Slice E: the budget-pressure cues are superseded by Stage Clock deadlines and the
    # per-call ceiling, so they are off unless ``enable_hard_wrap_up`` / ``enable_stabilize_verify``
    # restore them (ablations). The COMMIT_DRAFT cues below stay on: they target the
    # no-artifact failure mode, which the Stage Clock does not address on its own.
    hard_wrap_on = bool(cfg.get("enable_hard_wrap_up", False))
    stabilize_on = bool(cfg.get("enable_stabilize_verify", False))

    if hard_wrap_on and pressure >= hard_wrap_ratio and "HARD_WRAP_UP" not in emitted:
        pct = int(round(hard_wrap_ratio * 100))
        return {"cue": "HARD_WRAP_UP", "notice": HARD_WRAP_UP_DIRECTIVE_TEMPLATE % pct}

    if stabilize_on and pressure >= stabilize_ratio and "STABILIZE_VERIFY" not in emitted:
        pct = int(round(stabilize_ratio * 100))
        return {"cue": "STABILIZE_VERIFY", "notice": STABILIZE_VERIFY_DIRECTIVE_TEMPLATE % pct}

    if mutated_files == 0 and (turn >= hard_draft_turns or (draft_clock >= hard_draft_wall and draft_clock_known)):
        if "COMMIT_DRAFT_HARD" not in emitted:
            return {"cue": "COMMIT_DRAFT_HARD", "notice": COMMIT_DRAFT_HARD_DIRECTIVE}

    if mutated_files == 0 and (turn >= first_draft_turns or (draft_clock >= first_draft_wall and draft_clock_known)):
        if "COMMIT_DRAFT" not in emitted:
            return {"cue": "COMMIT_DRAFT", "notice": COMMIT_DRAFT_DIRECTIVE}

    return {"cue": None, "notice": ""}
