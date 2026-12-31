"""The one door: when a run may start, when it is refused, and how the tick uses it."""

from datetime import datetime, timedelta
import os
import tempfile
import unittest
from unittest import mock

from hotfix_harness.routines import invoke, store, tick


NOW = datetime(2026, 12, 28, 8, 0)


class InvokeTests(unittest.TestCase):
    """No process starts: the detached start is replaced with one that owns this test's pid."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name
        self.started = []
        patcher = mock.patch.object(invoke, "_start_process", side_effect=self._start)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _start(self, argv, log_path):
        self.started.append(argv)
        return mock.Mock(pid=os.getpid())

    def _save(self, name, **changes):
        draft = {"name": name, "prompt": "Work.", "cwd": self.home}
        draft.update(changes)
        return store.save_routine(draft, now=NOW - timedelta(hours=1), home_dir=self.home)

    def _invoke(self, routine_id, source="person", **options):
        return invoke.invoke(routine_id, source, argv=["runner"], now=NOW, home_dir=self.home, **options)

    def test_a_run_starts_with_its_own_copy_of_the_routine(self):
        self._save("Scan")
        result = self._invoke("scan", input_text="only api")
        self.assertTrue(result["ok"])
        self.assertEqual(self.started, [["runner", result["run_id"]]])
        folder = store.run_dir("scan", result["run_id"], self.home)
        self.assertEqual(store.read_json(os.path.join(folder, "routine.json"))["prompt"], "Work.")
        self.assertEqual(store.find_run(result["run_id"], self.home)["input"], "only api")

    def test_a_second_run_is_skipped_while_the_first_is_going(self):
        self._save("Scan")
        self._invoke("scan")
        second = invoke.invoke("scan", "schedule", now=NOW + timedelta(minutes=1), argv=["runner"], home_dir=self.home)
        self.assertEqual((second["ok"], second["state"]), (False, "skipped"))
        self.assertEqual(len(self.started), 1)

    def test_pause_all_stops_schedules_but_not_a_person(self):
        self._save("Scan")
        invoke.pause_all(self.home)
        self.assertFalse(self._invoke("scan", "schedule")["ok"])
        self.assertTrue(self._invoke("scan", "person")["ok"])

    def test_agent_start_ask_needs_approval(self):
        self._save("Scan", advanced={"agent_start": "ask"})
        self.assertEqual(self._invoke("scan", "agent")["reason"], "needs_approval")
        self.assertTrue(self._invoke("scan", "person")["ok"])

    def test_a_chain_cannot_loop_or_run_forever(self):
        for name in ("One", "Two"):
            self._save(name)
        first = self._invoke("one")
        second = self._invoke("two", "routine", parent_run=first["run_id"])
        self.assertTrue(second["ok"])
        looped = self._invoke("one", "routine", parent_run=second["run_id"])
        self.assertIn("same chain", looped["reason"])
        store.append_run_event({"run_id": "deep", "routine_id": "x", "chain": list("abcd"), "state": "succeeded"}, self.home)
        self._save("Three")
        self.assertIn("limit", self._invoke("three", "routine", parent_run="deep")["reason"])

    def test_a_run_whose_process_died_is_marked_interrupted(self):
        self._save("Scan")
        result = self._invoke("scan")
        with mock.patch.object(invoke, "process_alive", return_value=False):
            invoke.mark_interrupted(self.home)
        self.assertEqual(store.find_run(result["run_id"], self.home)["state"], "interrupted")
        self.assertEqual(store.load_scheduler(self.home)["attention"], 1)

    def test_tick_starts_what_is_due_exactly_once(self):
        self._save("Daily", triggers=[{"kind": "schedule", "cron": "0 8 * * *"}])
        self.assertTrue(tick.nothing_to_do(self.home, NOW - timedelta(minutes=1)))
        self.assertFalse(tick.nothing_to_do(self.home, NOW))
        self.assertEqual(len(tick.tick(NOW, self.home)), 1)
        self.assertEqual(tick.tick(NOW + timedelta(minutes=1), self.home), [])
        self.assertEqual(store.load_scheduler(self.home)["earliest_next"], "2026-12-29T08:00:00")

    def test_tick_starts_a_due_pending_entry_once(self):
        self._save("Digest")
        store.queue_pending_start({
            "routine_id": "digest", "trigger_id": "t1", "due": NOW.isoformat(),
            "input": "scan notes", "parent_run": "scan-1",
        }, self.home)
        self.assertFalse(tick.nothing_to_do(self.home, NOW))
        first = tick.tick(NOW, self.home, start=lambda *args, **kwargs: {"ok": True, "run_id": "digest-1"})
        self.assertEqual(len(first), 1)
        self.assertEqual(store.load_scheduler(self.home).get("pending") or [], [])
        second = tick.tick(NOW + timedelta(minutes=1), self.home, start=lambda *args, **kwargs: {"ok": True})
        self.assertEqual(second, [])

    def test_tick_records_a_missed_time_that_should_be_skipped(self):
        self._save("Daily", triggers=[{"kind": "schedule", "cron": "0 8 * * *"}], advanced={"missed_run": "skip"})
        self.assertEqual(tick.tick(NOW + timedelta(hours=2), self.home), [])
        self.assertEqual(store.load_runs(home_dir=self.home)[0]["state"], "skipped")


if __name__ == "__main__":
    unittest.main()
