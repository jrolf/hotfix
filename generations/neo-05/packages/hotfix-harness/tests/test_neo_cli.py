"""The headless CLI's JSONL contract (identity first, events, turn_result last) on a scripted model."""

import sys
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import hotfix_harness.__main__ as cli
from hotfix_harness.neo.session import NeoSession

# The forge runs discovery from the build root (``-t .``), so the fixture module is found by path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import ScriptedChat, builder_for, make_workspace, remove_workspace, reply


class JsonModeTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"calc.py": "X = 1\n"})
        self.home = tempfile.mkdtemp(prefix="neo-test-home-")
        self.env = mock.patch.dict(os.environ, {"HOTFIX_HOME": self.home, "HOME": self.home})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        remove_workspace(self.root)
        remove_workspace(self.home)

    def _run(self, argv, chat):
        def _scripted_session(cwd, config, session_id="default", emit_event=None, cancel_event=None, stream_events=False, **_):
            return NeoSession(cwd, config, builder_for(chat), session_id=session_id, emit_event=emit_event, cancel_event=cancel_event)

        out = io.StringIO()
        with mock.patch.object(cli, "build_session", _scripted_session), contextlib.redirect_stdout(out):
            code = cli.main(argv)
        return code, [json.loads(line) for line in out.getvalue().splitlines() if line.startswith("{")]

    def test_json_mode_prints_identity_events_and_turn_result(self):
        chat = ScriptedChat([
            reply(calls=[("file_edit", {"path": "calc.py", "old": "X = 1", "new": "X = 2"})]),
            reply("Set X to 2."),
        ])
        argv = ["--profile", "eval", "--bare", "--cwd", self.root, "--mode", "json", "-p", "set X to 2"]
        code, records = self._run(argv, chat)
        self.assertEqual(code, 0)
        types = [record["type"] for record in records]
        self.assertEqual(types[0], "hotfix_build_identity")
        self.assertEqual(types[-1], "turn_result")
        self.assertIn("tool_execution_start", types)
        self.assertIn("hotfix_mmu_telemetry", types)
        self.assertIn("hotfix_neo_route", types)
        self.assertIn("hotfix_neo_close", types)
        self.assertEqual(records[-1]["reply"], "Set X to 2.")
        self.assertEqual(records[-1]["changed_files"], ["calc.py"])

    def test_rpc_mode_is_refused(self):
        self.assertEqual(cli.main(["--mode", "rpc"]), 2)


if __name__ == "__main__":
    unittest.main()
