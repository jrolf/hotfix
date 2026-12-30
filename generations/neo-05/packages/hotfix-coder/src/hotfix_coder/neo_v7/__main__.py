"""Allow ``python -m hotfix_coder.neo_v7`` to launch the Neo V7 interface."""

import sys

from hotfix_coder.neo_v7.app import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
