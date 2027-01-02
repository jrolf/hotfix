"""Opt-in background server for Hotfix.

This module holds the package version and imports nothing else, so loading
the package cannot pull in the agent loop, a model client, or a user interface.
"""

__version__ = "0.18.6"
