"""Unit tests for the band arithmetic behind the Neo V7 transcript window.

``window.py`` is pure functions over plain data, so these run without Textual and pin
the thresholds, the straddling-turn margins, and the contiguity invariant the app
relies on.
"""

from hotfix_coder.neo_v7.window import (
    band_is_contiguous,
    built_margins,
    next_action,
    turn_offsets,
)

import unittest


class NeoV7WindowMathTests(unittest.TestCase):
    """Band arithmetic for the Neo V7 transcript window."""

    def test_turn_offsets_start_at_the_top_spacer(self):
        """The band starts after the released turns above it and each turn follows the last."""
        assert turn_offsets([4, 5, 6], {4: 10, 5: 4, 6: 7}, 100) == {4: (100, 110), 5: (110, 114), 6: (114, 121)}

    def test_built_margins_count_only_the_outside_of_a_straddling_turn(self):
        """A tall turn half in view contributes only its outside part to the margin."""
        offsets = {1: (0, 40), 2: (40, 60)}
        above, below = built_margins(offsets, scroll_y=30, viewport_height=20)
        assert above == 30
        assert below == 10

    def test_built_margins_ignore_turns_fully_off_screen(self):
        """A turn entirely outside the viewport counts whole, on its own side."""
        offsets = {1: (0, 10), 2: (10, 20), 3: (20, 30)}
        above, below = built_margins(offsets, scroll_y=20, viewport_height=5)
        assert (above, below) == (20, 5)

    def test_next_action_builds_before_it_releases(self):
        """A thin margin toward the reader wins over a fat margin behind."""
        assert next_action(5, 500, 100) == "restore_above"
        assert next_action(500, 5, 100) == "restore_below"

    def test_next_action_releases_only_past_one_and_a_half_buffers(self):
        """Between half and one and a half buffers the band is already right."""
        assert next_action(60, 60, 100) == "settle"
        assert next_action(151, 60, 100, release_above_height=10) == "release_above"
        assert next_action(60, 151, 100, release_below_height=10) == "release_below"

    def test_next_action_refuses_a_release_that_would_leave_too_little(self):
        """A release that drops its side under half a buffer is skipped, so the band settles."""
        assert next_action(151, 60, 100, release_above_height=120) == "settle"

    def test_next_action_respects_what_the_band_can_do(self):
        """With nothing left to restore at an end, the other end is chosen instead."""
        assert next_action(5, 5, 100, can_restore_above=False) == "restore_below"
        assert next_action(5, 5, 100, can_restore_above=False, can_restore_below=False) == "settle"

    def test_band_is_contiguous(self):
        """The band is one unbroken run; a gap would leave a spacer inside it."""
        assert band_is_contiguous([3, 4, 5])
        assert band_is_contiguous([])
        assert band_is_contiguous([7])
        assert not band_is_contiguous([3, 5])
        assert not band_is_contiguous([5, 4])


if __name__ == "__main__":
    unittest.main()
