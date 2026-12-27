"""Allow ``python -m hotfix_coder.neo_v6`` to launch the Neo V6 interface."""

import sys

from hotfix_coder.neo_v6.app import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
