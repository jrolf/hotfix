"""NEO kernel: one agent loop, a job table, a notice queue, and a status render.

Nothing in this package imports another ``hotfix_harness`` module; the shell
around it (``session_factory``) injects model construction, pricing,
redaction, and mode cards. ``tests/test_neo_boundary.py`` enforces that.
"""

from hotfix_harness.neo.session import NeoSession

__all__ = ["NeoSession"]
