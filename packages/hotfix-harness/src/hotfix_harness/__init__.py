"""Hotfix harness (`hotfix-harness`): multi-agent coding orchestration on ThoughtFlow."""

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.conversation import SessionEngine
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.session_factory import build_session

# The generation badge a person sees and the agent quotes back. ``HARNESS_ID``
# is the slug used in configuration, telemetry, and eval adapters; it is the
# lowercase form of ``HARNESS_GENERATION`` by convention. Every other surface
# (Zone 2 identity block, introspect_self, the TUI top bar, ``hotfix --version``)
# reads these names instead of restating a version string of its own.
__version__ = "0.14.0"
HARNESS_GENERATION = "HFX-V7A"
HARNESS_ID = "hfx-v7a"
__all__ = [
    "__version__",
    "HARNESS_GENERATION",
    "HARNESS_ID",
    "DEFAULT_CONFIG",
    "load_config",
    "StrategistSession",
    "SessionEngine",
    "build_session",
]
