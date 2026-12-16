from settings import SESSION_TIMEOUT_MINUTES


def token_lifetime_seconds():
    """Return how long an API token stays valid."""
    return SESSION_TIMEOUT_MINUTES * 60
