"""Lantern fixture size and the one planted test failure.

The fixture's own tests run in a temporary copy. This file does not mount
the app, start Docker, or call a model.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from hotfix_coder.playtest.generate import situation_builders
from hotfix_coder.playtest.world import playtests_dir


class LanternFixtureTests(unittest.TestCase):
    def test_the_fixture_suite_has_exactly_one_failure(self):
        """A temporary copy of lantern_app fails exactly one test."""
        source = os.path.join(playtests_dir(), "fixtures", "lantern_app")
        dest = tempfile.mkdtemp(prefix="lantern-copy-")
        try:
            shutil.copytree(source, os.path.join(dest, "lantern_app"))
            root = os.path.join(dest, "lantern_app")
            completed = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=5,
            )
        finally:
            shutil.rmtree(dest, ignore_errors=True)
        self.assertNotEqual(completed.returncode, 0)
        err = (completed.stderr or "") + (completed.stdout or "")
        self.assertIn("FAILED (failures=1)", err)
        self.assertIn("test_a_task_due_today_is_not_overdue", err)

    def test_the_live_catalog_includes_the_three_long_lantern_situations(self):
        """The three long situations are in the live catalog and use lantern_app."""
        names = [builder.__name__ for builder in situation_builders("live")]
        self.assertIn("build_failing_test", names)
        self.assertIn("build_feature_across_files", names)
        self.assertIn("build_long_review", names)
