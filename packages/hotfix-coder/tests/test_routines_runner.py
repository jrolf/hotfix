"""The runner with a fake engine: every way a run can end, and what follows it."""

from datetime import datetime
import os
import tempfile
import unittest
from unittest import mock

from hotfix_coder.routines import cli, launcher, runner
from hotfix_harness.routines import store


class FakeEngine:
    """Answers one message at once, or runs until it is aborted."""

    def __init__(self, result=None, forever=False):
        self.session = mock.Mock(config={"default_provider": "p", "default_model": "m"})
        self.result = result
        self.running = forever
        self.closed = False
        self.sent = ""

    def add_listener(self, listener):
        self.listener = listener

    def submit(self, text):
        self.sent = text
        self.listener({"type": "tool_execution_start", "toolName": "shell", "args": {"command": "ls"}})
        self.listener({"type": "hotfix_mmu_telemetry", "cost_usd": 0.02})
        if self.result is not None:
            self.listener(dict({"type": "hotfix_turn_result"}, **self.result))

    def is_running(self):
        return self.running

    def abort(self):
        self.running = False

    def transcript_markdown(self):
        return "# Run"

    def close(self):
        self.closed = True


class RunnerTests(unittest.TestCase):
    """Each run is written by hand to a temporary home, then carried out in this process."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name
        for patcher in (mock.patch.object(runner, "POLL_S", 0.01), mock.patch.dict(os.environ),
                        mock.patch.object(runner, "_notify")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _run(self, engine, start=None, stop=False, **changes):
        routine = {"id": "scan", "name": "Scan", "prompt": "Look around.", "cwd": self.home}
        routine.update(changes)
        folder = store.run_dir("scan", "scan-1", self.home)
        store.write_json(os.path.join(folder, "routine.json"), routine)
        store.append_run_event({"run_id": "scan-1", "routine_id": "scan", "state": "starting", "input": "api"}, self.home)
        if stop:
            open(os.path.join(folder, "stop"), "w").close()
        self.folder = folder
        return runner.run("scan-1", open_engine=lambda *args: engine, home_dir=self.home,
                          uses_local=lambda routine: False, start=start or mock.Mock())

    def test_success_records_summary_outcome_cost_and_transcript(self):
        engine = FakeEngine({"reply": "Found two stories.\nOUTCOME: relevant", "changed_files": ["a.md"]})
        final = self._run(engine)
        self.assertEqual((final["state"], final["summary"], final["outcome"]), ("succeeded", "Found two stories.", "relevant"))
        self.assertEqual(final["dollars"], 0.02)
        self.assertIn("Look around.", engine.sent)
        self.assertIn("Input for this run:\napi", engine.sent)
        self.assertTrue(engine.closed)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "transcript.md")))
        self.assertNotIn("reply", store.find_run("scan-1", self.home))

    def test_problems_end_in_a_named_state_and_ask_for_attention(self):
        for result, state in (({"error": "no route"}, "failed"), ({"reply": ""}, "failed"),
                              ({"reply": "Which one?", "suspended": True}, "needs_you")):
            with self.subTest(state=state, result=result):
                self.assertEqual(self._run(FakeEngine(result))["state"], state)
        self.assertEqual(store.load_scheduler(self.home)["attention"], 3)

    def test_stop_and_spend_limit_abort_the_session(self):
        self.assertIn("request", self._run(FakeEngine(forever=True), stop=True)["summary"])
        os.remove(os.path.join(self.folder, "stop"))
        final = self._run(FakeEngine(forever=True), advanced={"spend_limit_dollars": 0.01})
        self.assertEqual(final["state"], "stopped")
        self.assertIn("spend limit", final["summary"])

    def test_followers_start_on_the_outcome_they_name(self):
        for name, on in (("Write", "relevant"), ("Alarm", "failed"), ("Audit", "always")):
            store.save_routine({"name": name, "prompt": "Go.", "cwd": self.home,
                                "triggers": [{"kind": "routine", "after": "scan", "on": on}]},
                               now=datetime(2026, 12, 28), home_dir=self.home)
        start = mock.Mock()
        self._run(FakeEngine({"reply": "Yes.\nOUTCOME: relevant"}), start=start)
        self.assertEqual([call.args[0] for call in start.call_args_list], ["audit", "write"])
        self.assertEqual(start.call_args.kwargs["input_text"], "Yes.")
        self.assertEqual(start.call_args.kwargs["parent_run"], "scan-1")

    def test_a_delayed_follower_is_queued_instead_of_started(self):
        store.save_routine({"name": "Digest", "prompt": "Write.", "cwd": self.home,
                            "triggers": [{"kind": "routine", "after": "scan", "on": "succeeded",
                                          "delay_minutes": 15}]},
                           now=datetime(2026, 12, 28, 10, 0), home_dir=self.home)
        start = mock.Mock()
        self._run(FakeEngine({"reply": "Done."}), start=start)
        start.assert_not_called()
        pending = store.load_scheduler(self.home).get("pending") or []
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["routine_id"], "digest")
        self.assertEqual(pending[0]["parent_run"], "scan-1")

    def test_an_agent_draft_without_a_folder_is_refused(self):
        args = mock.Mock(file=None, name=None, summary=None, prompt=None, cwd=None, model=None,
                         notify=None, cron=None, every=None, at=None, after=None, on="always")
        with self.assertRaises(ValueError) as caught:
            cli.draft_from_args(args, datetime(2026, 12, 28), require_cwd=True)
        self.assertEqual(str(caught.exception), cli.AGENT_CWD_PROBLEM)

    def test_an_agent_is_told_apart_from_a_person(self):
        self.assertEqual(cli.caller({}), ("cli", "", ""))
        self.assertEqual(cli.caller({"HOTFIX_CLIENT_ID": "w1"}), ("agent", "w1", ""))
        self.assertEqual(cli.caller({"HOTFIX_RUN_ID": "r1", "HOTFIX_CLIENT_ID": "headless"}), ("agent", "r1", "r1"))

    def test_the_launcher_names_this_install(self):
        text = launcher.launcher_text("/opt/my py/python", "/src a", "/home/ann/.hotfix")
        self.assertIn("exec '/opt/my py/python' -m hotfix_coder", text)
        self.assertIn("export PYTHONPATH='/src a'", text)
        self.assertIn("unset PYTHONPATH", launcher.launcher_text("/py", "", "/h"))


if __name__ == "__main__":
    unittest.main()
