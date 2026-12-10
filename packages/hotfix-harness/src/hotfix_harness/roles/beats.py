"""V6a beat decisions: doctrine, tool-class binding, and the decision log.

A beat names one move class before any tool runs. The first beat is doctrine
and does not call a model. Later beats may call ``DECIDE``. ``allow`` is the
enforcement. Tool schemas stay frozen so Zone 1 does not change between beats.

The decision record is a plain dict. ``append_decision`` stores it on
``decision_log`` and emits ``hotfix_decision``.
"""

from thoughtflow import DECIDE, DM, MEMORY, THOUGHT

from hotfix_harness.sovereignty.redact import redact_object


PHASE_CHOICES = {
    "builder": ["read", "edit", "verify", "delegate", "stop"],
    "debugger": ["read", "edit", "verify", "delegate", "stop"],
    "scout": ["localize", "read", "stop"],
    "researcher": ["localize", "read", "stop"],
    "architect": ["read", "stop"],
    "verifier": ["verify", "stop"],
}

TOOL_CLASSES = {
    "localize": ["grep", "find", "ls", "repo_map", "repo_outline", "ast_search"],
    "read": [
        "grep", "find", "ls", "repo_map", "repo_outline", "ast_search",
        "read_slice", "search_artifact", "inspect_artifact_meta",
    ],
    "edit": ["edit", "write", "read_slice"],
    "verify": ["bash_scoped", "run_checks", "git_diff"],
    "delegate": ["delegate_task"],
    "answer": [],
    "ask": [],
    "stop": [],
}

REPAIR_CHOICES = ["accept", "warm_repair", "blocked"]


def _blank_usage():
    """Return a zero usage dict for a beat that did not call a model."""
    return {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cached_tokens": 0,
    }


def decision_record(name, beat, choice, source, allow, reason, margin=None, confidence=None, usage=None):
    """Build one section-7 decision object.

    ``source`` is ``model``, ``doctrine``, ``default``, ``low_confidence``,
    ``abstain``, ``policy``, or ``error``. ``margin`` and ``confidence`` stay
    null when the client has no distribution.
    """
    used = usage if isinstance(usage, dict) else _blank_usage()
    return {
        "kind": "decide",
        "name": str(name or "phase"),
        "beat": int(beat or 0),
        "choice": choice,
        "source": str(source or "doctrine"),
        "allow": list(allow or []),
        "margin": margin,
        "confidence": confidence,
        "reason": str(reason or "")[:300],
        "usage": {
            "prompt_tokens": int(used.get("prompt_tokens") or used.get("input_tokens") or 0),
            "completion_tokens": int(used.get("completion_tokens") or used.get("output_tokens") or 0),
            "cached_tokens": int(used.get("cached_tokens") or 0),
        },
    }


def decision_line(record):
    """Return the single Zone 4 line for this beat. Older beats are not repeated."""
    rec = record or {}
    tools = ", ".join(rec.get("allow") or []) or "(none)"
    return "Decision beat %s: %s (source=%s, cue=%s). Tools: %s." % (
        rec.get("beat"),
        rec.get("choice"),
        rec.get("source"),
        rec.get("reason") or "",
        tools,
    )


def append_decision(memory, record, emit_event=None):
    """Append ``record`` to ``decision_log`` and emit a scrubbed ``hotfix_decision``."""
    log = list(memory.get_var("decision_log") or []) if memory is not None else []
    log.append(dict(record))
    if memory is not None:
        memory.set_var("decision_log", log, desc="V6a decision log")
    if callable(emit_event):
        payload = redact_object(dict(record))
        payload["type"] = "hotfix_decision"
        emit_event(payload)
    return record


def legal_choices(state):
    """Return the choice list for this role after lease and delegation caps.

    ``delegate`` is removed while the lease covers the named targets and the
    last observation did not name an out-of-lease path. It is also removed at
    2 scout calls or 1 debugger call.
    """
    role = str((state or {}).get("role") or "")
    choices = list(PHASE_CHOICES.get(role) or ["read", "stop"])
    if "delegate" not in choices:
        return choices
    scout_calls = int((state or {}).get("scout_calls") or 0)
    debugger_calls = int((state or {}).get("debugger_calls") or 0)
    lease_valid = bool((state or {}).get("lease_valid", True))
    out_of_lease = bool((state or {}).get("out_of_lease"))
    capped = scout_calls >= 2 or debugger_calls >= 1
    covered = lease_valid and not out_of_lease
    if capped or covered:
        choices = [item for item in choices if item != "delegate"]
    return choices


