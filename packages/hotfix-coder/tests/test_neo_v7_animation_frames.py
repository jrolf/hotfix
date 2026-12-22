"""Golden frames for Neo V7's ambient animations (WP-00).

Pure animation functions are sampled on a fixed time grid and compared with a stored
JSON file, so later work (clock hygiene, windowing) cannot silently change what an
animation draws.  Regenerate one section deliberately with ``HFX_REGEN_FRAMES=1``.

This file is a named remaining exception in docs/TESTING.md. The check is cheap and
stays in the default battery as a ``unittest.TestCase`` method so the official runner
collects it.
"""

import json
import os
import unittest
from pathlib import Path

from hotfix_coder.neo_v7.kit import pulse_colors
from hotfix_coder.neo_v7.tokens import PALETTES

GOLDEN = Path(__file__).with_name("neo_v7_animation_frames.json")


def sample_frames():
    """Return the current frames as ``{section: data}``."""
    pulse = {}
    for name in sorted(PALETTES):
        for motion in ("full", "subtle", "off"):
            key = "%s/%s" % (name, motion)
            pulse[key] = [pulse_colors(10, tick * 0.25, name, motion) for tick in range(0, 41)]
    return {"pulse": pulse}


class NeoV7AnimationFrameTests(unittest.TestCase):
    def test_animation_frames_match_golden(self):
        frames = sample_frames()
        if os.environ.get("HFX_REGEN_FRAMES") or not GOLDEN.exists():
            GOLDEN.write_text(json.dumps(frames, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(json.dumps(frames)), golden)


if __name__ == "__main__":
    unittest.main()
