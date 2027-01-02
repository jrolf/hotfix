"""Server icon state, view-model rows, and proposal files. No Textual app."""

import os
import tempfile
import unittest

from hotfix_coder.neo_v7 import server_view
from hotfix_coder.server import proposals
from hotfix_server import settings
from hotfix_server import store


class ServerViewTests(unittest.TestCase):
    """The header mark and the overview lines come from files."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.old = os.environ.get("HOTFIX_HOME")
        os.environ["HOTFIX_HOME"] = self.home

    def tearDown(self):
        if self.old is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self.old
        self.tmp.cleanup()

    def test_icon_is_not_set_up_then_off(self):
        self.assertEqual(server_view.icon_state(self.home), "not-set-up")
        settings.record_consent("0.18.6", 1, self.home)
        self.assertEqual(server_view.icon_state(self.home), "off")

    def test_overview_lists_consent_before_setup(self):
        data = server_view.read_data(self.home)
        lines = server_view.overview_lines(data)
        self.assertIn("not set up", lines[0])
        self.assertTrue(any("5 GB" in line for line in lines))

    def test_proposal_round_trip(self):
        saved = proposals.save_proposal(
            {"kind": "up", "summary": "Turn on", "client_id": "win-1"},
            self.home,
        )
        self.assertTrue(saved["id"])
        taken = proposals.take_proposals("win-1", self.home)
        self.assertEqual(len(taken), 1)
        self.assertEqual(taken[0]["kind"], "up")
        self.assertEqual(proposals.take_proposals("win-1", self.home), [])
        self.assertTrue(os.path.isdir(store.server_home(self.home)))
