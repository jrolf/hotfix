"""NEO-01E contract gate: restatement before the first local write, then a check that can fail."""

import os
import sys
import unittest

from hotfix_harness.neo.contract import extract_nouns, local_solution_label, restatement_covers
from hotfix_harness.neo.policy import policy_for

# The forge runs discovery from the build root (``-t .``), so the fixture module is found by path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply


TASK_BCB = """Process files from a dictionary by checking if the file exists.
The function should output with:
    copied_files (list): A list of full file paths that were copied.
Implement `task_func` in `solution.py` preserving the signature below:

```python
def task_func(kwargs, target_dir="non_none_files"):
```
"""

TASK_LCB = """# Synchronized Players
Find the minimum number of moves required to bring the two players to the same cell.
The input is given from Standard Input.
Print the answer.
Constraints
- N is an integer between 2 and 60, inclusive.
Write a standalone Python 3 program in `solution.py` that reads from standard input.
"""

RESTATEMENT = (
    "Keys are the file paths and values are the contents. "
    "The return type is a list of copied_files. "
    "The stated bound is none beyond the signature."
)

SOLUTION = "def task_func(kwargs, target_dir='non_none_files'):\n    return []\n"


def _local_workspace(task_text=TASK_BCB):
    """Return a temp local-task workspace with TASK.md and a stub solution.py."""
    return make_workspace({
        "TASK.md": task_text,
        "solution.py": "def task_func(kwargs, target_dir='non_none_files'):\n    pass\n",
    })


class NounTests(unittest.TestCase):
    def test_extract_nouns_reads_signature_outputs_and_bound(self):
        nouns = extract_nouns(TASK_BCB)
        self.assertIn("task_func", nouns["signature"])
        self.assertIn("kwargs", nouns["inputs"])
        self.assertTrue(nouns["outputs"])
        lcb = extract_nouns(TASK_LCB)
        self.assertIn("stdin", lcb["inputs"])
        self.assertIn("60", lcb["bound"])

    def test_local_solution_label_ignores_a_multi_file_repo(self):
        root = make_workspace({
            "TASK.md": "Fix the bug in pkg/a.py and pkg/b.py.\n",
            "pkg/a.py": "A = 1\n",
            "pkg/b.py": "B = 2\n",
            "readme.md": "repo\n",
        })
        try:
            self.assertEqual(local_solution_label(root), "")
        finally:
            remove_workspace(root)

    def test_switch_defaults_on_and_config_can_turn_it_off(self):
        self.assertTrue(policy_for({"profile": "eval"})["contract_check"])
        self.assertFalse(policy_for({"profile": "eval", "neo_contract_check": False})["contract_check"])

    def test_restatement_requires_keys_values_return_and_bound(self):
        state = {"nouns": extract_nouns(TASK_BCB)}
        self.assertFalse(restatement_covers("I will write the function now.", state))
        self.assertTrue(restatement_covers(RESTATEMENT, state))

    def test_lcb_restatement_does_not_require_keys_and_values(self):
        """Stdin tasks have no keys. Requiring those words blocked every Nemotron write."""
        state = {"nouns": extract_nouns(TASK_LCB)}
        text = (
            "The input is N on stdin. The program prints the minimum moves. "
            "The stated bound is N between 2 and 60."
        )
        self.assertTrue(restatement_covers(text, state))
        self.assertFalse(restatement_covers("I will write the function now.", state))


