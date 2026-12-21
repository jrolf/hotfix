"""WP-14: finished replies and thoughts split at Markdown block boundaries."""

import asyncio
import re
from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.model import copy_chat_from_model, split_markdown_blocks
from hotfix_coder.neo_v7.transcript import ProseBlock, ThoughtBlock

from neo_v7_fixtures import build_synthetic_session
from test_neo_v7 import FakeEngine
from test_neo_v7_model import SCRIPTED_MODEL_COPY


def _screen_lines(svg):
    """Return visible SVG text, dropping the live clock so two runs can match."""
    parts = re.findall(r">([^<]*)</text>", svg)
    lines = []
    clock = re.compile(r"\d{2}:\d{2}:\d{2}")
    for part in parts:
        text = part.replace("&#160;", " ").replace("\xa0", " ")
        if clock.search(text):
            continue
        lines.append(text)
    return lines


def test_split_markdown_blocks_keeps_lists_fences_and_tables_whole():
    """A list, fence, and table stay one block, and the slices join back to the source."""
    source = (
        "Intro\n\n"
        "- a\n- b\n\n"
        "```python\nprint(1)\n```\n\n"
        "| c | d |\n|---|---|\n| 1 | 2 |\n\n"
        "Close"
    )
    blocks = split_markdown_blocks(source)
    assert "".join(blocks) == source
    assert len(blocks) == 5
    assert blocks[1].startswith("- a")
    assert "```python" in blocks[2]
    assert "| c | d |" in blocks[3]


def test_scripted_session_screen_matches_the_unsplit_baseline():
    """After the split, the scripted session still shows the same reply lines and Copy Chat."""

    async def run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            build_synthetic_session(app, 2)
            await pilot.pause(0.5)
            prose = list(app.query(ProseBlock))
            assert len(prose) == 2
            for block in prose:
                assert len(list(block.query(".neo-prose-md"))) == 3
            assert copy_chat_from_model(app._segments) == SCRIPTED_MODEL_COPY
            kinds = [segment["kind"] for segment in app._segments]
            assert kinds.count("prose") == 6
            svg = app.export_screenshot()
            after = _screen_lines(svg)
            shown = [line for line in after if "Point" in line or "Question" in line]
            # Captured from the same scripted session before replies were split.
            assert shown == [
                "Point 1.2: the runner keeps its state in one place.",
                "Point 1.3: the runner keeps its state in one place.",
                "Question 2 about the runner.",
                "Point 2.1: the runner keeps its state in one place.",
                "Point 2.2: the runner keeps its state in one place.",
                "Point 2.3: the runner keeps its state in one place.",
            ]

    asyncio.run(run())


def test_expanded_thought_stays_markdown_and_splits_into_blocks():
    """An expanded thought still renders Markdown, one widget per block."""

    async def run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.05)
            app._on_ui_event({"type": "user_message", "text": "Hi", "stamp": "12:00:00.00"})
            app._on_ui_event({
                "type": "thinking_delta",
                "hop": 0,
                "role": "strategist",
                "delta": "First thought paragraph.\n\nSecond thought paragraph.",
            })
            app._on_ui_event({"type": "prose_delta", "delta": "Done."})
            app._on_ui_event({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True})
            app._flush_stream_queues()
            await pilot.pause(0.3)
            thought = app.query_one(ThoughtBlock)
            thought.toggle()
            await pilot.pause(0.3)
            bodies = list(thought.query(".neo-thought-body"))
            assert len(bodies) == 2
            assert "First thought paragraph." in bodies[0]._markdown
            assert "Second thought paragraph." in bodies[1]._markdown
            thought_kinds = [segment["kind"] for segment in app._segments if segment["kind"] == "thought"]
            assert len(thought_kinds) == 2

    asyncio.run(run())
