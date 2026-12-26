# `hotfix_lite`

The lean, serverless-friendly front end to `hotfix-harness`. It imports nothing from the terminal interface or Studio.

- [`__init__.py`](__init__.py): the package version and public names.
- [`handler.py`](handler.py): runs one harness turn with state under `HOTFIX_HOME` and returns a plain dict.
- [`pack.py`](pack.py): packs one frozen generation as a Lambda layer zip and a wheel, behind `hotfix generation pack`.
