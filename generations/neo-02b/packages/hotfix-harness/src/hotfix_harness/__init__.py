"""Hotfix harness, NEO family (`hotfix-harness`): an elemental coding agent kernel on ThoughtFlow.

The kernel lives in ``hotfix_harness.neo``. Everything else in this package is
the adopted Hotfix shell (configuration, model construction, the conversation
engine, credentials, generations) that lets the Coder TUI, the headless CLI,
and SAGE drive the kernel unchanged. ``ADOPTED.md`` in the package root lists
where each adopted module came from.
"""

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.conversation import SessionEngine
from hotfix_harness.session_factory import build_session

# The generation badge a person sees and the agent quotes back. ``HARNESS_ID``
# is the slug used in configuration, telemetry, and eval adapters; it is the
# lowercase form of ``HARNESS_GENERATION`` by convention.
__version__ = "0.1.0"
HARNESS_GENERATION = "NEO-02B"
HARNESS_ID = "neo-02b"
__all__ = [
    "__version__",
    "HARNESS_GENERATION",
    "HARNESS_ID",
    "DEFAULT_CONFIG",
    "load_config",
    "SessionEngine",
    "build_session",
]
