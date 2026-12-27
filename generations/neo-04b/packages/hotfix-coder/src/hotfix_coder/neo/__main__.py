"""Module entrypoint so ``python -m hotfix_coder.neo`` launches the demo."""

import sys

from hotfix_coder.neo.app import main

if __name__ == "__main__":
    sys.exit(main())
