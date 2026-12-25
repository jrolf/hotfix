# hotfix-lite tests

Hermetic unit tests for the lean handler and the pack path lookup. Run them with `python -m unittest discover -s tests -p 'test_*.py'` from this package. They do not call a model and they do not start a TUI.

The governing rule for Hotfix unit tests is [`docs/TESTING.md`](../../../docs/TESTING.md).
