"""Draft-first enforcement for benchmark runs (V4c Slice A).

V4b already nudges a builder that has edited nothing: the phase governor fires
``COMMIT_DRAFT`` (turn 6 or 35% of the budget) and ``COMMIT_DRAFT_HARD`` (turn 10 or 55%).
Those are text notices. In the SAGE-50 5x5 campaign 97 of 250 tfc-v4b trials never edited a
file, 87 of them ran past turn 10, and the median was 23 turns, so the models read the notice
and kept researching. Advice did not work, so V4c enforces.

Two escalating modes, decided by plain functions here and applied by ``MMUAgent``:

  - ``lock``: after ``COMMIT_DRAFT_HARD`` has fired and ``draft_lock_after_turns`` more model
    calls produced no edit, the builder is offered only ``draft_lock_allowed_tools`` (edit,
    write, read_slice, run_checks by default). Shell, grep, find and network tools are gone, and
    a call to one anyway returns an error that says to write now.
  - ``forced``: once the budget pressure (the larger of wall and token fractions) reaches
    ``forced_draft_pressure``, or the lock has held for ``forced_draft_after_lock_turns`` calls,
    the builder is offered only ``forced_draft_tools`` (edit and write). At most
    ``forced_draft_max`` calls are forced; after that the lock still holds.

Everything is a no-op unless ``tfc.config.eval_enforced(config)`` is True, only the ``builder``
role is gated (a debugger or verifier legitimately starts with no edits of its own), and the
gate lifts the moment the builder writes its first file. Interactive sessions never enforce.

State is plain data owned by ``MMUAgent``; nothing here keeps state of its own.
"""

from hotfix_harness.config import eval_enforced

GATED_ROLES = ("builder",)

LOCK_NOTICE = (
    "Draft Lock: you have explored for many turns without writing any file. Research tools "
    "(shell, grep, find, network) are disabled until you write. Use edit or write now to save "
    "your best concrete attempt, then run_checks to see what is wrong with it."
)

FORCED_NOTICE = (
    "Forced Draft: time or budget is running out and nothing is on disk. Only edit and write "
    "are available. Write your best complete attempt to the task file now, even if you are "
    "unsure. A working imperfect draft beats an empty workspace."
)

NO_DRAFT_REENTRY_NOTICE = (
    "Draft Check: you stopped without writing any file. The task is not done until your "
    "solution is on disk. Use edit or write now to save your best attempt."
)


def draft_gate_mode(config, role_name, has_draft, calls_since_hard_cue, pressure, forced_drafts, force_next=False):
    """Return ``""``, ``"lock"`` or ``"forced"`` for the builder's next model call.

    Parameters:
      - ``config``: merged config dict; enforcement needs ``eval_enforced(config)``.
      - ``role_name``: only roles in ``GATED_ROLES`` are ever gated.
      - ``has_draft``: True once the agent wrote a file; this always lifts the gate.
      - ``calls_since_hard_cue``: model calls made since ``COMMIT_DRAFT_HARD`` fired, or
        ``None`` if it has not fired yet.
      - ``pressure``: larger of elapsed-wall and token-budget fractions (0.0 to 1.0+).
      - ``forced_drafts``: how many forced calls were already issued.
      - ``force_next``: True when the agent stopped without a draft and is being re-entered.

    Examples::

        >>> cfg = {"eval_enforcement": True, "profile": "eval"}
        >>> draft_gate_mode(cfg, "builder", False, None, 0.1, 0)
        ''
        >>> draft_gate_mode(cfg, "builder", False, 2, 0.1, 0)
        'lock'
        >>> draft_gate_mode(cfg, "builder", False, 2, 0.7, 0)
        'forced'
        >>> draft_gate_mode(cfg, "builder", True, 5, 0.9, 0)
        ''
        >>> draft_gate_mode({"profile": "eval"}, "builder", False, 5, 0.9, 0)
        ''
    """
    if not eval_enforced(config) or role_name not in GATED_ROLES or has_draft:
        return ""
    cfg = config or {}
    forced_left = int(forced_drafts) < int(cfg.get("forced_draft_max", 2))
    if force_next and forced_left:
        return "forced"
    if calls_since_hard_cue is None:
        return ""
    lock_after = int(cfg.get("draft_lock_after_turns", 2))
    forced_after_lock = int(cfg.get("forced_draft_after_lock_turns", 3))
    forced_pressure = float(cfg.get("forced_draft_pressure", 0.60))
    if forced_left and (float(pressure) >= forced_pressure or int(calls_since_hard_cue) >= lock_after + forced_after_lock):
        return "forced"
    if int(calls_since_hard_cue) >= lock_after:
        return "lock"
    return ""


def allowed_tool_names(config, mode):
    """Return the tool names a builder may use in ``mode`` (``"lock"`` or ``"forced"``)."""
    cfg = config or {}
    if mode == "forced":
        return list(cfg.get("forced_draft_tools", ["edit", "write"]))
    return list(cfg.get("draft_lock_allowed_tools", ["edit", "write", "read_slice", "run_checks"]))


def schema_tool_name(schema):
    """Return the tool name of one OpenAI-style tool schema (nested ``function`` or flat)."""
    if not isinstance(schema, dict):
        return ""
    function = schema.get("function")
    if isinstance(function, dict) and function.get("name"):
        return str(function["name"])
    return str(schema.get("name") or "")


def filter_tool_schemas(schemas, allowed):
    """Return only the schemas whose tool name is in ``allowed`` (``None`` passes through).

    If the filter would leave nothing, the original list is returned unchanged: a model that is
    offered no tools at all would end its run, which is worse than an unrestricted call.
    """
    if not schemas:
        return schemas
    allowed_set = set(allowed or [])
    kept = [s for s in schemas if schema_tool_name(s) in allowed_set]
    return kept if kept else schemas


def denial_message(tool_name, mode):
    """Return the tool error text for a call that the active gate refuses."""
    if mode == "forced":
        return "Error: %r is disabled (Forced Draft). Use edit or write now to save your best attempt." % tool_name
    return "Error: %r is disabled (Draft Lock). Write a file with edit or write first, then run_checks." % tool_name


def gate_notice(mode):
    """Return the Zone 4 notice text for ``mode`` (empty string when no gate is active)."""
    if mode == "forced":
        return FORCED_NOTICE
    if mode == "lock":
        return LOCK_NOTICE
    return ""
