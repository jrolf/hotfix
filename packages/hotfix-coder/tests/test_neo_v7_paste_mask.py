"""NeoComposer masks pasted text through the engine before it lands in the box."""

import asyncio

from textual import events
from textual.app import App

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.kit import NeoComposer
from tests.test_neo_v7 import FakeEngine, _isolate_home

FAKE_KEY = "ghp_" + "Fake0Key" * 4 + "0000"


class _Host(App):
    def compose(self):
        yield NeoComposer("", id="c")


def test_paste_is_masked_by_mask_fn():
    async def _run():
        app = _Host()
        async with app.run_test(size=(80, 20)) as pilot:
            comp = app.query_one("#c", NeoComposer)
            comp.mask_fn = lambda text: text.replace(FAKE_KEY, "hfx-secret-ABCD")
            comp.focus()
            app.post_message(events.Paste("token " + FAKE_KEY))
            await pilot.pause(0.1)
            assert comp.text == "token hfx-secret-ABCD"

    asyncio.run(_run())


def test_paste_without_mask_fn_is_unchanged():
    async def _run():
        app = _Host()
        async with app.run_test(size=(80, 20)) as pilot:
            comp = app.query_one("#c", NeoComposer)
            comp.focus()
            app.post_message(events.Paste("plain text"))
            await pilot.pause(0.1)
            assert comp.text == "plain text"

    asyncio.run(_run())


def test_app_wires_engine_mask_secrets_to_composer(monkeypatch, tmp_path):
    _isolate_home(monkeypatch, tmp_path)

    async def _run():
        eng = FakeEngine()
        eng.mask_secrets = lambda text: text.replace(FAKE_KEY, "hfx-secret-ABCD")
        app = NeoV7App(engine=eng, settings={"motion": "off"}, skip_onboarding=True, save_settings=lambda data: None)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause(0.1)
            comp = app.query_one("#neo-composer", NeoComposer)
            app.post_message(events.Paste(FAKE_KEY))
            await pilot.pause(0.1)
            assert FAKE_KEY not in comp.text
            assert comp.text == "hfx-secret-ABCD"

    asyncio.run(_run())