def tools_for_class(choice, available=None):
    """Return tool names for ``choice`` that exist in ``available``.

    When ``available`` is omitted, the full class list is returned. Draft-gate
    removals are applied by the caller passing the names the gate still allows.
    """
    names = list(TOOL_CLASSES.get(choice) or [])
    if available is None:
        return names
    present = set(available)
    return [name for name in names if name in present]


def doctrine_choice(state):
    """Return ``(choice, reason)`` when Python already knows the move, else None.

    The first beat never calls a model. A draft cue or a draft with no check
    since the last edit is also doctrine.
    """
    st = state or {}
    role = str(st.get("role") or "")
    beat = int(st.get("beat") or 1)
    if role not in ("builder", "debugger"):
        if beat <= 1 and not st.get("last_observation"):
            if role in ("scout", "researcher"):
                return "localize", "first_localize"
            if role == "verifier":
                return "verify", "first_verify"
            return "read", "first_read"
        return None
    if beat <= 1 and not st.get("last_observation"):
        named = bool(st.get("named_paths"))
        lane = str(st.get("lane") or "")
        if named or lane in ("", "A"):
            return "edit", "lane_a_or_named_paths"
        return "read", "explore_first"
    if not st.get("has_draft") and st.get("governor_cue") in ("COMMIT_DRAFT", "COMMIT_DRAFT_HARD"):
        return "edit", "commit_draft"
    if st.get("has_draft") and int(st.get("checks_since_edit") or 0) == 0:
        return "verify", "check_after_edit"
    return None


def plan_beat(state, available=None):
    """Plan one beat without calling a model.

    Returns a dict with ``needs_model``. When that is false, ``record`` is the
    decision to apply. When true, the caller runs ``DECIDE`` over ``choices``
    and then ``finish_model_beat``.
    """
    st = dict(state or {})
    beat = int(st.get("beat") or 1)
    choices = legal_choices(st)
    forced = doctrine_choice(st)
    if st.get("force_continuation"):
        klass = st.get("continuation_class") or "edit"
        if klass not in choices:
            klass = "stop"
        allow = tools_for_class(klass, available) if klass != "stop" else []
        record = decision_record(
            "%s_phase" % (st.get("role") or "agent"),
            beat,
            klass,
            "doctrine",
            allow,
            "empty_tool_continuation",
        )
        return {"needs_model": False, "record": record, "choices": choices}
    if forced is not None:
        klass, reason = forced
        if klass not in choices:
            klass = "stop" if "stop" in choices else choices[0]
            reason = "choice_removed"
        allow = tools_for_class(klass, available) if klass != "stop" else []
        record = decision_record(
            "%s_phase" % (st.get("role") or "agent"),
            beat,
            klass,
            "doctrine",
            allow,
            reason,
        )
        return {"needs_model": False, "record": record, "choices": choices}
    default = "stop" if "stop" in choices else choices[0]
    if not st.get("has_draft") and "edit" in choices:
        default = "edit"
    elif st.get("has_draft") and "verify" in choices and int(st.get("checks_since_edit") or 0) == 0:
        default = "verify"
    return {
        "needs_model": True,
        "choices": choices,
        "default": default,
        "name": "%s_phase" % (st.get("role") or "agent"),
        "beat": beat,
    }


def finish_model_beat(preview, picked, source, usage=None, margin=None, confidence=None, available=None):
    """Turn a ``DECIDE`` result into a decision record, falling back to ``default``."""
    choices = list(preview.get("choices") or [])
    default = preview.get("default")
    choice = picked if picked in choices else default
    applied = source if picked in choices else "default"
    if applied in ("low_confidence", "abstain", "error", "refusal"):
        choice = default
        applied = applied if applied != "refusal" else "default"
    if choice not in choices:
        choice = default
        applied = "default"
    allow = tools_for_class(choice, available) if choice != "stop" else []
    return decision_record(
        preview.get("name") or "phase",
        preview.get("beat") or 0,
        choice,
        applied,
        allow,
        "model_phase" if applied == "model" else applied,
        margin=margin,
        confidence=confidence,
        usage=usage,
    )


