from settings import SESSION_TIMEOUT_MINUTES as LIMIT


def warning_text(idle_minutes):
    """Return the banner shown before the session ends."""
    left = LIMIT - idle_minutes
    return "You will be signed out in %d minutes." % left
