"""NEO-02D acceptance lock: adopt, author, run, and reopen on a failing check."""

import json
import os
import sys
import unittest

from hotfix_harness.neo.acceptance_lock import load_acceptance_state, merge_protected
from hotfix_harness.neo.policy import policy_for
from hotfix_harness.neo.tools import run_tool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply, tool_ctx

PROBE_BODY = "import solution\nassert hasattr(solution, 'task_func')\n"


def _probe_path(root):
    """Return the probe path the harness will use for workspace ``root``.

    Unit-test workspaces live under the process TMPDIR, so the harness falls
    back to ``.neo_acceptance/``. A SAGE trial uses a private TMPDIR that does
    not contain the workspace, and the probe lives there.
    """
    scratch = os.environ.get("TMPDIR") or ""
    if scratch:
        real_scratch = os.path.realpath(scratch)
        real_root = os.path.realpath(root)
        if real_scratch != real_root and not real_root.startswith(real_scratch + os.sep):
            return os.path.join(real_scratch, "neo_acceptance_probe.py")
    return os.path.join(".neo_acceptance", "neo_acceptance_probe.py")

TASK_LOCAL = """Implement `task_func` in `solution.py` preserving:

```python
def task_func(x):
```
"""

SOLUTION_STUB = "def task_func(x):\n    pass\n"


class AcceptanceLockTests(unittest.TestCase):
    def tearDown(self):
        remove_workspace(self.root)

    def test_fake_repo_adopts_pytest_locks_test_and_runs_on_done(self):
        self.root = make_workspace({
            "calc.py": "def add(a, b):\n    return a\n",
            "tests/test_calc.py": "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
            ".sage_baseline_tests.json": json.dumps({"tests/test_calc.py": "deadbeef"}),
        })
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "calc.py", "content": "def add(a, b):\n    return a + b\n"})]),
            reply("Fixed add."),
        ], profile="eval")
        result = session.run_turn("Fix the failing test in tests/test_calc.py")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        locks = events_of(events, "hotfix_neo_acceptance_lock")
        self.assertEqual(len(locks), 1)
        self.assertEqual(locks[0]["source"], "existing")
        self.assertIn("tests/test_calc.py", " ".join(locks[0]["lock_paths"]))
        self.assertTrue(locks[0]["check_passed"])
        ctx = tool_ctx(self.root, profile="eval")
        acceptance = load_acceptance_state(self.root, ctx["policy"], {"profile": "eval"}, {"enabled": False}, ctx["env"])
        ctx["acceptance"] = acceptance
        ctx["protected"] = merge_protected(ctx["protected"], acceptance)
        blocked = run_tool(ctx, "edit", {
            "path": "tests/test_calc.py",
            "old": "assert add(1, 2) == 3",
            "new": "assert add(1, 2) == 9",
        })
        ctx["jobs"].close()
        self.assertTrue(blocked["is_error"])
        self.assertIn("locked", blocked["text"].lower())

    def test_local_authoring_blocks_product_write_until_probe_locked(self):
        self.root = make_workspace({
            "TASK.md": TASK_LOCAL,
            "solution.py": SOLUTION_STUB,
        })
        probe_path = _probe_path(self.root)
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "solution.py", "content": "def task_func(x):\n    return x\n"})]),
            reply(calls=[("write", {"path": probe_path, "content": PROBE_BODY})]),
            reply(calls=[("write", {"path": "solution.py", "content": "def task_func(x):\n    return x\n"})]),
            reply("Done."),
        ], profile="eval")
        result = session.run_turn("Implement task_func")
        refused = False
        for request in chat.requests:
            for message in request["messages"]:
                if message.get("role") == "tool" and "authoring" in str(message.get("content")).lower():
                    refused = True
        self.assertTrue(refused)
        locks = events_of(events, "hotfix_neo_acceptance_lock")
        self.assertEqual(len(locks), 1)
        self.assertEqual(locks[0]["source"], "authored")
        ctx = tool_ctx(self.root, profile="eval")
        state = load_acceptance_state(self.root, ctx["policy"], {"profile": "eval"}, {"enabled": False}, ctx["env"])
        state["source"] = "authored"
        state["enabled"] = True
        state["probe_label"] = probe_path
        state["lock_paths"] = [probe_path]
        probe_full = probe_path if os.path.isabs(probe_path) else os.path.join(self.root, probe_path)
        with open(probe_full, "rb") as handle:
            state["locked_bytes"] = {probe_path: handle.read()}
        ctx["acceptance"] = state
        ctx["protected"] = merge_protected(ctx["protected"], state)
        blocked = run_tool(ctx, "write", {"path": probe_path, "content": "print('tamper')\n"})
        ctx["jobs"].close()
        self.assertTrue(blocked["is_error"])

    def test_failing_check_reopens_the_turn(self):
        self.root = make_workspace({
            "TASK.md": TASK_LOCAL,
            "solution.py": SOLUTION_STUB,
            "calc.py": "def add(a, b):\n    return 0\n",
            "tests/test_calc.py": "from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
            ".sage_baseline_tests.json": json.dumps({"tests/test_calc.py": "x"}),
        })
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "calc.py", "content": "def add(a, b):\n    return 1\n"})]),
            reply("Still failing the locked test."),
        ], profile="eval")
        result = session.run_turn("Fix calc.py")
        reopened = False
        for request in chat.requests:
            for message in request["messages"]:
                text = str(message.get("content") or "")
                if "Acceptance check failed" in text and "reopen" in text:
                    reopened = True
        self.assertTrue(reopened)
        close = events_of(events, "hotfix_neo_close")[0]
        self.assertTrue(close.get("check_failed_reopened") or close.get("acceptance_check_failed_reopened"))

    def test_switch_off_restores_neo02_done_without_lock_events(self):
        self.root = make_workspace({
            "TASK.md": TASK_LOCAL,
            "solution.py": SOLUTION_STUB,
        })
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "solution.py", "content": "def task_func(x):\n    return x\n"})]),
            reply("Wrote solution."),
        ], profile="eval", neo_acceptance_lock=False)
        result = session.run_turn("Implement task_func")
        self.assertEqual(result["metrics"]["stop_reason"], "done")
        self.assertEqual(events_of(events, "hotfix_neo_acceptance_lock"), [])
        self.assertFalse(policy_for({"profile": "eval", "neo_acceptance_lock": False})["acceptance_lock"])


if __name__ == "__main__":
    unittest.main()