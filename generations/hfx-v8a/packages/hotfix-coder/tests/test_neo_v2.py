"""Automated tests for the ``hotfix neo-v2`` prototype."""

import asyncio
import re

from hotfix_coder.neo_v2.app import NeoV2App
from hotfix_coder.neo_v2.kit import CenteredModal, LogsModal, PickerModal, SettingsModal
from hotfix_coder.neo_v2.onboarding import OnboardingScreen, ReviewModal
from hotfix_coder.neo_v2.tokens import get_palette
from hotfix_coder.neo_v2.transcript import (
    CodeBlockCard,
    DiffCard,
    ProseBlock,
    QuestionCard,
    TurnFooter,
    UserMessage,
    local_hhmmss_cc,
)


def test_hhmmss_cc_format():
    """Timestamp omits date and includes hundredths of a second."""
    stamp = local_hhmmss_cc()
    assert re.match(r"^\d{2}:\d{2}:\d{2}\.\d{2}$", stamp), stamp


def test_crimson_soft_charcoal_palette():
    """Default crimson palette uses soft charcoal (not pure black) and deep crimson."""
    pal = get_palette("crimson")
    assert pal["stage"] != "#000000"
    assert pal["surface"] != "#000000"
    assert pal["heat"][0] == "#b91c1c"


def test_shell_left_rail_and_header_actions():
    """Top bar has Settings, View Logs, Copy Chat; rail sits on the left; no bottom status bar."""
    async def _run():
        app = NeoV2App(skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            assert app.query_one("#neo-settings-btn")
            assert app.query_one("#neo-logs-btn")
            assert app.query_one("#neo-copy-chat-btn")
            assert not app.query("#neo-status-line")

            rail = app.query_one("#neo-rail")
            stage = app.query_one("#neo-stage-wrap")
            assert rail.region.x < stage.region.x

            await pilot.click("#neo-settings-btn")
            await pilot.pause(0.1)
            assert isinstance(app.screen, SettingsModal)
            assert isinstance(app.screen, CenteredModal)
            await pilot.press("escape")
            await pilot.pause(0.1)
            assert not isinstance(app.screen, SettingsModal)

            await pilot.click("#neo-logs-btn")
            await pilot.pause(0.1)
            assert isinstance(app.screen, LogsModal)
            await pilot.press("escape")
            await pilot.pause(0.1)

    asyncio.run(_run())


def test_transcript_always_visible_copy_and_subdued_footer():
    """Scenario 1 renders highlighted UserMessage, ProseBlock, DiffCard, CodeBlockCard, and TurnFooter."""
    async def _run():
        app = NeoV2App(skip_onboarding=True, speed=8.0, start_scenario="retry")
        async with app.run_test(size=(144, 42)) as pilot:
            for _ in range(40):
                await pilot.pause(0.1)
                if list(app.query(TurnFooter)):
                    break
            user_msgs = list(app.query(UserMessage))
            assert len(user_msgs) == 1
            assert user_msgs[0].query_one(".neo-copy-msg")
            assert re.match(r"^\d{2}:\d{2}:\d{2}\.\d{2}$", user_msgs[0]._stamp)

            proses = list(app.query(ProseBlock))
            assert len(proses) >= 1
            assert proses[0].query_one(".neo-copy-prose")

            codes = list(app.query(CodeBlockCard))
            assert len(codes) == 1
            assert codes[0].query_one(".neo-code-copy")

            diffs = list(app.query(DiffCard))
            assert len(diffs) == 1

            footers = list(app.query(TurnFooter))
            assert len(footers) == 1
            trace_btn = footers[0].query_one(".neo-footer-trace")
            assert str(trace_btn.label).startswith("Trace: ")
            assert str(trace_btn.label).endswith("...")

            await pilot.click("#neo-copy-chat-btn")
            await pilot.pause(0.05)

            app.query_one("#neo-rail").scroll_end(animate=False)
            await pilot.pause(0.05)
            await pilot.click("#rail-review-btn")
            await pilot.pause(0.1)
            assert isinstance(app.screen, ReviewModal)
            await pilot.press("escape")
            await pilot.pause(0.1)

    asyncio.run(_run())


def test_question_scenario_and_model_picker():
    """Scenario 2 asks a question, resumes on option click, and model picker filters cleanly."""
    async def _run():
        app = NeoV2App(skip_onboarding=True, speed=8.0, start_scenario="question")
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.9)
            qcards = list(app.query(QuestionCard))
            assert len(qcards) == 1
            await pilot.click(".neo-question-opt")
            await pilot.pause(1.2)
            assert len(app.query(TurnFooter)) == 1

            await pilot.press("ctrl+p")
            await pilot.pause(0.1)
            assert isinstance(app.screen, PickerModal)
            await pilot.press("escape")
            await pilot.pause(0.1)

    asyncio.run(_run())


def test_onboarding_flow():
    """Onboarding walks through all 4 beats cleanly."""
    async def _run():
        app = NeoV2App(skip_onboarding=False)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            assert isinstance(app.screen, OnboardingScreen)
            await pilot.click("#onb-next-1")
            await pilot.pause(0.1)
            await pilot.click("#onb-choose-cloud")
            await pilot.pause(1.2)
            await pilot.click("#onb-next-3")
            await pilot.pause(0.1)
            await pilot.click("#onb-pal-slate-neon")
            await pilot.pause(0.1)
            await pilot.click("#onb-pal-crimson")
            await pilot.pause(0.1)
            await pilot.click("#onb-finish")
            await pilot.pause(0.1)
            assert not isinstance(app.screen, OnboardingScreen)

    asyncio.run(_run())
