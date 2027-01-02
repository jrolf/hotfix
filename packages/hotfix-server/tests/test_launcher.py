"""Launch entry text. Nothing is installed."""

import json
import os
import plistlib
import unittest

from hotfix_server import launcher


FACTS = {
    "label": "com.hotfix.server",
    "argv": ["/opt/my python/bin/python", "-m", "hotfix_server.keeper"],
    "environment": {
        "HOTFIX_HOME": "/home/ann/.hotfix",
        "PATH": "/usr/bin",
        "HOTFIX_SERVER_WORKER": json.dumps(["python", "-m", "hotfix_coder", "server", "worker"]),
    },
    "log": "/home/ann/.hotfix/server/logs/keeper.log",
}


class LauncherTextTests(unittest.TestCase):
    """The plist and the systemd command are checked as text."""

    def test_launch_agent_keeps_the_named_keys(self):
        document = plistlib.loads(launcher.launch_agent(FACTS).encode("utf-8"))
        self.assertEqual(document["ProgramArguments"], FACTS["argv"])
        self.assertTrue(document["RunAtLoad"])
        self.assertEqual(document["KeepAlive"], {"SuccessfulExit": False})
        self.assertEqual(document["ProcessType"], "Standard")
        self.assertEqual(document["StandardOutPath"], FACTS["log"])
        self.assertEqual(document["StandardErrorPath"], FACTS["log"])

    def test_systemd_run_argv_sets_memory_and_environment(self):
        argv = launcher.systemd_run_argv(FACTS)
        self.assertEqual(argv[0], "systemd-run")
        self.assertIn("--user", argv)
        self.assertIn("MemoryMax=5G", argv)
        self.assertIn("Restart=on-failure", argv)
        self.assertIn(FACTS["label"], argv)
        self.assertIn("/opt/my python/bin/python", argv)

    def test_another_home_gets_its_own_label(self):
        self.assertEqual(launcher.label(os.path.expanduser("~/.hotfix")), "com.hotfix.server")
        other = launcher.label("/tmp/other-home")
        self.assertNotEqual(other, "com.hotfix.server")
        self.assertTrue(other.startswith("com.hotfix.server."))
        self.assertEqual(len(other.split(".")[-1]), 8)
