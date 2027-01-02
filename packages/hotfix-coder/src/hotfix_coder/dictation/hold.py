"""Detect release of the hold-to-talk chord.

Terminals report key presses, not key releases. On a local macOS session a
CoreGraphics probe reads Control, Command, and Space. On Windows
``GetAsyncKeyState`` reads the same keys. Everywhere else a held key repeats,
and a gap in those repeats means the key came up.

Over SSH the probe is ``None``. Dictation needs a local microphone.
"""

import ctypes
import ctypes.util
import os
import sys


# CoreGraphics modifier masks and the Space virtual key.
CG_CONTROL = 0x40000
CG_COMMAND = 0x100000
CG_SPACE = 49
# Windows virtual-key codes.
VK_SPACE = 0x20
VK_CONTROL = 0x11
VK_LWIN = 0x5B
VK_RWIN = 0x5C

# Seconds without a repeat that count as release, before and after the second event.
HEARTBEAT_FIRST = 0.7
HEARTBEAT_LATER = 0.25


def make_hold_probe(platform=None, environ=None):
    """Return a callable that is True while the chord is held, or ``None``.

    ``platform`` defaults to ``sys.platform``. ``environ`` defaults to
    ``os.environ``. Over SSH the result is ``None``, and the caller refuses
    dictation. On macOS and Windows the callable reads the physical keys.
    Other platforms return ``None`` so the heartbeat is used instead.
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    if environ.get("SSH_CONNECTION"):
        return None
    if platform == "darwin":
        return _macos_probe()
    if platform.startswith("win"):
        return _windows_probe()
    return None


def heartbeat_released(now, started, last_seen, repeats):
    """Return True when the key-repeat heartbeat says the chord is up.

    ``now``, ``started``, and ``last_seen`` are seconds from the same clock.
    ``repeats`` is how many key events have arrived since the hold began,
    counting the first press. Before the second event the gap may be 0.7 s.
    After it, 0.25 s is enough.
    """
    now = float(now)
    last_seen = float(last_seen)
    repeats = int(repeats or 0)
    limit = HEARTBEAT_FIRST
    if repeats >= 2:
        limit = HEARTBEAT_LATER
    return (now - last_seen) >= limit


def _macos_probe():
    """Return a CoreGraphics hold probe, or ``None`` when the library is missing."""
    try:
        lib_path = ctypes.util.find_library("CoreGraphics")
        if not lib_path:
            return None
        lib = ctypes.CDLL(lib_path)
        lib.CGEventSourceFlagsState.restype = ctypes.c_uint64
        lib.CGEventSourceFlagsState.argtypes = [ctypes.c_int32]
        lib.CGEventSourceKeyState.restype = ctypes.c_bool
        lib.CGEventSourceKeyState.argtypes = [ctypes.c_int32, ctypes.c_uint16]
    except Exception:
        return None

    seen_space = {"down": False}

    def probe():
        """Return True while Control or Command is held with Space."""
        try:
            flags = int(lib.CGEventSourceFlagsState(0))
            space = bool(lib.CGEventSourceKeyState(0, CG_SPACE))
        except Exception:
            return False
        modifier = bool(flags & (CG_CONTROL | CG_COMMAND))
        if space:
            seen_space["down"] = True
        if not modifier:
            return False
        if seen_space["down"] and not space:
            return False
        if space:
            return True
        # Some terminals deliver the modifier without a Space key-down we can
        # see. Treat the modifier alone as held until Space was seen down.
        return not seen_space["down"]

    return probe


def _windows_probe():
    """Return a GetAsyncKeyState hold probe, or ``None`` when user32 is missing."""
    try:
        user32 = ctypes.windll.user32
    except Exception:
        return None

    def down(code):
        """Return True when the virtual key is currently down."""
        state = int(user32.GetAsyncKeyState(code))
        return bool(state & 0x8000)

    def probe():
        """Return True while Control or the Windows key is held with Space."""
        space = down(VK_SPACE)
        modifier = down(VK_CONTROL) or down(VK_LWIN) or down(VK_RWIN)
        return bool(space and modifier)

    return probe
