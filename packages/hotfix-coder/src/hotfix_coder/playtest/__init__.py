"""Playtest driver for the Hotfix Coder TUI.

A playtest is a closed world, a simulated person, and a written debrief. The
debrief answers how the session could have been better, faster, and clearer.
Durations and probe output stay inside those sentences.

The package is imported by the ``python -m hotfix_coder.playtest`` CLI and by
the tests. ``run_scenario`` and ``run_batch`` are the two entry points.
"""

from hotfix_coder.playtest.session import run_batch, run_scenario

__all__ = ["run_batch", "run_scenario"]
