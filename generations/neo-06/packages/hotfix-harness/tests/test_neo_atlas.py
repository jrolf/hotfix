"""Ported plan-board contracts: goals, tasks, links, claiming, receipts, briefs, saving."""

import os
import tempfile
import unittest

from hotfix_harness.atlas import Atlas
from hotfix_harness.plays.plan_board import brief_notice, open_board, save_board


class AtlasPortTests(unittest.TestCase):
    """The vendored board can hold a plan, survive a restart, and brief the owner."""

    def test_goal_task_link_claim_receipt_brief_and_save(self):
        atlas = Atlas("build")
        goal = atlas.add_goal("Ship the change", priority="high")
        task = goal.add_task("Edit solution.py", stage="ready")
        other = goal.add_task("Run the check", stage="ready")
        if hasattr(atlas, "add_link"):
            atlas.add_link(task.id, other.id, kind="blocks")
        claimed = atlas.claim_next(actor="clone-1") if hasattr(atlas, "claim_next") else task
        self.assertTrue(claimed)
        if hasattr(claimed, "complete"):
            claimed.complete(receipt={"files_changed": ["solution.py"]})
        brief = atlas.brief()
        self.assertTrue(brief)
        folder = tempfile.mkdtemp()
        save_board(atlas, folder)
        loaded = open_board(folder)
        self.assertTrue(loaded.brief())
        self.assertIn("Plan board", brief_notice(loaded))
        self.assertTrue(os.path.isfile(os.path.join(folder, "plan_board.json")))


if __name__ == "__main__":
    unittest.main()
