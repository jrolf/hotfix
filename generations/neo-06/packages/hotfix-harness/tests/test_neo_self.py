"""Knowing itself (F3, F4) and changing a copy of itself (F5)."""

import json
import os
import shutil
import tempfile
import unittest

from hotfix_harness.extras import selftools
from hotfix_harness.session_factory import build_session

from tests.neo_fixtures import make_workspace, remove_workspace


class SelfTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"app.py": "x = 1\n"})
        self.home = tempfile.mkdtemp(prefix="neo-test-home-")
        self.events = []
        self.session = build_session(self.root, {"profile": "interactive", "neo_profile": "neo-06"}, home_dir=self.home, emit_event=self.events.append)

    def tearDown(self):
        self.session.close()
        remove_workspace(self.root)
        shutil.rmtree(self.home, ignore_errors=True)

    def test_manifest_F3_it_reports_what_is_actually_running(self):
        found = selftools.report(self.session, self.home)
        from hotfix_harness import HARNESS_ID
        self.assertEqual(found["identity"]["harness_id"], HARNESS_ID)
        self.assertTrue(os.path.isdir(found["identity"]["self_source_root"]))
        for name in ("delegate", "introspect_self", "manage_version"):
            self.assertIn(name, found["tools"])
        self.assertIn("skills", found["extensions"])
        self.assertNotIn("sk-", json.dumps(selftools.report(self.session, self.home, "config")))

    def test_manifest_F4_a_copy_is_made_without_touching_the_running_one(self):
        coder = os.path.join(self.home, "coder-src", "hotfix_coder")
        os.makedirs(coder)
        with open(os.path.join(coder, "__init__.py"), "w", encoding="utf-8") as handle:
            handle.write("")
        self.session.config["coder_root"] = coder
        text = selftools._manage(self.session, self.home, None, {"action": "fork", "name": "mine"})
        folder = os.path.join(self.home, "versions", "hotfix-mine", "src")
        self.assertIn(folder, text)
        self.assertTrue(os.path.isfile(os.path.join(folder, "hotfix_coder", "__init__.py")))
        self.assertTrue(os.path.isfile(os.path.join(folder, "hotfix_harness", "neo", "agent.py")))

    def test_manifest_F5_the_launch_command_names_both_halves(self):
        self.assertEqual(selftools.launch_command("mine"), "hotfix launch --harness mine --coder mine")


if __name__ == "__main__":
    unittest.main()
