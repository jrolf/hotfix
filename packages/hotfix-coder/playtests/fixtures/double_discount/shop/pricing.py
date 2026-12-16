def apply_discount(amount, percent):
    """Return amount reduced by percent."""
    return round(amount * (1 - percent / 100.0), 2)
