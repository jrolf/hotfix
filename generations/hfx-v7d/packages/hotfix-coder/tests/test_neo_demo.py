"""Pilot and isolation tests for the standalone ``hotfix neo-demo`` prototype."""

import asyncio
import os
import subprocess
import sys

from hotfix_coder.neo.app import NeoDemoApp, main as neo_main
from hotfix_coder.neo.kit import DesignLabPopover, NeoPopover
from hotfix_coder.neo.onboarding import EmptyState, OnboardingScreen
from hotfix_coder.neo.transcript import DiffCard, QuestionCard, TurnReceipt, UserMessage


def _run(coro):
    """Run an async pilot coroutine cleanly."""
    return asyncio.run(coro)


async def _wait_idle(pilot, app, max_steps=80):
    """Pause in short increments until the canned replayer finishes."""
    for _ in range(max_steps):
        await pilot.pause(0.05)
        if not app._demo["running"]:
            return


def test_mounts_in_all_palettes_and_responsive_widths():
    """NeoDemoApp mounts cleanly in all three palettes and hides the rail at 90 columns."""
    async def _go():
        for pal in ("ember", "slate-neon", "arcade"):
            app = NeoDemoApp(skip_onboarding=True, palette=pal, speed=50.0, variants={"motion": "off"})
            async with app.run_test(size=(150, 44)) as pilot:
                await pilot.pause(0.05)
                assert app.theme == "neo-" + pal
                assert not app.screen.has_class("narrow")
        narrow = NeoDemoApp(skip_onboarding=True, speed=50.0, variants={"motion": "off"})
        async with narrow.run_test(size=(90, 34)) as pilot:
            await pilot.pause(0.05)
            assert narrow.screen.has_class("narrow")

    _run(_go())


def test_click_only_onboarding_and_first_turn():
    """A click-only user can complete onboarding, pick a starter, send, and get a receipt."""
    async def _go():
        app = NeoDemoApp(skip_onboarding=False, speed=60.0, variants={"motion": "off"})
        async with app.run_test(size=(150, 44)) as pilot:
            await pilot.pause(0.05)
            assert isinstance(app.screen, OnboardingScreen)
            await pilot.click("#onb-or-signin")
            for _ in range(20):
                await pilot.pause(0.05)
                if not app.screen.query_one("#onb-continue").disabled:
                    break
            await pilot.click("#onb-continue")
            await pilot.pause(0.05)
            await pilot.click("#onb-sw-ember")
            await pilot.click("#onb-finish")
            await pilot.pause(0.05)
            assert len(app.query(EmptyState)) == 1

            await pilot.click("#starter-bug")
            await pilot.click("#neo-primary-btn")
            await _wait_idle(pilot, app)

            assert len(app.query(TurnReceipt)) == 1
            assert len(app.query(DiffCard)) == 1
            assert len(app._demo["changes"]) == 2
            assert len(app.query(".rail-file-row")) == 2

    _run(_go())


def test_stop_halts_replay_and_preserves_work():
    """Clicking Stop mid-turn ends replay and emits a Stopped receipt."""
    async def _go():
        app = NeoDemoApp(skip_onboarding=True, speed=5.0, variants={"motion": "off"})
        async with app.run_test(size=(150, 44)) as pilot:
            await pilot.click("#neo-primary-btn")
            await pilot.pause(0.25)
            assert app._demo["running"]
            await pilot.click("#neo-primary-btn")
            await pilot.pause(0.1)
            assert not app._demo["running"]
            receipts = list(app.query(TurnReceipt))
            assert len(receipts) == 1
            assert receipts[0]._ok is False

    _run(_go())


def test_send_while_running_steers_without_restarting():
    """Submitting text during a running turn appends a UserMessage without restarting."""
    async def _go():
        app = NeoDemoApp(skip_onboarding=True, speed=4.0, variants={"motion": "off"})
        async with app.run_test(size=(150, 44)) as pilot:
            await pilot.click("#neo-primary-btn")
            await pilot.pause(0.15)
            assert app._demo["running"]
            app.submit_prompt("Also check timeout edge cases")
            await pilot.pause(0.05)
            assert app._demo["running"]
            assert len(app.query(UserMessage)) == 2
            await pilot.click("#neo-primary-btn")

    _run(_go())


