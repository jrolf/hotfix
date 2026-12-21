"""Automated tests for the ``hotfix neo-v3`` prototype."""

import asyncio

from hotfix_coder.neo_v3.app import NeoV3App
from hotfix_coder.neo_v3.kit import (
    LogsModal,
    OptionPickerModal,
    SettingsModal,
    ShortcutsModal,
    TablePickerModal,
)
from hotfix_coder.neo_v3.onboarding import OnboardingScreen
from hotfix_coder.neo_v3.tokens import HOTFIX_URL, LINKEDIN_URL
from hotfix_coder.neo_v3.transcript import (
    CodeBlockCard,
    DiffCard,
    LaneCard,
    TurnFooter,
)


def test_topbar_order_brand_link_and_credit_responsive():
    """Top bar has flame brand (opens hotfixcoder.com), ordered right buttons, and responsive credit."""
    opened = []

    async def _run():
        app = NeoV3App(skip_onboarding=True)
        app.open_url = lambda url: opened.append(url)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            assert not app.query("#neo-workspace")
            assert not app.query("#neo-session-btn")

            copy_btn = app.query_one("#neo-copy-chat-btn")
            logs_btn = app.query_one("#neo-logs-btn")
            sc_btn = app.query_one("#neo-shortcuts-btn")
            set_btn = app.query_one("#neo-settings-btn")
            assert copy_btn.region.x < logs_btn.region.x < sc_btn.region.x < set_btn.region.x

            await pilot.click("#neo-brand")
            assert opened[-1] == HOTFIX_URL

            credit_row = app.query_one("#neo-credit-row")
            assert credit_row.display
            await pilot.click("#neo-credit-link")
            assert opened[-1] == LINKEDIN_URL

        app_narrow = NeoV3App(skip_onboarding=True)
        async with app_narrow.run_test(size=(96, 36)) as pilot:
            await pilot.pause(0.1)
            assert app_narrow.screen.has_class("hide-credit")

    asyncio.run(_run())


def test_keyboard_modals_and_shortcuts():
    """Mode, Model, Shortcuts, Logs, and Settings modals support arrow keys, Enter, and Escape."""
    async def _run():
        app = NeoV3App(skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)

            await pilot.press("ctrl+m")
            await pilot.pause(0.1)
            assert isinstance(app.screen, OptionPickerModal)
            await pilot.press("down")
            await pilot.press("enter")
            await pilot.pause(0.1)
            assert app._state["mode"] == "Plan"

            await pilot.press("ctrl+p")
            await pilot.pause(0.1)
            assert isinstance(app.screen, TablePickerModal)
            await pilot.press("down")
            await pilot.press("enter")
            await pilot.pause(0.1)
            assert app._state["model"] == "anthropic/claude-sonnet-5.5"

            await pilot.press("ctrl+k")
            await pilot.pause(0.1)
            assert isinstance(app.screen, ShortcutsModal)
            await pilot.press("escape")
            await pilot.pause(0.1)

            await pilot.press("ctrl+l")
            await pilot.pause(0.1)
            assert isinstance(app.screen, LogsModal)
            await pilot.press("escape")
            await pilot.pause(0.1)

            await pilot.press("ctrl+s")
            await pilot.pause(0.1)
            assert isinstance(app.screen, SettingsModal)
            await pilot.press("escape")
            await pilot.pause(0.1)

    asyncio.run(_run())


def test_nested_tree_streamed_cards_and_slim_footer():
    """Scenario 1 nests Verifier under Builder, streams code/diff, and omits files/passed in footer."""
    async def _run():
        app = NeoV3App(skip_onboarding=True, speed=10.0, start_scenario="retry")
        async with app.run_test(size=(144, 42)) as pilot:
            for _ in range(50):
                await pilot.pause(0.1)
                if list(app.query(TurnFooter)):
                    break
            await pilot.pause(0.1)
            lanes = {lane.lane_id: lane for lane in app.query(LaneCard)}
            assert lanes["builder"].depth == 0
            assert lanes["verifier"].depth == 1
            assert len(lanes["verifier"]._indent_pad()) > len(lanes["builder"]._indent_pad())

            assert len(list(app.query(CodeBlockCard))) == 1
            assert len(list(app.query(DiffCard))) == 1

            footer = list(app.query(TurnFooter))[0]
            meta_text = str(footer.query_one(".neo-footer-meta").render())
            assert "files" not in meta_text.lower()
            assert "passed" not in meta_text.lower()

    asyncio.run(_run())


def test_onboarding_api_error_retry_and_local_fast_path():
    """Both API (including error/retry) and Local fast-path onboarding flows work end-to-end."""
    async def _run():
        # API path with simulated 'bad' key error -> edit -> retry -> theme -> finish
        app_api = NeoV3App(skip_onboarding=False)
        async with app_api.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            assert isinstance(app_api.screen, OnboardingScreen)
            await pilot.press("enter")
            await pilot.pause(0.1)
            # Pick OpenRouter (default highlighted)
            await pilot.press("enter")
            await pilot.pause(0.1)
            app_api.screen.query_one("#onb-key-input").value = "sk-or-bad-key"
            await pilot.click("#onb-run-check")
            for _ in range(25):
                await pilot.pause(0.1)
                if app_api.screen._step == "error":
                    break
            assert app_api.screen._step == "error"
            # Choose Edit API key
            await pilot.press("enter")
            await pilot.pause(0.1)
            app_api.screen.query_one("#onb-key-input").value = "sk-or-good-key"
            await pilot.click("#onb-run-check")
            for _ in range(25):
                await pilot.pause(0.1)
                if app_api.screen._proof_step >= 3:
                    break
            await pilot.click("#onb-next-theme")
            await pilot.pause(0.1)
            await pilot.click("#onb-finish")
            await pilot.pause(0.1)
            assert not isinstance(app_api.screen, OnboardingScreen)

        # Local fast path (Ollama auto-detect)
        app_loc = NeoV3App(skip_onboarding=False)
        async with app_loc.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            await pilot.press("right")
            await pilot.press("enter")
            await pilot.pause(0.1)
            # Pick Ollama (default highlighted)
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert app_loc.screen.focused is not None and app_loc.screen.focused.id == "onb-local-models", (app_loc.screen._step, app_loc.screen._provider["id"], app_loc.screen.focused)
            # Pick first served model
            await pilot.press("enter")
            for _ in range(25):
                await pilot.pause(0.1)
                if app_loc.screen._proof_step >= 3:
                    break
            assert app_loc.screen._step == "check"
            assert app_loc.screen._proof_step >= 3
            await pilot.pause(0.1)
            await pilot.click("#onb-next-theme")
            await pilot.pause(0.1)
            await pilot.click("#onb-finish")
            await pilot.pause(0.1)
            assert not isinstance(app_loc.screen, OnboardingScreen)

    asyncio.run(_run())
