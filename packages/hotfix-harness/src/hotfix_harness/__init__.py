"""Hotfix harness (`hotfix-harness`): multi-agent coding orchestration on ThoughtFlow."""

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.conversation import SessionEngine
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.session_factory import build_session

__version__ = "0.5.0a0"
__all__ = [
    "__version__",
    "DEFAULT_CONFIG",
    "load_config",
    "StrategistSession",
    "SessionEngine",
    "build_session",
]
