"""NEO-03B room facts: probing order, honest silence, and the rendered block."""

import json
import os
import sys
import unittest

from hotfix_harness.neo.policy import policy_for
from hotfix_harness.neo.room import BLOCK_MAX_CHARS, PYTEST_FORMS, probe_room, render_room_facts

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply

EVAL = policy_for({"profile": "eval"})


class RoomProbeTests(unittest.TestCase):
    """Probes run through a fake shell; no test runner starts."""

    def setUp(self):
        self.root = make_workspace({
            "pkg/a.py": "x = 1\n",
            "pkg/b.py": "y = 1\n",
            "tests/test_a.py": "def test_a():\n    pass\n",
            "package.json": json.dumps({"scripts": {"test": "karma"}}),
            ".sage_baseline_tests.json": json.dumps({
                "tests/test_a.py": {}, "tests/test_new.py": {}, "TestGoName": {}, "TestEOL/Alpine_3.11_supported": {},
            }),
        })
        self.commands = []

    def tearDown(self):
        remove_workspace(self.root)

    def _probe(self, answers):
        """Probe with scripted ``(exit_code, output)`` answers, one per command."""
        queue = list(answers)

        def _run(command):
            self.commands.append(command)
            return queue.pop(0)

        return probe_room(self.root, EVAL, {}, run=_run)

    def test_third_form_is_kept_when_the_first_two_fail(self):
        facts = self._probe([(4, "unrecognized arguments"), (3, "INTERNALERROR"), (0, "1 test collected in 0.01s")])
        self.assertEqual(facts["test_command"], PYTEST_FORMS[2])
        self.assertTrue(all("--collect-only -q tests/test_a.py" in command for command in self.commands))
        text = render_room_facts(facts, EVAL)
        self.assertIn("Tests collect with: %s tests/test_a.py" % PYTEST_FORMS[2], text)
        self.assertIn("not present yet: tests/test_new.py", text)
        self.assertNotIn("TestGoName", text)
        self.assertNotIn("Alpine", text)
        self.assertNotIn("node_modules", text)

    def test_failure_is_stated_with_its_reason_only_when_every_form_finished(self):
        error = "E   ModuleNotFoundError: No module named 'pkg._ext'"
        facts = self._probe([(4, ""), (4, error), (2, "")])
        self.assertIn(
            "pytest does not collect tests/test_a.py here: ModuleNotFoundError: No module named 'pkg._ext'",
            render_room_facts(facts, EVAL),
        )
        facts = self._probe([(4, ""), (None, ""), (2, "")])
        self.assertIsNone(facts["tests_collect"])
        self.assertNotIn("pytest", render_room_facts(facts, EVAL))

    def test_import_roots_are_tried_last(self):
        os.makedirs(os.path.join(self.root, "lib"))
        facts = self._probe([(2, ""), (2, ""), (2, ""), (0, "3 tests collected in 0.1s")])
        self.assertEqual(facts["test_command"], 'PYTHONPATH=lib python3 -m pytest -o addopts=""')
        self.assertEqual(facts["collect_error"], "")

    def test_no_manifest_means_no_test_line_and_no_probe(self):
        os.remove(os.path.join(self.root, ".sage_baseline_tests.json"))
        facts = self._probe([])
        self.assertEqual(self.commands, [])
        self.assertNotIn("Tests collect", render_room_facts(facts, EVAL))

    def test_block_is_capped_and_interactive_omits_jail_lines(self):
        facts = self._probe([(0, "1 test collected")])
        facts["tests_present"] = ["tests/" + "x" * 300 + "_%d.py" % number for number in range(9)]
        self.assertLessEqual(len(render_room_facts(facts, EVAL)), BLOCK_MAX_CHARS)
        text = render_room_facts(facts, policy_for({"profile": "interactive"}))
        self.assertNotIn("No network", text)


class RoomSessionTests(unittest.TestCase):
    """The block reaches the system prefix, and the switch removes it."""

    def _turn(self, **config):
        root = make_workspace({"TASK.md": "t\n", "solution.py": "pass\n"})
        try:
            session, chat, events = make_session(root, [
                reply(calls=[("write", {"path": "solution.py", "content": "x = 1\n"})]), reply("Done."),
            ], profile="eval", **config)
            session.run_turn("go")
        finally:
            remove_workspace(root)
        return chat.requests[0]["messages"][0]["content"], events

    def test_facts_are_in_the_prefix_and_on_the_close_event(self):
        prefix, events = self._turn()
        self.assertIn("## This workspace (checked by the harness just now)", prefix)
        self.assertIn("Only solution.py is graded.", prefix)
        self.assertEqual(len(events_of(events, "hotfix_neo_room")), 1)
        self.assertIn("room_probe_s", events_of(events, "hotfix_neo_close")[0])

    def test_switch_off_leaves_the_prefix_alone(self):
        prefix, events = self._turn(neo_room_facts=False)
        self.assertNotIn("checked by the harness", prefix)
        self.assertEqual(events_of(events, "hotfix_neo_room"), [])


if __name__ == "__main__":
    unittest.main()
