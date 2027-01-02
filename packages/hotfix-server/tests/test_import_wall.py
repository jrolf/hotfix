"""The server package must not load the agent loop or another Hotfix package."""

import os
import subprocess
import sys
import unittest


FORBIDDEN = (
    "hotfix_harness",
    "hotfix_coder",
    "hotfix_studio",
    "hotfix_lite",
    "thoughtflow",
    "numpy",
    "textual",
    "rich",
)

IMPORTS = (
    "hotfix_server",
    "hotfix_server.store",
    "hotfix_server.settings",
    "hotfix_server.keys",
    "hotfix_server.bots",
    "hotfix_server.chats",
    "hotfix_server.admit",
    "hotfix_server.listener",
    "hotfix_server.routes",
    "hotfix_server.client",
    "hotfix_server.launcher",
    "hotfix_server.keeper",
    "hotfix_server.core",
    "hotfix_server.governor",
    "hotfix_server.telegram",
    "hotfix_server.updates",
    "hotfix_server.turns",
    "hotfix_server.hooks",
    "hotfix_server.ingress",
    "hotfix_server.disk",
)


class ImportWallTests(unittest.TestCase):
    """A subprocess import is the only honest check of sys.modules."""

    def test_server_modules_do_not_load_forbidden_packages(self):
        script = (
            "import sys\n"
            + "\n".join("import %s" % name for name in IMPORTS)
            + "\n"
            + "forbidden = %r\n" % (FORBIDDEN,)
            + "loaded = [name for name in forbidden if name in sys.modules]\n"
            + "print(','.join(loaded))\n"
        )
        env = dict(os.environ)
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        loaded = proc.stdout.strip()
        self.assertEqual(loaded, "", "imported forbidden modules: %s" % loaded)
