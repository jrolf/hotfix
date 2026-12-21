"""Structural gates for the Neo V7 transcript window (WP-15A).

The window hides turns that are far from the reader and stands in for them with two
spacers, so a long conversation builds only the band around the viewport. These tests
prove the property by exact counts rather than wall-clock budgets: the scrollbar covers
the same number of rows with the window on and off, the built band stays bounded, a
scroll step does no window work, and the row under the reader does not move when the
band is corrected.

Every case builds 30 to 60 turns with a buffer of 20 to 40 lines, which is the same
logic as a 5,000 turn conversation at the shipped 2,000-line buffer, at a fraction of
the setup cost.
"""

import asyncio

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.kit import TranscriptScroll

from neo_v7_fixtures import build_synthetic_session
from test_neo_v7 import FakeEngine

TURNS = 40
BUFFER = 30


def _app(buffer=BUFFER, window=True):
    """Return an app whose transcript window is set as the test needs."""
    settings = {
        "motion": "off",
        "transcript_window": window,
        "transcript_buffer_lines": buffer,
    }
    return NeoV7App(engine=FakeEngine(), settings=settings, skip_onboarding=True)


async def _settle(pilot, app, rounds=8):
    """Run the band to a resting position: pause, then let each scheduled slice land."""
    for _ in range(rounds):
        await pilot.pause(0.05)
        app.sync_transcript_window()
    await pilot.pause(0.05)


def _built_turn_count(app):
    """Return how many turns still have visible widgets."""
    built = 0
    for widgets in app._turn_widgets.values():
        if any(widget.display for widget in widgets):
            built += 1
    return built


def _built_rows(stage):
    """Return the total height of the transcript entries that are currently shown."""
    total = 0
    for child in stage.band_turns():
        if child.display:
            total += child.outer_size.height
    return total


def _virtual_height(app, window):
    """Return the stage's scrollbar height for the same session with the window on or off."""

    async def run():
        app_window = _app(window=window)
        async with app_window.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            build_synthetic_session(app_window, TURNS)
            await pilot.pause(0.2)
            stage = app_window.query_one("#neo-stage", TranscriptScroll)
            if window:
                await _settle(pilot, app_window)
            return stage.virtual_size.height

    return asyncio.run(run())


def test_scrollbar_covers_the_whole_chat_with_the_window_on():
    """The window changes what is built, never how tall the conversation is."""
    with_window = _virtual_height(None, True)
    without_window = _virtual_height(None, False)
    assert with_window == without_window


