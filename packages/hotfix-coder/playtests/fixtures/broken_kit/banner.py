"""What yesterday's slide showed.

This file disagrees with rates.quote on purpose. The demo printed a
string, not the dict quote returns.
"""


def render(name):
    """Return the slide line. This is not the signed rate."""
    return "%s: 4" % name
