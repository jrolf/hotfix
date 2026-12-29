"""Errors raised by Lantern commands and storage.

Each error is a plain Exception subclass so a caller can catch one kind
without catching every failure. The CLI turns these into a short message
and a non-zero exit.
"""


class LanternError(Exception):
    """Base error for Lantern."""


class TaskNotFound(LanternError):
    """Raised when a task id is not in the store."""


class InvalidTask(LanternError):
    """Raised when a task field is missing or out of range."""


class StoreError(LanternError):
    """Raised when the task file cannot be read or written."""


class ConfigError(LanternError):
    """Raised when a config value is missing or the wrong type."""