class ContractGateTests(unittest.TestCase):
    def tearDown(self):
        remove_workspace(self.root)

    def test_first_solution_write_is_blocked_until_restatement(self):
        self.root = _local_workspace()
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "solution.py", "content": SOLUTION})]),
            reply(RESTATEMENT),
            reply(calls=[("write", {"path": "solution.py", "content": SOLUTION})]),
            reply("Wrote the solution."),
            reply(calls=[("shell", {"command": "python3 -c \"import solution\"", "wait_s": 5})]),
            reply("Wrote task_func and imported solution."),
        ], profile="eval")
        result = session.run_turn("Implement task_func")
        first_tool = None
        for message in chat.requests[1]["messages"]:
            if message.get("role") == "tool":
                first_tool = message["content"]
                break
        self.assertIsNotNone(first_tool)
        self.assertIn("Restate keys versus values", first_tool)
        self.assertIn("task_func", first_tool)
        self.assertEqual(len(events_of(events, "hotfix_neo_contract_check")), 1)
        with open(os.path.join(self.root, "solution.py"), encoding="utf-8") as handle:
            self.assertIn("return []", handle.read())
        self.assertEqual(result["metrics"]["stop_reason"], "done")

    def test_third_refused_write_is_allowed_when_the_model_never_restates(self):
        """A tool-only model must not spend the whole trial on refused writes."""
        self.root = _local_workspace()
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "solution.py", "content": SOLUTION})]),
            reply(calls=[("write", {"path": "solution.py", "content": SOLUTION})]),
            reply(calls=[("write", {"path": "solution.py", "content": SOLUTION})]),
            reply(calls=[("shell", {"command": "python3 -c \"import solution\"", "wait_s": 5})]),
            reply("Wrote task_func and imported solution."),
        ], profile="eval")
        result = session.run_turn("Implement task_func")
        with open(os.path.join(self.root, "solution.py"), encoding="utf-8") as handle:
            self.assertIn("return []", handle.read())
        self.assertEqual(result["metrics"]["stop_reason"], "done")

    def test_done_is_blocked_until_a_check_ran(self):
        self.root = _local_workspace()
        session, chat, events = make_session(self.root, [
            reply(RESTATEMENT),
            reply(calls=[("write", {"path": "solution.py", "content": SOLUTION})]),
            reply("Done without checking."),
            reply(calls=[("shell", {"command": "python3 -c \"import solution\"", "wait_s": 5})]),
            reply("Imported solution after the reminder."),
        ], profile="eval")
        result = session.run_turn("Implement task_func")
        refused = False
        for request in chat.requests:
            for message in request["messages"]:
                if message.get("role") == "user" and "check that can fail" in str(message.get("content")):
                    refused = True
        self.assertTrue(refused)
        self.assertEqual(result["reply"], "Imported solution after the reminder.")
        self.assertEqual(result["metrics"]["stop_reason"], "done")

    def test_failing_check_reopens_the_contract(self):
        self.root = _local_workspace()
        session, chat, events = make_session(self.root, [
            reply(RESTATEMENT),
            reply(calls=[("write", {"path": "solution.py", "content": SOLUTION})]),
            reply(calls=[("shell", {"command": "python3 -c \"raise SystemExit(1)\"", "wait_s": 5})]),
            reply("Saw the failure."),
            reply("Still finishing."),
        ], profile="eval")
        result = session.run_turn("Implement task_func")
        notices = []
        for request in chat.requests:
            for message in request["messages"]:
                text = str(message.get("content") or "")
                if "check failed" in text and "Input nouns" in text:
                    notices.append(text)
        self.assertTrue(notices)
        close = events_of(events, "hotfix_neo_close")[0]
        self.assertTrue(close["check_failed_reopened"])
        self.assertEqual(result["metrics"]["stop_reason"], "done")

    def test_switch_off_restores_01a_write_and_done(self):
        self.root = _local_workspace()
        session, chat, events = make_session(self.root, [
            reply(calls=[("write", {"path": "solution.py", "content": SOLUTION})]),
            reply("Wrote solution.py."),
        ], profile="eval", neo_contract_check=False)
        result = session.run_turn("Implement task_func")
        self.assertEqual(result["reply"], "Wrote solution.py.")
        self.assertEqual(events_of(events, "hotfix_neo_contract_check"), [])
        with open(os.path.join(self.root, "solution.py"), encoding="utf-8") as handle:
            self.assertIn("return []", handle.read())
        close = events_of(events, "hotfix_neo_close")[0]
        self.assertFalse(close["check_failed_reopened"])


if __name__ == "__main__":
    unittest.main()
