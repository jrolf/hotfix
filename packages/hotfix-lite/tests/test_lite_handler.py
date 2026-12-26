"""Lean handler and pack contracts. No model call and no painted screen."""

import os
import tempfile
import unittest

from hotfix_lite.handler import prepare_runtime, serverless_config
from hotfix_lite.pack import harness_source


class LiteHandlerTests(unittest.TestCase):
    """The handler prepares a writable home and an eval-profile config."""

    def test_prepare_runtime_creates_home_and_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            cwd = os.path.join(tmp, "workspace")
            got_home, got_cwd = prepare_runtime({"hotfix_home": home, "cwd": cwd})
            self.assertEqual(got_home, home)
            self.assertEqual(got_cwd, cwd)
            self.assertTrue(os.path.isdir(home))
            self.assertTrue(os.path.isdir(cwd))
            self.assertEqual(os.environ["HOTFIX_HOME"], home)

    def test_serverless_config_uses_eval_profile_and_remaining_time(self):
        class Context:
            def get_remaining_time_in_millis(self):
                return 15000

        config = serverless_config({"model": "example/model"}, context=Context())
        self.assertEqual(config["profile"], "eval")
        self.assertTrue(config["bare"])
        self.assertEqual(config["default_model"], "example/model")
        self.assertEqual(config["trial_wall_seconds"], 13)

    def test_default_generation_packs_from_the_live_harness(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        source = harness_source(root, "hotfix-host", "hotfix-host")
        self.assertTrue(str(source).endswith(os.path.join("packages", "hotfix-harness", "src", "hotfix_harness")))

    def test_frozen_generation_packs_from_its_folder(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        source = harness_source(root, "neo-03a", "hotfix-host")
        self.assertIn(os.path.join("generations", "neo-03a"), str(source))


if __name__ == "__main__":
    unittest.main()
