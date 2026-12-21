"""Band arithmetic for the Neo V7 transcript window.

The transcript window keeps one contiguous run of turns built around the reader and
releases the rest. Two spacer widgets hold the exact height of the released turns, one
above the band and one below, so the scrollbar still covers the whole conversation and
the reader never notices a release or a restore.

Everything here is a pure function over plain data - a list of turn ids, a dict of
recorded heights, and the current scroll position. That keeps the hard part (which
turns to keep, and how far each margin reaches) unit-testable without Textual, and it
keeps ``app.py`` to scheduling and widget toggling.

Coordinates are "transcript lines": the top of the top spacer is 0, the band starts at
``top_height``, and the tail spacer sits after the band.
"""


def turn_offsets(turns, heights, top_height):
    """Return ``{turn_id: (start, end)}`` for the built band in transcript lines.

    ``turns`` is the band in order, ``heights`` is the recorded or measured height of
    each one, and ``top_height`` is the height of the spacer above the band.

    Example::

        >>> turn_offsets([1, 2], {1: 10, 2: 4}, 100)
        {1: (100, 110), 2: (110, 114)}
    """
    offsets = {}
    cursor = int(top_height)
    for turn in turns:
        height = int(heights.get(turn, 0))
        offsets[turn] = (cursor, cursor + height)
        cursor += height
    return offsets


def built_margins(offsets, scroll_y, viewport_height):
    """Return ``(above, below)``: built lines above the visible rows and below them.

    A turn that straddles an edge contributes only its outside part, so a tall turn
    half in view reads as a small margin rather than a full one. That is what makes
    "restore until the margin is comfortable" converge instead of oscillating.

    Example::

        >>> built_margins({1: (0, 10), 2: (10, 20)}, scroll_y=12, viewport_height=4)
        (12, 4)
    """
    above = 0
    below = 0
    visible_top = int(scroll_y)
    visible_bottom = int(scroll_y) + int(viewport_height)
    for start, end in offsets.values():
        if end <= visible_top:
            above += end - start
        elif start >= visible_bottom:
            below += end - start
        else:
            above += max(0, visible_top - start)
            below += max(0, end - visible_bottom)
    return above, below


def next_action(above, below, buffer, release_above_height=0, release_below_height=0,
                can_restore_above=True, can_restore_below=True,
                can_release_above=True, can_release_below=True):
    """Decide one band step from the two margins.

    Build toward the reader first (a gap must never appear), then release what is far
    behind or far ahead. ``buffer`` is the configured band size in lines; the spec's
    thresholds are half the buffer for building and one and a half buffers for
    releasing, which leaves a settled band between one half and one and a half.

    ``release_above_height`` and ``release_below_height`` are the heights of the turn
    that a release would take away. A release is refused when it would drop that side
    under half a buffer, because the next step would immediately restore the same
    turn and the band would oscillate forever. That floor is what makes a small buffer
    settle instead of flickering.

    Returns one of ``restore_above``, ``restore_below``, ``release_above``,
    ``release_below``, or ``settle``.

    Example::

        >>> next_action(above=5, below=500, buffer=100, can_restore_above=False)
        'restore_below'
    """
    half = float(buffer) / 2.0
    limit = float(buffer) * 1.5
    if above < half and can_restore_above:
        return "restore_above"
    if below < half and can_restore_below:
        return "restore_below"
    if above > limit and can_release_above and (above - int(release_above_height)) >= half:
        return "release_above"
    if below > limit and can_release_below and (below - int(release_below_height)) >= half:
        return "release_below"
    return "settle"


def band_is_contiguous(built_turns):
    """Return True when ``built_turns`` is one unbroken run of increasing ids.

    The band is a single range, so this is the invariant every slice preserves.

    Example::

        >>> band_is_contiguous([3, 4, 5])
        True
        >>> band_is_contiguous([3, 5])
        False
    """
    turns = list(built_turns)
    if not turns:
        return True
    for index in range(1, len(turns)):
        if turns[index] != turns[index - 1] + 1:
            return False
    return True
