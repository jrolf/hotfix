"""Allow ``python -m hotfix_coder.neo_v4`` to launch the Neo V4 demo."""

import sys

from hotfix_coder.neo_v4.app import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