def _decision_client(llm):
    """Return ``llm`` when it is already a decision model, else ``DM.from_llm``."""
    if llm is None:
        return None
    if getattr(llm, "is_decision_model", False):
        return llm
    try:
        return DM.from_llm(llm)
    except Exception:
        return llm


def run_decide(name, llm, prompt, choices, default, state):
    """Run one ``DECIDE`` on a compact state. Failure returns ``default``.

    The decision client is passed as ``llm=``. A stray ``dm=`` keyword is never used.
    History is not included. The coding transcript is not this call's context.
    """
    client = _decision_client(llm)
    if client is None:
        return default, "error", _blank_usage(), None, None
    choice_map = {}
    for item in choices:
        choice_map[str(item)] = str(item)
    gate = DECIDE(
        name=name,
        llm=client,
        prompt=prompt,
        choices=choice_map,
        default=default,
        include_history=False,
        max_retries=1,
    )
    mem = MEMORY()
    mem.add_msg("user", str((state or {}).get("last_observation") or (state or {}).get("task") or ""))
    try:
        mem = gate(mem, dict(state or {}))
    except Exception:
        return default, "error", _blank_usage(), None, None
    outcome = mem.get_var("%s_outcome" % name) or {}
    picked = mem.get_var("%s_result" % name)
    source = str(outcome.get("source") or "model")
    usage = outcome.get("usage") if isinstance(outcome.get("usage"), dict) else _blank_usage()
    margin = outcome.get("margin")
    confidence = outcome.get("confidence")
    if source in ("low_confidence", "abstain", "default", "error", "refusal"):
        return default, source, usage, margin, confidence
    if picked not in choice_map:
        return default, "default", usage, margin, confidence
    return picked, "model", usage, margin, confidence


def phase_prompt(state):
    """Return the short instruction for a phase ``DECIDE``. The state dict is the evidence."""
    role = (state or {}).get("role") or "builder"
    return (
        "Choose the next move class for the %s. "
        "Use the state fields only. Do not invent a patch or a command."
        % role
    )


def repair_policy(outcome, t1):
    """Return a policy decision for repair, or a marker that the ladder is ambiguous.

    ``verifier_blocked`` and a pass never call a model. ``verifier_failed`` keeps
    the V5d warm-repair path. Ambiguous critic results set ``model_needed``.
    """
    data = outcome or {}
    level = str(data.get("verification_level") or "")
    if level == "verifier_blocked":
        return {
            "choice": "blocked",
            "source": "policy",
            "reason": "verifier_blocked",
            "model_needed": False,
        }
    if data.get("passed"):
        return {
            "choice": "accept",
            "source": "policy",
            "reason": "passed",
            "model_needed": False,
        }
    ambiguous = bool(data.get("inconclusive")) or level in ("inconclusive", "partial", "")
    if not ambiguous and level == "verifier_failed":
        return {
            "choice": "warm_repair",
            "source": "policy",
            "reason": "verifier_failed",
            "model_needed": False,
        }
    if not ambiguous and level not in ("", "inconclusive", "partial"):
        return {
            "choice": "warm_repair",
            "source": "policy",
            "reason": level or "failed",
            "model_needed": False,
        }
    t1_failed = bool(isinstance(t1, dict) and t1.get("eligible") and not t1.get("passed"))
    default = "warm_repair" if t1_failed else "accept"
    return {
        "choice": default,
        "source": "default",
        "reason": "ambiguous",
        "model_needed": True,
        "default": default,
    }


def delegate_role_choices(names, scout_calls=0, debugger_calls=0):
    """Return registry names still legal under the V5d numeric caps."""
    out = []
    for name in names or []:
        role = str(name or "").strip().lower()
        if not role:
            continue
        if role == "scout" and int(scout_calls) >= 2:
            continue
        if role == "debugger" and int(debugger_calls) >= 1:
            continue
        if role not in out:
            out.append(role)
    return out
