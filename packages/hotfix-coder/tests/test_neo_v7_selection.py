"""Regression tests for stray highlighted text in Neo V7 (WP-01).

Three causes were reproduced: text fields selecting their content on focus, a highlight
surviving a page change on a reused widget, and a screen left armed by a press whose
release never arrived.  After every transition nothing may be highlighted anywhere.
"""

import asyncio

from textual.widgets import Input

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.kit import CredentialEditModal

from test_neo_v7 import FakeEngine


def assert_clean(app):
    """Every screen: no selections, not armed, no field with selected text."""
    for screen in app.screen_stack:
        assert screen.selections == {}, type(screen).__name__
        assert not screen._selecting, type(screen).__name__
        for field in screen.query(Input):
            assert field.selection.start == field.selection.end, field.id


def first_run_app():
    eng = FakeEngine()
    eng.session.config["language"] = None
    eng.session.model = ""
    app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=False, save_settings=lambda d: None)
    app._needs_onboarding = lambda: True
    return app


def test_credential_modal_opens_with_nothing_highlighted(monkeypatch, tmp_path):
    monkeypatch.setenv("HOTFIX_HOME", str(tmp_path))

    async def run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.1)
            app.push_screen(CredentialEditModal(motion="off"))
            await pilot.pause(0.2)
            assert_clean(app)
            await pilot.press("shift+tab")
            await pilot.pause(0.1)
            assert_clean(app)

    asyncio.run(run())


def test_setup_pages_by_keyboard_leave_nothing_highlighted(monkeypatch, tmp_path):
    monkeypatch.setenv("HOTFIX_HOME", str(tmp_path))

    async def run():
        app = first_run_app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.2)
            for _ in range(3):
                await pilot.press("enter")
                await pilot.pause(0.15)
                assert_clean(app)
            await pilot.press("right", "enter")
            await pilot.pause(0.3)
            await pilot.press("tab")
            await pilot.pause(0.1)
            assert_clean(app)

    asyncio.run(run())


def test_setup_title_jitter_click_then_page_change(monkeypatch, tmp_path):
    monkeypatch.setenv("HOTFIX_HOME", str(tmp_path))

    async def run():
        app = first_run_app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.2)
            await pilot.click("#onb-get-started")
            await pilot.pause(0.1)
            await pilot.click("#onb-lang-continue")
            await pilot.pause(0.1)
            title = app.screen.query_one("#onb-title")
            region = title.region
            x, y = region.x + 2, region.y
            await pilot.mouse_down(offset=(x, y))
            await pilot.hover(offset=(x + 1, y))
            await pilot.mouse_up(offset=(x + 1, y))
            await pilot.pause(0.1)
            assert_clean(app)
            await pilot.press("enter")
            await pilot.pause(0.15)
            assert_clean(app)

    asyncio.run(run())


def test_press_without_release_does_not_arm_the_welcome_screen(monkeypatch, tmp_path):
    monkeypatch.setenv("HOTFIX_HOME", str(tmp_path))

    async def run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.2)
            await pilot.mouse_down(offset=(60, 14))
            await pilot.pause(0.05)
            await pilot.press("ctrl+s")
            await pilot.pause(0.2)
            await pilot.press("escape")
            await pilot.pause(0.2)
            await pilot.hover(offset=(90, 30))
            await pilot.pause(0.1)
            assert_clean(app)

    asyncio.run(run())


def test_release_delivered_to_a_popup_does_not_arm_the_screen(monkeypatch, tmp_path):
    monkeypatch.setenv("HOTFIX_HOME", str(tmp_path))

    async def run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.2)
            await pilot.mouse_down(offset=(60, 14))
            app.open_settings_modal()
            await pilot.pause(0.2)
            await pilot.mouse_up(offset=(60, 14))
            await pilot.press("escape")
            await pilot.pause(0.2)
            await pilot.hover(offset=(100, 30))
            await pilot.pause(0.1)
            assert_clean(app)

    asyncio.run(run())


def test_reply_text_can_still_be_selected_and_quoted(monkeypatch, tmp_path):
    monkeypatch.setenv("HOTFIX_HOME", str(tmp_path))

    async def run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.2)
            app._on_ui_event({"type": "user_message", "text": "Hi", "stamp": "12:00:00.00"})
            app._on_ui_event({"type": "prose_delta", "delta": "The runner retries three times."})
            app._on_ui_event({"type": "turn_end", "status": "Done", "duration": 1, "turn_cost": 0.0, "trace_id": "", "ok": True})
            app._flush_stream_queues()
            await pilot.pause(0.3)
            from hotfix_coder.neo_v7.markdown import NeoMarkdown

            md = list(app.query(NeoMarkdown))[0]
            app.screen._select_all_in_widget(md)
            await pilot.pause(0.1)
            assert app.screen.selections, "content selection must survive the filter"
            app._refresh_selection_bar()
            assert "retries" in app._selected_text

    asyncio.run(run())


def test_chrome_selection_is_dropped_and_logged(monkeypatch, tmp_path):
    monkeypatch.setenv("HOTFIX_HOME", str(tmp_path))

    async def run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(144, 42)) as pilot:
            await pilot.pause(0.2)
            brand = app.query("#neo-brand").first() if list(app.query("#neo-brand")) else app.query("Static").first()
            app.screen._select_all_in_widget(brand)
            await pilot.pause(0.1)
            assert app.screen.selections == {}
            assert any(entry["kind"] == "selection" for entry in app._logs)

    asyncio.run(run())
