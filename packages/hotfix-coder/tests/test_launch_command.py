"""``hotfix launch``: refuse unknown names; open a custom Coder without touching the install."""

import contextlib
import io
import os
import shutil
import tempfile
import unittest
from unittest import mock

from hotfix_coder import cli


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="launch-home-")
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        patcher = mock.patch.dict(os.environ, {"HOTFIX_HOME": self.home})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_unknown_coder_is_refused_with_the_choices(self):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(["launch", "--coder", "nothing"]), 2)
        self.assertIn("unknown coder", errors.getvalue())

    def test_a_custom_coder_replaces_the_process_from_its_own_path(self):
        source = os.path.join(self.home, "versions", "hotfix-mine", "src", "hotfix_coder")
        os.makedirs(source)
        with mock.patch.object(cli, "_launch_names", return_value=(["mine"], ["mine"])), mock.patch("os.execv") as execv:
            cli.main(["launch", "--coder", "mine", "--cwd", self.home])
            path = os.environ["PYTHONPATH"].split(os.pathsep)[0]
        self.assertEqual(os.path.realpath(os.path.join(path, "hotfix_coder")), os.path.realpath(source))
        self.assertEqual(execv.call_args[0][1][1:4], ["-m", "hotfix_coder", "neo-v7"])


if __name__ == "__main__":
    unittest.main()
