"""Stop must always stop: ``SessionEngine.abort`` ends a turn stuck in a slow tool.

A person who presses Stop while an agent runs a long shell command expects the turn to
end within a few seconds, whether the command runs in the Strategist (monolithic mode)
or in a delegated specialist (hop 1). These tests start a turn whose tool call is
``sleep 60``, call ``abort()`` once the tool has started, and require an aborted
``hotfix_turn_result`` within ``ABORT_BUDGET_S`` seconds.

They also cover the recursive-scan guard: ``bash_scoped`` refuses ``grep -r`` (and
friends) rooted at ``/`` or the home directory, the runaway search that motivated it.

The fake model is the scripted conversation helper from the V4b suite; nothing here
touches a network or a real model.
"""

import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from test_v4b_conversation import ScriptedConversationLLM, _call, _final, _make_repo, _make_session, _verdict

from hotfix_harness.conversation import SessionEngine
from hotfix_harness.tools.bash_scoped import recursive_scan_refusal

# The shell command runs 60 seconds, so an abort that does not work takes 60.
# A budget a third of that separates "aborted" from "ran to the end" with room
# for a busy machine, where a tight 3 seconds failed for scheduling alone.
ABORT_BUDGET_S = 20.0
# Starting the turn is setup, not the abort claim. On a loaded machine the
# first tool event can take longer than the abort budget, and a 20 second
# start wait then fails before abort is even called.
TOOL_START_WAIT_S = 60.0
SLOW_COMMAND = "sleep 60"


class SlowShellLLM(ScriptedConversationLLM):
    """Scripted model whose builder runs ``sleep 60`` through ``bash_scoped``."""

    def _specialist_reply(self, role, messages):
        has_tool_result = any(m.get("role") == "tool" for m in messages)
        if role == "builder" and not has_tool_result:
            return _call("b_slow", "bash_scoped", {"command": SLOW_COMMAND, "timeout": 120})
        if role == "builder":
            return _verdict("completed", "Slept.")
        return super()._specialist_reply(role, messages)


DELEGATED_SCRIPT = [
    ("Run the slow job", [
        _call("s_slow", "delegate_task", {
            "verified_workflow": True,
            "assignments": [{
                "task_id": "T_slow",
                "role": "builder",
                "objective": "Run the slow job.",
                "allowed_paths": ["calc.py"],
            }],
        }),
        _final("Done."),
    ]),
]

MONOLITHIC_SCRIPT = [
    ("Run the slow job", [
        _call("m_slow", "bash_scoped", {"command": SLOW_COMMAND, "timeout": 120}),
        _final("Done."),
    ]),
]


class AbortReliabilityTests(unittest.TestCase):
    """``abort()`` ends a turn blocked in a slow shell command within the budget."""

    def setUp(self):
        self.repo = tempfile.TemporaryDirectory()
        _make_repo(self.repo.name)

    def tearDown(self):
        self.repo.cleanup()

    def _run_and_abort(self, llm, extra_config=None):
        """Submit the slow turn, abort once the shell tool starts, and return timing facts."""
        engine = SessionEngine(_make_session(self.repo.name, llm, extra_config=extra_config))
        tool_started = threading.Event()
        turn_done = threading.Event()
        results = []

        def listen(event):
            typ = str(event.get("type") or "")
            if typ == "tool_execution_start" and event.get("toolName") == "bash_scoped":
                tool_started.set()
            if typ == "hotfix_turn_result":
                results.append(event)
                turn_done.set()

        engine.add_listener(listen)
        engine.submit("Run the slow job")
        self.assertTrue(tool_started.wait(TOOL_START_WAIT_S), "the slow shell command never started")
        time.sleep(0.5)
        aborted_at = time.monotonic()
        engine.abort()
        finished = turn_done.wait(ABORT_BUDGET_S + 10.0)
        elapsed = time.monotonic() - aborted_at
        engine.wait_idle(5.0)
        return finished, elapsed, results

    def test_abort_stops_a_delegated_specialist_shell_command(self):
        finished, elapsed, results = self._run_and_abort(SlowShellLLM(DELEGATED_SCRIPT))
        self.assertTrue(finished, "no turn result after abort")
        self.assertLess(elapsed, ABORT_BUDGET_S, "abort took %.1fs" % elapsed)
        self.assertTrue(results[-1]["aborted"])

    def test_abort_stops_a_monolithic_strategist_shell_command(self):
        llm = SlowShellLLM(MONOLITHIC_SCRIPT)
        finished, elapsed, results = self._run_and_abort(llm, extra_config={"force_strategist_delegation": False})
        self.assertTrue(finished, "no turn result after abort")
        self.assertLess(elapsed, ABORT_BUDGET_S, "abort took %.1fs" % elapsed)
        self.assertTrue(results[-1]["aborted"])


class RecursiveScanGuardTests(unittest.TestCase):
    """Recursive scanners rooted at ``/`` or home are refused; scoped scans are allowed."""

    def setUp(self):
        self.home = os.path.expanduser("~")
        self.project = tempfile.mkdtemp()

    def test_refuses_scans_rooted_at_filesystem_root_or_home(self):
        refused = [
            "grep -r TODO /",
            "grep -R password ~",
            "grep -rn foo %s" % self.home,
            "rg secret /",
            "find / -name '*.py'",
            "find ~ -type f",
            "du -sh ~",
            "ls -R /",
            "cd ~ && grep -r foo .",
        ]
        for command in refused:
            self.assertTrue(recursive_scan_refusal(command, self.project), command)

    def test_root_less_scan_from_home_is_refused(self):
        self.assertTrue(recursive_scan_refusal("rg TODO", self.home))
        self.assertTrue(recursive_scan_refusal("grep -r TODO", self.home))

    def test_scoped_scans_are_allowed(self):
        allowed = [
            "grep -rn TODO src",
            "rg secret .",
            "find . -name '*.py'",
            "grep TODO /etc/hosts",
            "ls -la /",
            "du -sh build",
            "echo grep -r /",
        ]
        for command in allowed:
            self.assertEqual(recursive_scan_refusal(command, self.project), "", command)

    def test_refusal_points_to_the_grep_tool(self):
        message = recursive_scan_refusal("grep -r TODO /", self.project)
        self.assertIn("grep", message)
        self.assertIn("subpath", message.lower())


if __name__ == "__main__":
    unittest.main()
