"""WP-04 small interface items: provider rows, equal cards, sidebar memory, mode names, next-step chips."""

import asyncio

from rich.cells import cell_len

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.i18n import language_ids, set_language, t
from hotfix_coder.neo_v7.onboarding import OnboardingScreen
from hotfix_coder.neo_v7.tokens import API_PROVIDERS, DEFAULT_SETTINGS
from hotfix_coder.neo_v7.transcript import NextStepChips
from tests.test_neo_v7 import FakeEngine, _first_run_app, _isolate_home


def test_default_rail_is_hidden():
    """A new install starts with the sidebar closed."""
    assert DEFAULT_SETTINGS["rail"] == "hidden"


def test_provider_list_is_one_line_with_aligned_key_status(monkeypatch, tmp_path):
    """Each named provider is one line; key saved / no key share a column; Custom has no status."""
    _isolate_home(monkeypatch, tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    async def _run():
        app, _eng = _first_run_app()
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause(0.1)
            await pilot.click("#onb-get-started")
            await pilot.pause(0.05)
            await pilot.click("#onb-lang-continue")
            await pilot.pause(0.05)
            await pilot.click("#onb-choose-api")
            await pilot.pause(0.05)
            screen = app.screen
            assert isinstance(screen, OnboardingScreen)
            plist = screen.query_one("#onb-provider-list")
            name_width = max(cell_len(prov["label"]) for prov in API_PROVIDERS)
            status_at = None
            for idx, prov in enumerate(API_PROVIDERS):
                prompt = plist.get_option_at_index(idx).prompt
                plain = prompt.plain if hasattr(prompt, "plain") else str(prompt)
                assert "\n" not in plain
                assert "Recommended" not in plain
                assert plain.startswith(prov["label"])
                if prov["id"] == "custom_api":
                    assert t("key saved") not in plain
                    assert t("no key") not in plain
                    continue
                assert t("no key") in plain
                at = plain.index(t("no key"))
                assert at == name_width + 2
                if status_at is None:
                    status_at = at
                else:
                    assert at == status_at

    asyncio.run(_run())


def test_cloud_and_local_cards_match_in_every_language(monkeypatch, tmp_path):
    """Cloud and Local cards have the same width and height at three sizes in all seven languages."""
    _isolate_home(monkeypatch, tmp_path)

    async def _one(size, lang):
        set_language(lang)
        app, _eng = _first_run_app()
        app._settings["language"] = lang
        async with app.run_test(size=size) as pilot:
            await pilot.pause(0.1)
            await pilot.click("#onb-get-started")
            await pilot.pause(0.05)
            lang_list = app.screen.query_one("#onb-language-list")
            ids = [str(lang_list.get_option_at_index(i).id) for i in range(lang_list.option_count)]
            lang_list.highlighted = ids.index(lang)
            await pilot.pause(0.05)
            await pilot.click("#onb-lang-continue")
            api = local = None
            for _ in range(40):
                await pilot.pause(0.05)
                api = app.screen.query_one("#onb-api-card").region
                local = app.screen.query_one("#onb-local-card").region
                if api.width == local.width and api.height == local.height:
                    break
            assert api.width == local.width, (size, lang, api, local)
            assert api.height == local.height, (size, lang, api, local)
            api_btn = app.screen.query_one("#onb-choose-api").region
            local_btn = app.screen.query_one("#onb-choose-local").region
            assert api_btn.y == local_btn.y, (size, lang, api_btn, local_btn)

    async def _run():
        for size in ((80, 24), (120, 36), (200, 50)):
            for lang in language_ids():
                await _one(size, lang)
        set_language("en")

    asyncio.run(_run())


def test_sidebar_toggle_and_settings_persist_neo_rail():
    """Ctrl+B and Settings write neo_rail; a later launch reads it back."""
    saved = []

    async def _run():
        eng = FakeEngine()
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True, save_settings=saved.append)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            assert app._settings["rail"] == "hidden"
            assert app.screen.has_class("rail-hidden")
            app.action_toggle_rail()
            await pilot.pause(0.05)
            assert app._settings["rail"] == "left"
            assert saved[-1] == {"neo_rail": "left"}
            app.open_settings_modal()
            await pilot.pause(0.05)
            app.screen._on_update("rail", "hidden")
            await pilot.pause(0.05)
            assert saved[-1] == {"neo_rail": "hidden"}

        eng2 = FakeEngine()
        eng2.session.config["neo_rail"] = "left"
        app2 = NeoV7App(engine=eng2, settings={"motion": "off"}, skip_onboarding=True)
        async with app2.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            assert app2._settings["rail"] == "left"
            assert not app2.screen.has_class("rail-hidden")

    asyncio.run(_run())


def test_mode_chip_and_picker_omit_guard_badges():
    """Thinker and Planner show the mode name only; READ ONLY and PLAN ONLY are gone from those labels."""
    from hotfix_coder.neo_v7.kit import TablePickerModal

    async def _run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.05)
            app._set_mode("thinker")
            await pilot.pause(0.05)
            chip = str(app.query_one("#neo-mode-btn").label)
            assert "Thinker" in chip
            assert "READ ONLY" not in chip
            app.open_mode_modal()
            await pilot.pause(0.05)
            assert isinstance(app.screen, TablePickerModal)
            table = app.screen.query_one("#tbl-picker")
            labels = []
            for row_index in range(table.row_count):
                labels.append(str(table.get_row_at(row_index)[0]))
            joined = " ".join(labels)
            assert "READ ONLY" not in joined
            assert "PLAN ONLY" not in joined
            assert "Thinker" in joined
            assert "Planner" in joined

    asyncio.run(_run())


def test_next_step_chips_are_one_per_line_and_click_sends_full_text():
    """Each chip is its own full-width row; a truncated label still sends the original step."""
    long_step = "Show the full call chain from the composer through the engine and back to the transcript footer"
    steps = ["Run the tests", long_step, "Add a docstring"]

    async def _run():
        app = NeoV7App(engine=FakeEngine(), settings={"motion": "off"}, skip_onboarding=True)
        picked = []
        async with app.run_test(size=(60, 30)) as pilot:
            await pilot.pause(0.05)
            chips = NextStepChips(steps, picked.append, turn_id=1)
            await app.query_one("#neo-stage").mount(chips)
            await pilot.pause(0.1)
            buttons = list(chips.query(".neo-next-step"))
            assert len(buttons) == 3
            ys = [btn.region.y for btn in buttons]
            assert ys == sorted(ys)
            assert len(set(ys)) == 3
            widths = [btn.region.width for btn in buttons]
            assert max(widths) - min(widths) <= 1
            visible = str(buttons[1].label)
            assert visible.endswith("...")
            assert long_step not in visible
            buttons[1].press()
            await pilot.pause(0.05)
            assert picked == [long_step]

    asyncio.run(_run())