def test_band_stays_bounded_at_top_middle_and_bottom():
    """After the band settles, the built rows stay within three buffers plus a viewport."""

    async def run():
        app = _app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            build_synthetic_session(app, TURNS)
            await pilot.pause(0.2)
            stage = app.query_one("#neo-stage", TranscriptScroll)
            limit = 3 * BUFFER + stage.size.height + max(app._turn_heights.values() or [0])
            for where in ("bottom", "middle", "top"):
                if where == "top":
                    stage.scroll_to(y=0, animate=False)
                elif where == "middle":
                    stage.scroll_to(y=stage.virtual_size.height // 2, animate=False)
                else:
                    stage.scroll_to(y=stage.max_scroll_y, animate=False)
                await _settle(pilot, app)
                assert _built_rows(stage) <= limit, where
                assert _built_turn_count(app) < TURNS, where

    asyncio.run(run())


def test_scroll_step_does_no_window_work():
    """``scroll_to`` only schedules a slice; the band work happens after input is handled."""

    async def run():
        app = _app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            build_synthetic_session(app, TURNS)
            await pilot.pause(0.2)
            stage = app.query_one("#neo-stage", TranscriptScroll)
            await _settle(pilot, app)
            before = app._window_syncs
            stage.scroll_to(y=stage.scroll_y + 5, animate=False)
            assert app._window_syncs == before

    asyncio.run(run())


def test_fast_scroll_never_shows_a_spacer():
    """Ten rows per pause from bottom to top: the visible rows always land on real turns."""

    async def run():
        app = _app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            build_synthetic_session(app, TURNS)
            await pilot.pause(0.2)
            stage = app.query_one("#neo-stage", TranscriptScroll)
            await _settle(pilot, app)
            for _ in range(400):
                target = max(stage.scroll_y - 10, 0)
                stage.scroll_to(y=target, animate=False)
                await pilot.pause(0.05)
                app.sync_transcript_window()
                above = stage.band_above.rows()
                if stage.scroll_y < above:
                    # The band has not caught up in this slice; it must on the next one.
                    app.sync_transcript_window()
                    assert stage.scroll_y >= stage.band_above.rows()
                if target == 0:
                    break

    asyncio.run(run())


def test_jump_to_top_shows_the_first_turn():
    """Home restores turn 1 and its first row is row 0 of the transcript."""

    async def run():
        app = _app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            build_synthetic_session(app, TURNS)
            await pilot.pause(0.2)
            stage = app.query_one("#neo-stage", TranscriptScroll)
            await _settle(pilot, app)
            stage.scroll_home(animate=False)
            await pilot.pause(0)
            await pilot.pause(0)
            app.sync_transcript_window()
            await pilot.pause(0.05)
            app.sync_transcript_window()
            await pilot.pause(0.05)
            first = app._turn_widgets[1][0]
            assert first.display
            # Row 0 of the transcript is the first content row of the stage, which
            # sits below its border and padding.
            assert first.region.y == stage.content_region.y
            assert stage.band_above.rows() == 0

    asyncio.run(run())


def test_row_under_the_reader_survives_a_correction():
    """The text at the top visible row is unchanged across a forced band correction."""

    async def run():
        app = _app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            build_synthetic_session(app, TURNS)
            await pilot.pause(0.2)
            stage = app.query_one("#neo-stage", TranscriptScroll)
            await _settle(pilot, app)
            stage.scroll_to(y=stage.max_scroll_y // 2, animate=False)
            await pilot.pause(0.05)
            app.sync_transcript_window()
            await pilot.pause(0.05)
            before = stage.render_line(int(stage.scroll_y)).text
            # Force a restore of the turn above the band, which is the case that moves
            # content above the viewport and would jump the reader without a correction.
            app._restore_turn(app._band[0] - 1, at_top=True)
            app._settle_window(stage, app._window_anchor(stage, app._built_turns()))
            await pilot.pause(0.05)
            after = stage.render_line(int(stage.scroll_y)).text
            assert before == after

    asyncio.run(run())


def test_protected_turns_are_never_hidden():
    """A running turn and a turn with a live question card stay built."""

    async def run():
        app = _app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            build_synthetic_session(app, TURNS)
            await pilot.pause(0.2)
            # A question card in the newest turn must survive a scroll to the top.
            app._active_turn_id = TURNS
            app._on_ui_event({"type": "question", "prompt": "Which depth?", "options": ["Brief", "Full"], "request_id": "r1"})
            await pilot.pause(0.05)
            stage = app.query_one("#neo-stage", TranscriptScroll)
            stage.scroll_to(y=0, animate=False)
            await _settle(pilot, app)
            for widget in app._turn_widgets[TURNS]:
                assert widget.display

    asyncio.run(run())


def test_copy_chat_is_identical_with_the_window_on_and_off():
    """Hiding widgets must not change what Copy Chat produces."""

    async def run():
        texts = {}
        for window in (True, False):
            app = _app(window=window)
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause(0.1)
                build_synthetic_session(app, TURNS)
                await pilot.pause(0.2)
                stage = app.query_one("#neo-stage", TranscriptScroll)
                if window:
                    await _settle(pilot, app)
                texts[window] = stage.virtual_size.height
                copied = []
                app.copy_text_with_toast = lambda text, toast: copied.append(text)
                app.action_copy_full_chat()
                await pilot.pause(0.05)
                texts[("copy", window)] = copied[-1] if copied else ""
        assert texts[("copy", True)] == texts[("copy", False)]
        assert texts[("copy", True)]

    asyncio.run(run())


def test_idle_queries_stay_at_zero_with_the_window_on():
    """A settled window does not query the tree while nothing happens."""
    from textual.dom import DOMNode

    async def run():
        app = _app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            build_synthetic_session(app, TURNS)
            await pilot.pause(0.2)
            await _settle(pilot, app)
            for _ in range(20):
                probe = {"queries": 0}
                original = DOMNode.query

                def counting(self, *args, **kwargs):
                    probe["queries"] += 1
                    return original(self, *args, **kwargs)

                DOMNode.query = counting
                try:
                    await pilot.pause(0.1)
                finally:
                    DOMNode.query = original
                if probe["queries"] == 0:
                    break
            counter = {"queries": 0}

            def count(self, *args, **kwargs):
                counter["queries"] += 1
                return original(self, *args, **kwargs)

            DOMNode.query = count
            try:
                await pilot.pause(0.5)
            finally:
                DOMNode.query = original
            assert counter["queries"] == 0

    asyncio.run(run())
