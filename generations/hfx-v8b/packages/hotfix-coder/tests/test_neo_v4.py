"""Automated tests for the ``hotfix neo-v4`` prototype."""

import asyncio
import re
import sys

from hotfix_coder.neo_v4.app import NeoV4App
from hotfix_coder.neo_v4.kit import (
    LogsModal,
    NeoComposer,
    OptionPickerModal,
    SettingsModal,
    ShortcutsModal,
    TablePickerModal,
)
from hotfix_coder.neo_v4.onboarding import OnboardingScreen
from hotfix_coder.neo_v4.tokens import (
    GLYPHS,
    HOTFIX_URL,
    LINKEDIN_URL,
    MAX_STAGE_WIDTH,
    PALETTES,
    is_newline_key,
)
from hotfix_coder.neo_v4.transcript import (
    CodeBlockCard,
    DiffCard,
    LaneCard,
    TurnFooter,
    UserMessage,
)


def test_topbar_clock_order_aligned_dock_and_inline_credit():
    """Verify centered HH:MM:SS clock, right button order, aligned dock, and inline Session + credit."""
    opened = []

    async def _run():
        app = NeoV4App(skip_onboarding=True)
        app.open_url = lambda url: opened.append(url)
        async with app.run_test(size=(160, 44)) as pilot:
            await pilot.pause(0.1)
            assert MAX_STAGE_WIDTH == 140
            assert GLYPHS["bolt"] == "\u21af"

            clk = app.query_one("#neo-header-clock")
            assert re.match(r"^\d{2}:\d{2}:\d{2}$", str(clk.render()))

            sc_btn = app.query_one("#neo-shortcuts-btn")
            copy_btn = app.query_one("#neo-copy-chat-btn")
            logs_btn = app.query_one("#neo-logs-btn")
            set_btn = app.query_one("#neo-settings-btn")
            assert sc_btn.region.x < copy_btn.region.x < logs_btn.region.x < set_btn.region.x

            await pilot.click("#neo-brand")
            assert opened[-1] == HOTFIX_URL

            dock = app.query_one("#neo-dock")
            assert dock.parent.id == "neo-stage-wrap"

            session_lbl = app.query_one("#neo-session-cost")
            assert "Session: $0.0000" in str(session_lbl.render())

            credit_lbl = app.query_one("#neo-credit-link")
            assert "Made with " in str(credit_lbl.render())
            assert " by James Rolfsen" in str(credit_lbl.render())
            await pilot.click("#neo-credit-link")
            assert opened[-1] == LINKEDIN_URL

        app_narrow = NeoV4App(skip_onboarding=True)
        async with app_narrow.run_test(size=(96, 36)) as pilot:
            await pilot.pause(0.1)
            assert app_narrow.screen.has_class("hide-credit")

    asyncio.run(_run())


def test_composer_shift_enter_newline_and_submit():
    """Shift+Enter, Alt+Enter, Ctrl+J, and backslash+Enter insert newlines; plain Enter submits."""
    assert is_newline_key("shift+enter")
    assert is_newline_key("shift+\r")
    assert is_newline_key("alt+enter")
    assert is_newline_key("ctrl+j")
    assert not is_newline_key("enter")

    async def _run():
        app = NeoV4App(skip_onboarding=True, speed=10.0)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            comp = app.query_one("#neo-composer", NeoComposer)
            comp.focus()
            comp.insert("Paragraph one.")
            await pilot.press("shift+enter")
            await pilot.press("shift+enter")
            comp.insert("Paragraph two.")
            await pilot.pause(0.05)

            assert "\n\n" in comp.text
            assert not list(app.query(UserMessage))

            await pilot.press("enter")
            await pilot.pause(0.2)
            msgs = list(app.query(UserMessage))
            assert len(msgs) == 1
            assert "Paragraph one." in msgs[0]._text
            assert "Paragraph two." in msgs[0]._text

    asyncio.run(_run())


def test_selection_bar_quote_and_clear():
    """Elevated selection bar quotes into composer via button or Ctrl+G and clears cleanly."""
    async def _run():
        app = NeoV4App(skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)
            wrap = app.query_one("#neo-selection-wrap")
            assert not wrap.has_class("shown")

            app.show_selection_bar("line one\nline two")
            await pilot.pause(0.05)
            assert wrap.has_class("shown")
            assert "Selected 17 chars" in str(app.query_one("#neo-selection-text").render())

            await pilot.press("ctrl+g")
            await pilot.pause(0.05)
            assert not wrap.has_class("shown")
            comp = app.query_one("#neo-composer", NeoComposer)
            assert "> line one" in comp.text
            assert "> line two" in comp.text

    asyncio.run(_run())


def test_transcript_labels_4dec_cost_and_enriched_rail():
    """Verify Copy Msg, Copy Snippet, 4-decimal TurnFooter without session cost, and rail diagnostics."""
    async def _run():
        app = NeoV4App(skip_onboarding=True, speed=10.0, start_scenario="retry")
        async with app.run_test(size=(144, 42)) as pilot:
            for _ in range(50):
                await pilot.pause(0.1)
                if list(app.query(TurnFooter)):
                    break
            await pilot.pause(0.1)

            copy_msgs = [str(b.label) for b in app.query(".neo-copy-msg")]
            assert copy_msgs and copy_msgs[0] == "Copy Msg"

            copy_snips = [str(b.label) for b in app.query(".neo-code-copy")]
            assert copy_snips and copy_snips[0] == "Copy Snippet"

            footer = list(app.query(TurnFooter))[0]
            meta_text = str(footer.query_one(".neo-footer-meta").render())
            assert "$0.0310" in meta_text
            assert "/ $" not in meta_text

            assert "headroom" in str(app.query_one("#rail-context-free").render())
            assert "Ready" in str(app.query_one("#rail-diag-status").render())
            assert "Avg/turn:" in str(app.query_one("#rail-cost-avg").render())

    asyncio.run(_run())


def test_seven_themes_shortcuts_and_model_add_connection():
    """Verify 7 curated themes, expanded ShortcutsModal, and + Add New Model Connection."""
    assert len(PALETTES) == 7
    for key in ("crimson", "slate-neon", "arcade", "emerald", "cobalt", "rosewood", "nordic"):
        assert key in PALETTES

    async def _run():
        app = NeoV4App(skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.1)

            await pilot.press("ctrl+k")
            await pilot.pause(0.1)
            assert isinstance(app.screen, ShortcutsModal)
            await pilot.press("escape")
            await pilot.pause(0.1)

            await pilot.press("ctrl+p")
            await pilot.pause(0.1)
            assert isinstance(app.screen, TablePickerModal)
            add_btn = app.screen.query_one("#tbl-add")
            assert "Add New Model Connection" in str(add_btn.label)
            await pilot.click("#tbl-add")
            await pilot.pause(0.15)
            assert isinstance(app.screen, OnboardingScreen)
            await pilot.press("escape")
            await pilot.pause(0.1)

    asyncio.run(_run())


def test_isolation_from_harness_and_interface():
    """Neo V4 must never import hotfix_harness or hotfix_coder.interface."""
    for mod in list(sys.modules):
        if mod.startswith("hotfix_coder.neo_v4"):
            del sys.modules[mod]
    had_harness = "hotfix_harness" in sys.modules
    had_iface = "hotfix_coder.interface" in sys.modules

    import hotfix_coder.neo_v4  # noqa: F401

    if not had_harness:
        assert "hotfix_harness" not in sys.modules
    if not had_iface:
        assert "hotfix_coder.interface" not in sys.modules
