"""Answer a message that arrives while the agent is working.

The message is already queued for the agent's next step. This makes one short
side call so the person hears back at once, and decides whether the work should
continue, change direction, or stop.
"""

import threading

from hotfix_harness.neo.agent import call_model


DECISIONS = ("continue", "redirect", "stop")
MARKER = "DECISION:"
INSTRUCTIONS = (
    "You are Hotfix, in the middle of a task, and the person just sent a message. Reply in one or two "
    "sentences: answer them from what you know, or say what you will do about it. Do not claim work that "
    "is not listed. End with a last line that is exactly DECISION: continue, DECISION: redirect "
    "(they changed what you should do), or DECISION: stop (they told you to stop)."
)


def _situation(session, message):
    """Return the short description of the work in progress."""
    state = session.status_state()
    jobs = ["%s %s: %s" % (job.get("job_id"), job.get("status"), job.get("label") or job.get("goal") or "") for job in state["jobs"]]
    task = ""
    for item in reversed(session.memory.get_msgs()):
        if item.get("role") == "user":
            task = str(item.get("content") or "")[:2000]
            break
    return "Task: %s\nSteps so far: %d\nFiles changed: %s\nJobs:\n%s\n\nThe person says: %s" % (
        task,
        state["steps"],
        ", ".join(state["changed"]) or "none",
        "\n".join(jobs) or "none",
        message,
    )


def parse(reply):
    """Split a side reply into ``(text, decision)``.

    Example::

        >>> parse("Stopping now.\\nDECISION: stop")
        ('Stopping now.', 'stop')
    """
    text, _marker, tail = str(reply).partition(MARKER)
    decision = tail.strip().lower().split(" ")[0].strip(".") if tail.strip() else ""
    return text.strip(), decision if decision in DECISIONS else "continue"


def _one_call(session, llm, messages):
    """Stream one side reply to the person and return its ``(text, decision)``."""
    streamed = []
    shown = [0]

    def _on_event(event):
        if event.get("type") != "text_delta":
            return
        streamed.append(event.get("delta") or "")
        reply = "".join(streamed)
        # Hold back the tail that could be the start of the decision line.
        visible = reply.partition(MARKER)[0]
        upto = len(visible) if MARKER in reply else max(shown[0], len(visible) - len(MARKER))
        if upto > shown[0]:
            session.emit_event({"type": "message_update", "channel": "steer", "delta": visible[shown[0]:upto]})
            shown[0] = upto

    # Some providers send the whole reply in the final event and no deltas.
    # The person is waiting: skip extended reasoning where the route lets us say so.
    params = {"reasoning": {"enabled": False}} if getattr(llm, "service", "") == "openrouter" else None
    message_out = call_model(llm, messages, [], params, session.cancel_event, _on_event)
    reply = message_out.get("content") or "".join(streamed)
    return parse(reply)


def answer(session, message, voice=None):
    """Make the side call, stream it on channel ``steer``, and act on the decision."""
    llm, _spec = session.llm_builder(role="strategist")
    messages = [
        {"role": "system", "content": INSTRUCTIONS},
        {"role": "user", "content": _situation(session, message)},
    ]
    # A model that sends only the decision line has not answered the person, so it is asked once more.
    for _attempt in range(2):
        text, decision = _one_call(session, llm, messages)
        if text:
            break
    if voice is not None:
        gate = voice()
        text = gate.feed(text) + gate.finish()
    session.emit_event({"type": "hotfix_steer_reply", "text": text, "decision": decision})
    if decision == "stop":
        session.cancel_event.set()
    return decision


def start(session, message, voice=None):
    """Run :func:`answer` on its own thread so the work is never held up."""

    def _run():
        try:
            answer(session, message, voice)
        except Exception as exc:  # a failed side reply must not disturb the running turn
            session.emit_event({"type": "hotfix_notice", "text": "Could not reply while working: %s" % exc})

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return thread