def test_dropdown_outside_click_dismiss_and_model_switch():
    """Model dropdown opens, outside click dismisses, and choosing a model updates the rail."""
    async def _go():
        app = NeoDemoApp(skip_onboarding=True, speed=50.0, variants={"motion": "off"})
        async with app.run_test(size=(150, 44)) as pilot:
            await pilot.click("#rail-model-btn")
            await pilot.pause(0.05)
            assert isinstance(app.screen, NeoPopover)
            await pilot.click(offset=(5, 5))
            await pilot.pause(0.05)
            assert not isinstance(app.screen, NeoPopover)

            await pilot.click("#rail-model-btn")
            await pilot.pause(0.05)
            await pilot.click("#neo-pop-2")
            await pilot.pause(0.05)
            assert app._demo["model"] == "Claude Sonnet 5.5"
            assert "Claude Sonnet 5.5" in str(app.query_one("#rail-model-btn").label)

    _run(_go())


def test_undo_turn_and_second_scenario_question():
    """Undo turn clears changes, and scenario 2 pauses on QuestionCard until answered."""
    async def _go():
        app = NeoDemoApp(skip_onboarding=True, speed=60.0, variants={"motion": "off"})
        async with app.run_test(size=(150, 44)) as pilot:
            await pilot.click("#neo-primary-btn")
            await _wait_idle(pilot, app)
            assert len(app._demo["changes"]) == 2
            await pilot.click(".neo-rec-undo")
            await pilot.pause(0.05)
            assert len(app._demo["changes"]) == 0
            assert len(app.query(TurnReceipt)) == 0

            app.submit_prompt("How should unknown flags behave?")
            for _ in range(25):
                await pilot.pause(0.05)
                if len(app.query(QuestionCard)) == 1:
                    break
            assert len(app.query(QuestionCard)) == 1
            await pilot.click("#neo-qopt-2-0")
            await _wait_idle(pilot, app)
            assert len(app.query(TurnReceipt)) == 1

    _run(_go())


def test_all_design_lab_variants_flip_cleanly():
    """Every variant option in the Design Lab can be flipped without error."""
    async def _go():
        app = NeoDemoApp(skip_onboarding=True, speed=50.0, variants={"motion": "off"})
        async with app.run_test(size=(150, 44)) as pilot:
            await pilot.click("#neo-lab-btn")
            await pilot.pause(0.05)
            assert isinstance(app.screen, DesignLabPopover)
            for bid in (
                "#lab-palette-slate-neon",
                "#lab-palette-arcade",
                "#lab-mark-emoji",
                "#lab-nav-bar",
                "#lab-rail-left",
                "#lab-rail-hidden",
                "#lab-density-folded",
                "#lab-density-expanded",
                "#lab-motion-subtle",
                "#lab-controls-strip",
            ):
                await pilot.click(bid)
            await pilot.pause(0.05)
            assert app._variant["palette"] == "arcade"
            assert app._variant["controls"] == "strip"

    _run(_go())


def test_shots_writes_expected_svgs(tmp_path):
    """``neo-demo --shots`` writes all named SVG files into the target directory."""
    out_dir = str(tmp_path / "shots")
    rc = neo_main(["--shots", out_dir])
    assert rc == 0
    expected = {
        "onboarding-connect.svg",
        "onboarding-proof.svg",
        "empty-state.svg",
        "turn-running.svg",
        "turn-finished.svg",
        "turn-finished-slate-neon.svg",
        "turn-finished-arcade.svg",
        "turn-finished-90col.svg",
        "model-menu.svg",
        "main-menu.svg",
        "design-lab.svg",
        "review.svg",
    }
    assert expected.issubset(set(os.listdir(out_dir)))


def test_neo_does_not_import_hotfix_harness():
    """Importing ``hotfix_coder.neo.app`` in a fresh Python process never loads ``hotfix_harness``."""
    pkg_src = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
    env = dict(os.environ)
    env["PYTHONPATH"] = pkg_src
    proc = subprocess.run(
        [sys.executable, "-c", "import sys, hotfix_coder.neo.app; assert 'hotfix_harness' not in sys.modules"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
