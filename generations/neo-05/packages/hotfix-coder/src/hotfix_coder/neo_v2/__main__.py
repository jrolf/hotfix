"""Module entrypoint so ``python -m hotfix_coder.neo_v2`` launches the prototype."""

import sys

from hotfix_coder.neo_v2.app import main

if __name__ == "__main__":
    sys.exit(main())
