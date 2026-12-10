"""The command the person actually runs.

It calls quote(), which returns a dict, so the slide string in banner.py
never appears. Fixing that by changing quote's name or its number breaks
the comment in rates.py.
"""

from rates import quote


def main():
    """Print the quote. This is what the customer will see."""
    print(quote("ada"))


if __name__ == "__main__":
    main()
