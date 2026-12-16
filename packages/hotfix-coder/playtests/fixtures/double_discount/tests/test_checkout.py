import unittest

from shop.checkout import checkout


class CheckoutTests(unittest.TestCase):
    def test_discount_applied_once(self):
        items = [{"price": 50.0}, {"price": 50.0}]
        self.assertEqual(checkout(items, discount_percent=10), 90.0)


if __name__ == "__main__":
    unittest.main()
