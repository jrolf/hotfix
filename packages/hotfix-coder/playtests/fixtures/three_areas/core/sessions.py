import settings


def is_expired(idle_minutes):
    """Return True when a session has been idle too long."""
    return idle_minutes >= settings.SESSION_TIMEOUT_MINUTES
