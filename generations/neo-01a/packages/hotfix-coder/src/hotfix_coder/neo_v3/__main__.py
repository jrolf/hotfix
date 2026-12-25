"""Allow ``python -m hotfix_coder.neo_v3`` to launch the Neo V3 demo."""

import sys

from hotfix_coder.neo_v3.app import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
