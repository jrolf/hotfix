"""The ``hotfix server`` command: agent refusal, terminal consent, and status."""

import io
import os
import tempfile
import time
import unittest
from unittest import mock

from hotfix_coder.server import cli


class ServerCliTests(unittest.TestCase):
    """Consent and start confirmation happen in the terminal."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.old_home = os.environ.get("HOTFIX_HOME")
        os.environ["HOTFIX_HOME"] = self.home
        os.environ.pop("HOTFIX_RUN_ID", None)
        os.environ.pop("HOTFIX_CLIENT_ID", None)
        os.environ.pop("HOTFIX_SERVER_TURN", None)

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self.old_home
        self.tmp.cleanup()

    def test_caller_kind_sees_agent_markers(self):
        self.assertEqual(cli.caller_kind({}), "person")
        self.assertEqual(cli.caller_kind({"HOTFIX_RUN_ID": "r1"}), "agent")
        self.assertEqual(cli.caller_kind({"HOTFIX_CLIENT_ID": "c1"}), "agent")
        self.assertEqual(cli.caller_kind({"HOTFIX_SERVER_TURN": "1"}), "agent")

    def test_agent_up_from_a_window_writes_a_proposal(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            code = cli.cmd_up(
                None,
                input_fn=lambda prompt: "yes",
                isatty_fn=lambda: True,
                environ={"HOTFIX_CLIENT_ID": "win-9"},
            )
        self.assertEqual(code, 0)
        self.assertIn("Shown to the person", out.getvalue())
        from hotfix_coder.server.proposals import take_proposals

        taken = take_proposals("win-9", self.home)
        self.assertEqual(taken[0]["kind"], "up")

    def test_agent_up_is_refused(self):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            code = cli.cmd_up(None, input_fn=lambda prompt: "yes", isatty_fn=lambda: True, environ={"HOTFIX_RUN_ID": "r1"})
        self.assertEqual(code, 1)
        self.assertIn("Only the person", err.getvalue())

    def test_up_without_a_terminal_is_refused(self):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            code = cli.cmd_up(None, input_fn=lambda prompt: "yes", isatty_fn=lambda: False, environ={})
        self.assertEqual(code, 1)
        self.assertIn("interactive terminal", err.getvalue())

    def test_consent_flow_records_yes_and_starts(self):
        answers = ["yes"]

        def fake_input(prompt):
            return answers.pop(0)

        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            with mock.patch("hotfix_server.client.is_running", side_effect=[False, True]):
                with mock.patch("hotfix_server.launcher.turn_on", return_value="detached") as turn_on:
                    with mock.patch("hotfix_coder.server.cli._wait_running", return_value=True):
                        code = cli.cmd_up(None, input_fn=fake_input, isatty_fn=lambda: True, environ={})
        self.assertEqual(code, 0)
        self.assertTrue(turn_on.called)
        from hotfix_server import settings

        self.assertTrue(settings.consent(self.home))
        self.assertIn("keeps running", out.getvalue())

    def test_status_when_off_and_not_set_up(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            code = cli.main(["status"])
        self.assertEqual(code, 0)
        self.assertIn("not set up", out.getvalue())

        from hotfix_server import settings

        settings.record_consent("0.18.6", 1, self.home)
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            code = cli.main(["status"])
        self.assertEqual(code, 0)
        self.assertIn("Hotfix server: off", out.getvalue())

    def test_status_when_on_prints_budget_and_bots(self):
        from hotfix_server import settings

        settings.record_consent("0.18.6", 1, self.home)
        status = {
            "uptime": 12,
            "budget": {"total_mb": 40, "core_mb": 20},
            "running_turns": 1,
            "queue_depth": 2,
            "bots": [{"id": "1", "username": "hotfix_bot", "mode": "warm", "health": "ok"}],
        }
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            with mock.patch("hotfix_server.client.is_running", return_value=True):
                with mock.patch("hotfix_server.client.runtime", return_value={"port": 8791, "pid": 9}):
                    with mock.patch("hotfix_server.client.call", return_value=status):
                        code = cli.main(["status"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("Hotfix server: on", text)
        self.assertIn("queue depth: 2", text)
        self.assertIn("hotfix_bot", text)

    def test_doctor_prints_port_bot_health_and_spend(self):
        from hotfix_server import bots
        from hotfix_server import store

        bots.save_bot({"id": "1", "token_slot": "TELEGRAM_BOT_TOKEN_1"}, self.home)
        store.write_json(
            os.path.join(store.server_home(self.home), "spend.json"),
            {time.strftime("%Y-%m-%d"): 1.5},
        )
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            with mock.patch("hotfix_server.client.is_running", return_value=False):
                with mock.patch("hotfix_server.client.runtime", return_value={"port": 8791, "pid": 0, "keeper_pid": 0}):
                    code = cli.main(["doctor"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("port: 8791", text)
        self.assertIn("bot 1:", text)
        self.assertIn("spend today:", text)
