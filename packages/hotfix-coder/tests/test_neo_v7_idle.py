"""Idle-cost rules for Neo V7: an unused window must not keep painting.

These are plain unit checks of the policy and of the bridge wake-up. No Textual
app is mounted, per ``docs/TESTING.md``.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from hotfix_coder.neo_v7.app import NeoV7App
from hotfix_coder.neo_v7.bridge import EngineBridge
from hotfix_coder.neo_v7.kit import AMBIENT_AWAKE_SECONDS, HeatLine, ambient_awake
from hotfix_coder.neo_v7.onboarding import OnboardingScreen, WelcomeForge


class _WakeCountingApp:
    """Stand-in app that counts wake-ups and records the UI events it is handed."""

    def __init__(self):
        """Start with no wake-ups and no events."""
        self.wakes = 0
        self.events = []

    def wake_drain(self):
        """Count one request to resume the drain timer."""
        self.wakes += 1

    def _on_ui_event(self, event):
        """Record a delta the bridge emitted."""
        self.events.append(event)


class NeoV7IdleTests(unittest.TestCase):
    """When decorative motion runs, and when the drain timer is woken."""

    def test_running_turn_always_animates(self):
        """Progress stays visible even unfocused and long after the last input."""
        self.assertTrue(ambient_awake(True, False, 10000.0))

    def test_resting_needs_focus_and_recent_input(self):
        """At rest, losing focus or walking away stops the motion."""
        self.assertTrue(ambient_awake(False, True, 0.0))
        self.assertFalse(ambient_awake(False, False, 0.0))
        self.assertFalse(ambient_awake(False, True, AMBIENT_AWAKE_SECONDS))

    def test_resting_ticks_paint_nothing(self):
        """Every decorative tick returns before painting while the app is resting.

        The tick functions are called on plain stand-ins, so no app is mounted.
        """
        resting = SimpleNamespace(ambient_awake_now=False)
        paint = mock.Mock()
        widget = SimpleNamespace(
            app=resting,
            is_attached=True,
            is_mounted=True,
            query=paint,
            _state="idle",
            _motion="full",
            _step="welcome",
            _phase=0.0,
            _ember_phase=0.0,
            _paint=paint,
            _paint_splash=paint,
            _paint_wordmark=paint,
        )
        HeatLine._advance_idle(widget)
        WelcomeForge._tick_ember(widget)
        OnboardingScreen._tick_ember(widget)
        widget._step = "language"
        OnboardingScreen._advance_greeting(widget)
        paint.assert_not_called()
        self.assertEqual((widget._phase, widget._ember_phase), (0.0, 0.0))

    def test_header_clock_waits_only_when_resting_under_a_dialog(self):
        """The clock keeps ticking on the main screen and under a dialog in use."""
        for awake, screens, paints in ((False, 2, 0), (False, 1, 1), (True, 2, 1)):
            app = SimpleNamespace(
                is_running=True,
                ambient_awake_now=awake,
                _screen_stack=[None] * screens,
                _clock_flash_until=0.0,
                _boot_ts=0.0,
                _state={},
                _paint_header_identity=mock.Mock(),
            )
            NeoV7App._tick_clock(app)
            self.assertEqual(app._paint_header_identity.call_count, paints)

    def test_bridge_wakes_once_per_buffered_batch(self):
        """A burst of tokens costs one wake-up, and an empty drain reports False."""
        app = _WakeCountingApp()
        bridge = EngineBridge(None, app)
        self.assertFalse(bridge.drain())

        delta = {"type": "message_update", "hop": 0, "delta": "a"}
        bridge._on_engine_event(delta)
        bridge._on_engine_event(delta)
        self.assertEqual(app.wakes, 1)

        self.assertTrue(bridge.drain())
        self.assertEqual(app.events, [{"type": "prose_delta", "delta": "aa"}])

        bridge._on_engine_event(delta)
        self.assertEqual(app.wakes, 2)


if __name__ == "__main__":
    unittest.main()
