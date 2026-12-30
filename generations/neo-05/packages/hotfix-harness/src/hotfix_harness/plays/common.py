"""Shared helpers for the four plays."""


def play_on(policy, name):
    """Return True when ``play_<name>`` is on, on_request, or auto."""
    value = (policy or {}).get("play_" + name)
    if value in (True, "on", "on_request", "auto"):
        return True
    return False


def emit_play(emit, play, branches, quorum, selector, winner, costs=None):
    """Emit one ``hotfix_play`` event and return it."""
    event = {
        "type": "hotfix_play",
        "play": play,
        "branches": branches,
        "quorum": quorum,
        "selector": selector,
        "winner": winner,
        "costs": costs or {},
    }
    if emit:
        emit(event)
    return event
