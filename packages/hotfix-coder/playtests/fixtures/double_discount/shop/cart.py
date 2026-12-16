from shop.pricing import apply_discount


def cart_total(items, discount_percent=0):
    """Return the discounted sum of item prices."""
    subtotal = sum(item["price"] for item in items)
    return apply_discount(subtotal, discount_percent)
