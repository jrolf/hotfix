# hotfix-server tests

Hermetic unit tests for the Hotfix server. Run them with `python -m unittest discover -s tests -p 'test_*.py'` from this package. They do not call Telegram, a model, or a painted screen.

The governing rule for Hotfix unit tests is [`docs/TESTING.md`](../../../docs/TESTING.md).

- [`test_package.py`](test_package.py): the package version is a non-empty string.
