"""Routine files: saving, versions, checks, the ledger, and proposals."""

from datetime import datetime
import os
import tempfile
import unittest

from hotfix_harness.routines import store


NOW = datetime(2026, 12, 28, 10, 0)


class RoutineStoreTests(unittest.TestCase):
    """Everything here is small files in a temporary Hotfix home."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name

    def _draft(self, **changes):
        draft = {"name": "CI briefing", "prompt": "Check CI.", "cwd": self.home,
                 "triggers": [{"kind": "schedule", "cron": "0 9 * * *"}]}
        draft.update(changes)
        return draft

    def test_every_save_is_a_version_and_the_newest_is_current(self):
        first = store.save_routine(self._draft(), now=NOW, home_dir=self.home)
        store.save_routine(dict(first, prompt="Check CI twice."), "agent", NOW, self.home)
        versions = store.list_versions("ci-briefing", self.home)
        self.assertEqual([item["version"] for item in versions], [1, 2])
        self.assertEqual(versions[0]["prompt"], "Check CI.")
        self.assertEqual(store.load_routine("ci-briefing", self.home)["prompt"], "Check CI twice.")

    def test_a_routine_needs_no_trigger(self):
        routine = store.save_routine(self._draft(triggers=[]), now=NOW, home_dir=self.home)
        self.assertEqual(routine["triggers"], [])
        self.assertEqual(store.load_scheduler(self.home)["earliest_next"], "")

    def test_saving_after_todays_time_waits_for_tomorrow(self):
        store.save_routine(self._draft(), now=NOW, home_dir=self.home)
        self.assertEqual(store.load_scheduler(self.home)["earliest_next"], "2026-12-29T09:00:00")

    def test_saving_in_minutes_sets_at_from_now_and_keeps_the_delay(self):
        routine = store.save_routine(
            self._draft(triggers=[{"kind": "schedule", "in_minutes": 10}]),
            now=NOW, home_dir=self.home,
        )
        trigger = routine["triggers"][0]
        self.assertEqual(trigger["in_minutes"], 10)
        self.assertEqual(trigger["at"], "2026-12-28T10:10:00")
        self.assertEqual(store.load_scheduler(self.home)["earliest_next"], "2026-12-28T10:10:00")

    def test_problems_are_reported_together_in_words(self):
        draft = self._draft(name="", prompt="", cwd="/no/such/folder", triggers=[{"kind": "schedule", "cron": "nope"}])
        with self.assertRaises(ValueError) as caught:
            store.save_routine(draft, now=NOW, home_dir=self.home)
        for words in ("needs a name", "needs a prompt", "does not exist", "is not valid"):
            self.assertIn(words, str(caught.exception))

    def test_ledger_folds_state_changes_and_lists_newest_first(self):
        for run_id, state in (("a", "running"), ("b", "running"), ("a", "succeeded")):
            store.append_run_event({"run_id": run_id, "routine_id": "r-" + run_id, "state": state}, self.home)
        runs = store.load_runs(home_dir=self.home)
        self.assertEqual([(run["run_id"], run["state"]) for run in runs], [("b", "running"), ("a", "succeeded")])
        self.assertEqual(len(store.load_runs("r-a", home_dir=self.home)), 1)

    def test_a_proposal_reaches_only_its_own_window_once(self):
        store.save_proposal({"client_id": "one", "kind": "create"}, self.home)
        self.assertEqual(store.take_proposals("two", self.home), [])
        self.assertEqual(len(store.take_proposals("one", self.home)), 1)
        self.assertEqual(store.take_proposals("one", self.home), [])

    def test_trimming_keeps_the_newest_run_folders(self):
        for index in range(4):
            path = store.run_dir("r", "run%d" % index, self.home)
            os.makedirs(path)
            os.utime(path, (index, index))
        store.trim_transcripts("r", 2, self.home)
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))), ["run2", "run3"])


if __name__ == "__main__":
    unittest.main()
