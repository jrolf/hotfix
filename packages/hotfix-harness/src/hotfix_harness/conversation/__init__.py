"""V4b conversation layer: the harness owns the conversation (see ``README.md``).

- ``turns``: profiles, modes, control records, visible transcript, conversation brief.
- ``store``: durable session records under ``<HOTFIX_HOME>/sessions/``.
- ``engine``: ``SessionEngine``, the one object the REPL, TUI, and RPC server drive.
- ``terminal``: the plain REPL renderer over the engine.
"""

from hotfix_harness.conversation.turns import INTERACTIVE_CONFIG, MODES, PROFILES
from hotfix_harness.conversation.engine import SessionEngine

__all__ = ["INTERACTIVE_CONFIG", "MODES", "PROFILES", "SessionEngine"]
