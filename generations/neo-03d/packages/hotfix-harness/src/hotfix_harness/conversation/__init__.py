"""V4b conversation layer: the harness owns the conversation (see ``README.md``).

- ``turns``: profiles, modes, control records, visible transcript, conversation brief.
- ``store``: durable session records under ``<HOTFIX_HOME>/sessions/``.
- ``engine``: ``SessionEngine``, the one object the REPL, TUI, and RPC server drive.
- ``terminal``: the plain REPL renderer over the engine.
"""

from hotfix_harness.conversation.modes import (
    LANGUAGE_NAMES,
    LEGACY_MODES,
    MODE_SPECS,
    canonical_mode,
    get_mode_spec,
    public_mode_catalog,
    render_language_line,
    render_mode_notice,
)
from hotfix_harness.conversation.turns import INTERACTIVE_CONFIG, MODES, PROFILES
from hotfix_harness.conversation.engine import SessionEngine

__all__ = [
    "INTERACTIVE_CONFIG",
    "LANGUAGE_NAMES",
    "LEGACY_MODES",
    "MODES",
    "MODE_SPECS",
    "PROFILES",
    "SessionEngine",
    "canonical_mode",
    "get_mode_spec",
    "public_mode_catalog",
    "render_language_line",
    "render_mode_notice",
]
