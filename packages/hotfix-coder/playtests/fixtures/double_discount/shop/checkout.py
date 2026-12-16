from shop.cart import cart_total
from shop.pricing import apply_discount


def checkout(items, discount_percent=0):
    """Return the amount charged at checkout."""
    total = cart_total(items, discount_percent)
    return apply_discount(total, discount_percent)
