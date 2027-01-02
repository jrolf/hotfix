"""Import wall and home-path agreement between the server and the harness."""

import os
import subprocess
import sys
import unittest

from hotfix_harness.config import hotfix_home as harness_home
from hotfix_server.store import hotfix_home as server_home


SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
HARNESS_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "hotfix-harness", "src"))
SERVER_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "hotfix-server", "src"))


class ServerSeamTests(unittest.TestCase):
    """Opening the interface must not load the server package."""

    def test_importing_cli_does_not_load_hotfix_server(self):
        script = (
            "import sys\n"
            "import hotfix_coder.cli\n"
            "print('yes' if 'hotfix_server' in sys.modules else 'no')\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([SRC, HARNESS_SRC, SERVER_SRC])
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=20,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "no")

    def test_importing_neo_v7_app_does_not_load_hotfix_server(self):
        script = (
            "import sys\n"
            "import hotfix_coder.neo_v7.app\n"
            "print('yes' if 'hotfix_server' in sys.modules else 'no')\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([SRC, HARNESS_SRC, SERVER_SRC])
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "no")

    def test_hotfix_home_matches_the_harness_for_three_environments(self):
        cases = [
            {"HOTFIX_HOME": "/tmp/hfx-one"},
            {"TFC_HOME": "/tmp/hfx-two"},
            {},
        ]
        for env in cases:
            self.assertEqual(server_home(env), harness_home(env))
