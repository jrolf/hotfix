"""WP-13: the transcript model sits behind the current rendering.

Copy Chat on a live FakeEngine session stays the engine markdown. Without that
transcript, Copy Chat, Copy Msg, Undo, Fork, and quoting read the model.
"""

import asyncio

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.model import copy_chat_from_model, quote_from_model
from hotfix_coder.neo_v7.transcript import ProseBlock, UserMessage

from neo_v7_fixtures import build_synthetic_session
from test_neo_v7 import FakeEngine


# Captured from the scripted two-turn session before the model existed.
# FakeEngine.transcript_markdown() is what Copy Chat returned then, and still returns.
SCRIPTED_LIVE_COPY = "# Transcript\n\nHello"

# The same session's user and prose text, in the YOU / AGENT form the stage walk
# was written to produce. Prose sits inside TurnPipe, so the old walk missed it;
# the model copy includes it, and this string is the conversation that was shown.
SCRIPTED_MODEL_COPY = (
    "YOU (12:00:00.00):\nQuestion 1 about the runner.\n\n"
    "AGENT:\nPoint 1.1: the runner keeps its state in one place.\n\n"
    "Point 1.2: the runner keeps its state in one place.\n\n"
    "Point 1.3: the runner keeps its state in one place.\n\n"
    "YOU (12:00:00.00):\nQuestion 2 about the runner.\n\n"
    "AGENT:\nPoint 2.1: the runner keeps its state in one place.\n\n"
    "Point 2.2: the runner keeps its state in one place.\n\n"
    "Point 2.3: the runner keeps its state in one place."
)


class NoMarkdownEngine(FakeEngine):
    """FakeEngine whose Copy Chat path has to read the model."""

    transcript_markdown = None


def test_scripted_live_copy_chat_is_byte_identical():
    """A live scripted session still copies the engine transcript, byte for byte."""

    async def run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        copied = []
        app.copy_text_with_toast = lambda text, message: copied.append(text)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            build_synthetic_session(app, 2)
            await pilot.pause(0.05)
            app.copy_full_chat()
            assert copied == [SCRIPTED_LIVE_COPY]
            assert copy_chat_from_model(app._segments) == SCRIPTED_MODEL_COPY

    asyncio.run(run())


def test_copy_chat_without_engine_markdown_reads_the_model():
    """Fixture Copy Chat is the model text, including prose nested in the turn pipe."""

    async def run():
        app = NeoV7App(engine=NoMarkdownEngine(), settings={"motion": "off"}, skip_onboarding=True)
        copied = []
        app.copy_text_with_toast = lambda text, message: copied.append(text)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            build_synthetic_session(app, 2)
            await pilot.pause(0.05)
            app.copy_full_chat()
            assert copied == [SCRIPTED_MODEL_COPY]
            kinds = [segment["kind"] for segment in app._segments]
            assert "user" in kinds
            assert "prose" in kinds
            assert "thought" in kinds
            for segment in app._segments:
                assert set(segment) >= {"id", "turn", "kind", "data", "expanded", "height", "width"}

    asyncio.run(run())


def test_copy_msg_undo_fork_and_quote_read_the_model():
    """Copy Msg, Undo, Fork, and quote use model text and model turns."""

    class Forking(NoMarkdownEngine):
        def __init__(self):
            super().__init__()
            self.forked = []

        def fork(self, turn_index):
            self.forked.append(turn_index)
            return {"session_id": "fork-%d" % turn_index, "turns": turn_index, "title": "Fork"}

    async def run():
        eng = Forking()
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True)
        copied = []
        app.copy_text_with_toast = lambda text, message: copied.append(text)
        app._open_terminal = lambda argv, cwd: (True, "Terminal")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            ev = app._on_ui_event
            ev({"type": "user_message", "text": "Keep this ask", "stamp": "12:00:00.00"})
            ev({"type": "prose_delta", "delta": "The runner retries three times."})
            ev({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True})
            ev({"type": "user_message", "text": "Drop this ask", "stamp": "12:00:01.00"})
            ev({"type": "prose_delta", "delta": "Second reply."})
            ev({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True})
            app._flush_stream_queues()
            await pilot.pause(0.1)

            user = list(app.query(UserMessage))[0]
            user.query_one(".neo-copy-msg").press()
            await pilot.pause(0.05)
            assert copied[-1] == "Keep this ask"

            ev({"type": "question", "prompt": "Ship it?", "options": ["Yes", "No"], "request_id": "q1"})
            await pilot.pause(0.05)
            app._on_question_answered("Yes", request_id="q1")
            await pilot.pause(0.05)
            answer = list(app.query(UserMessage))[-1]
            answer.query_one(".neo-copy-msg").press()
            await pilot.pause(0.05)
            assert copied[-1] == "Selected: Yes"

            prose = list(app.query(ProseBlock))[0]
            prose.query_one(".neo-copy-prose").press()
            await pilot.pause(0.05)
            assert copied[-1] == "The runner retries three times."

            app._selected_text = "retries three"
            assert quote_from_model(app._segments, app._selected_text) == "retries three"
            app.action_quote_selection()
            quoted = app.query_one("#neo-composer").text
            assert "> retries three" in quoted

            app.fork_from(1)
            assert eng.forked == [1]
            app.fork_from(9)
            assert eng.forked == [1]

            app.undo_from(2)
            await pilot.pause(0.15)
            assert eng.rewound == [2]
            assert [segment["turn"] for segment in app._segments if segment["kind"] == "user"] == [1]
            assert copy_chat_from_model(app._segments).startswith("YOU (12:00:00.00):\nKeep this ask")
            assert "Drop this ask" not in copy_chat_from_model(app._segments)
            assert "Second reply." not in copy_chat_from_model(app._segments)

    asyncio.run(run())
