"""CLI studio subcommand dispatch."""

import unittest
from unittest import mock

from hotfix_coder import cli


class StudioDispatchTests(unittest.TestCase):
    def test_studio_missing_shows_install_hint(self):
        with mock.patch.object(cli, "_dispatch_studio", return_value=1) as disp:
            rc = cli.main(["studio", "--help"])
        self.assertEqual(rc, 1)
        disp.assert_called_once_with(["--help"])

    def test_studio_subcommand_entry_point_when_installed(self):
        try:
            from importlib.metadata import entry_points
        except ImportError:
            from importlib_metadata import entry_points

        eps = entry_points()
        if hasattr(eps, "select"):
            group = list(eps.select(group="hotfix.subcommands"))
        else:
            group = list(eps.get("hotfix.subcommands", []))
        names = [ep.name for ep in group]
        if "studio" not in names:
            self.skipTest("hotfix-studio is not installed in this environment")
        studio_ep = next(ep for ep in group if ep.name == "studio")
        loaded = studio_ep.load()
        self.assertTrue(callable(loaded))
        rc = cli.main(["studio", "--self-check"])
        self.assertEqual(rc, 0)