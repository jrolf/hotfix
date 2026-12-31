"""Allow ``python -m hotfix_coder.neo_v5`` to launch the Neo V5 interface."""

import sys

from hotfix_coder.neo_v5.app import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
