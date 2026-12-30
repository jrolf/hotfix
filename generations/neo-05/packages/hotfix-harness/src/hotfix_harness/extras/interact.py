"""Asking the person: suspend the turn on a question card and resume on the answer.

``suspend`` is ported from the Hotfix strategist, so every client that already
draws ``extension_ui_request`` cards draws these. Tools that need the person
(questions, approvals, secret entry) return ``suspend(...)`` as their outcome.
"""

from hotfix_harness.conversation.turns import (
    MODE_STAY_ID,
    MODE_SWITCH_ID,
    MODE_SWITCH_KIND,
    PLAN_APPROVAL_KIND,
    PLAN_BUILD_ID,
    PLAN_CANCEL_ID,
    PLAN_REVISE_ID,
)
from hotfix_harness.extras.toolkit import adapt, outcome


NOBODY_TEXT = "No person is available to answer. State what you need and stop."


def _choice_rows(choices, kind):
    """Return ``[{id, label}]``, with stable ids for plan and mode cards."""
    fixed = {
        PLAN_APPROVAL_KIND: (PLAN_BUILD_ID, PLAN_REVISE_ID, PLAN_CANCEL_ID),
        MODE_SWITCH_KIND: (MODE_SWITCH_ID, MODE_STAY_ID),
    }
    ids = fixed.get(kind) or ()
    rows = []
    for index, label in enumerate(choices or []):
        text = str(label)
        choice_id = ids[index] if index < len(ids) else text
        rows.append({"id": choice_id, "label": text})
    return rows


def suspend(session, question, choices=None, extra=None, ctx=None):
    """Suspend ``session`` on ``question`` and emit the answerable card; return the tool outcome.

    ``extra`` is merged into the pending record and the event (a plan approval
    carries ``kind`` and ``plan_path`` this way). A one-shot run has nobody to
    answer, and a clone (``ctx`` names the calling agent) may not interrupt the
    person, so both get a refusal instead of a suspension.

    Example::

        return suspend(session, "Which database?", ["SQLite", "Postgres"])
    """
    if ctx is not None and ctx["agent"]["depth"] > 0:
        return outcome("Only the main agent can ask the person. Report what you need in your receipt.", True, "no_person")
    if session.config.get("one_shot"):
        return outcome(NOBODY_TEXT, True, "no_person")
    question = str(question or "Clarification needed.").replace('\\"', '"').strip()
    kind = str((extra or {}).get("kind") or "question")
    rows = _choice_rows(choices, kind)
    pending = {"choices": rows} if rows else {"type": "string"}
    pending.update(extra or {})
    pending["kind"] = kind
    session.memory.suspend(reason=question, pending=pending)
    suspension = session.memory.get_suspension() or {}
    event = {
        "type": "extension_ui_request",
        "id": suspension.get("id") or "",
        "method": "select" if choices else "input",
        "title": question,
        "options": [row["label"] for row in rows],
    }
    event.update(extra or {})
    event["kind"] = kind
    event["choices"] = rows
    session.emit_event(event)
    text = "Session suspended awaiting the person's answer: %s" % question
    return outcome(text, suspend=True, question=question)


def adapt_asking(session, build, mutating=False, parallel=False):
    """Return a seam entry for a ported tool that may need to ask the person something.

    ``build(suspend_fn)`` returns a ``thoughtflow.TOOL``. The ported tools call
    ``suspend_fn(question, choices, extra)`` and then return text; the question
    is recorded here and turned into a suspension after the tool returns, so
    the tool body stays as it is in Hotfix.
    """
    asked = []

    def _ask(question, choices=None, extra=None):
        asked.append((question, choices, extra))

    plain = adapt(build(_ask), mutating=mutating, parallel=parallel)
    run_tool = plain["run"]

    def _run(ctx, args):
        del asked[:]
        result = run_tool(ctx, args)
        if not asked:
            return result
        question, choices, extra = asked.pop()
        suspended = suspend(session, question, choices, extra, ctx=ctx)
        if not suspended.get("suspend"):
            return suspended
        return dict(suspended, text=result["text"])

    plain["run"] = _run
    return plain
