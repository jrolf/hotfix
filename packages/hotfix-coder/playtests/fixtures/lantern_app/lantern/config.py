"""Lantern configuration.

The default store is ``data/sample_tasks.json`` next to the project root.
Environment variable ``LANTERN_STORE`` overrides that path. The reset hour
is the hour after which an evening list is treated as the next day.
"""

import os

from lantern.errors import ConfigError


DEFAULT_RESET_HOUR = 21
DEFAULT_STORE_NAME = os.path.join("data", "sample_tasks.json")


def project_root():
    """Return the fixture root, two levels above this file."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, ".."))


def store_path(override=""):
    """Return the task file path.

    ``override`` wins. Next is ``LANTERN_STORE``. Otherwise the sample file.
    """
    if override:
        return os.path.abspath(override)
    named = os.environ.get("LANTERN_STORE") or ""
    if named:
        return os.path.abspath(named)
    return os.path.join(project_root(), DEFAULT_STORE_NAME)


def reset_hour(value=None):
    """Return the reset hour as an int from 0 to 23."""
    if value is None:
        raw = os.environ.get("LANTERN_RESET_HOUR")
        if raw is None or raw == "":
            return DEFAULT_RESET_HOUR
        value = raw
    try:
        hour = int(value)
    except (TypeError, ValueError):
        raise ConfigError("Reset hour must be a number.")
    if hour < 0 or hour > 23:
        raise ConfigError("Reset hour must be from 0 to 23.")
    return hour


def as_dict():
    """Return the live config as a plain dict."""
    return {
        "store": store_path(),
        "reset_hour": reset_hour(),
    }
