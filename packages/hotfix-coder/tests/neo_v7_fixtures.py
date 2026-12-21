"""Shared helpers for the Neo V7 performance and animation baselines.

``build_synthetic_session`` drives ``NeoV7App._on_ui_event`` with scripted engine events
so tests can build conversations of any length without a model.  The event shapes are the
same ones the demo (``--shots``) code in ``neo_v7/app.py`` uses.
"""


def build_synthetic_session(app, turns, thought_chars=0):
    """Append ``turns`` finished turns to ``app`` through scripted UI events.

    Each turn is a user message, a short thought (``thought_chars`` characters long when
    given), a tool row, a few prose paragraphs, and a turn end.  Call from inside
    ``app.run_test`` after the app has mounted.  Example::

        build_synthetic_session(app, 50)
        build_synthetic_session(app, 1, thought_chars=200000)
    """
    ev = app._on_ui_event
    for n in range(1, int(turns) + 1):
        ev({"type": "user_message", "text": "Question %d about the runner." % n, "stamp": "12:00:00.00"})
        if thought_chars:
            sentence = "Weighing the retry policy against the queue depth. "
            thought = (sentence * (int(thought_chars) // len(sentence) + 1))[: int(thought_chars)]
        else:
            thought = "Checking point %d." % n
        ev({"type": "thinking_delta", "hop": 0, "role": "strategist", "delta": thought})
        body = "\n\n".join("Point %d.%d: the runner keeps its state in one place." % (n, k) for k in range(1, 4))
        ev({"type": "prose_delta", "delta": body})
        ev({"type": "turn_end", "status": "Done", "duration": 2, "turn_cost": 0.001, "trace_id": "", "ok": True})
        app._flush_stream_queues()
