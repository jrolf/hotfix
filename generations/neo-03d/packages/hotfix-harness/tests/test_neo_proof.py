"""NEO-03D shadow proof: what becomes a candidate, how it is classified, and that nobody sees it."""

import os
import subprocess
import sys
import unittest

from hotfix_harness.neo.proof import is_reproduction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import events_of, make_session, make_workspace, remove_workspace, reply

BUG = "def add(a, b):\n    return a\n"
FIX = "def add(a, b):\n    return a + b\n"
REPRO = "from calc import add\nassert add(1, 2) == 3\n"


class ReproductionShapeTests(unittest.TestCase):
    """Which commands count as a reproduction."""

    def test_shapes(self):
        self.assertTrue(is_reproduction("python3 repro.py", {"repro.py"}))
        self.assertTrue(is_reproduction("cd sub && python -c 'import x'", set()))
        self.assertTrue(is_reproduction("python3 - <<'EOF'\nimport x\nEOF", set()))
        self.assertTrue(is_reproduction("cat > t.py <<'EOF'\nimport x\nEOF\npython t.py", set()))
        self.assertFalse(is_reproduction("python3 setup.py build", {"repro.py"}))
        self.assertFalse(is_reproduction("python3 -m pytest tests/test_a.py", {"test_a.py"}))
        self.assertFalse(is_reproduction("grep -n add calc.py", {"calc.py"}))


class ProofSessionTests(unittest.TestCase):
    """The recorder inside a scripted turn on a tiny repository."""

    def setUp(self):
        self.root = make_workspace({"calc.py": BUG, "other.py": "x = 1\n", "tests/test_calc.py": REPRO})
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"], cwd=self.root, check=True)

    def tearDown(self):
        remove_workspace(self.root)

    def _turn(self, calls, **config):
        script = [reply(calls=[call]) for call in calls] + [reply("Done.")]
        session, chat, events = make_session(self.root, script, profile="eval", neo_force_clones=False, **config)
        session.run_turn("fix add")
        return chat, events_of(events, "hotfix_neo_proof")

    def test_failing_script_that_passes_after_the_fix_is_fixed(self):
        _, records = self._turn([
            ("write", {"path": "repro.py", "content": REPRO}),
            ("shell", {"command": "python3 repro.py"}),
            ("write", {"path": "calc.py", "content": FIX}),
        ])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "fixed")
        self.assertEqual((records[0]["before_exit"], records[0]["after_exit"]), (1, 0))
        self.assertIn("AssertionError", records[0]["before_tail"])

    def test_wrong_fix_is_still_failing(self):
        _, records = self._turn([
            ("shell", {"command": "python3 -c 'from calc import add; assert add(1, 2) == 3'"}),
            ("write", {"path": "calc.py", "content": BUG + "# touched\n"}),
        ])
        self.assertEqual(records[0]["status"], "still_failing")

    def test_failure_after_an_edit_is_not_a_candidate(self):
        _, records = self._turn([
            ("shell", {"command": "echo '# x' >> calc.py"}),
            ("shell", {"command": "python3 -c 'raise SystemExit(1)'"}),
        ])
        self.assertEqual(records[0]["status"], "none")

    def test_agent_messages_are_the_same_with_the_switch_off(self):
        calls = [
            ("shell", {"command": "python3 -c 'raise SystemExit(1)'"}),
            ("write", {"path": "calc.py", "content": FIX}),
        ]
        on_chat, on_records = self._turn(calls)
        subprocess.run(["git", "checkout", "-q", "."], cwd=self.root, check=True)
        off_chat, off_records = self._turn(calls, neo_proof_shadow=False)
        self.assertEqual(off_records, [])
        self.assertEqual(len(on_records), 1)

        def _roles_and_calls(chat):
            shape = []
            for message in chat.requests[-1]["messages"][1:]:
                shape.append((message["role"], str(message.get("content")).split(" in ")[0]))
            return shape

        self.assertEqual(_roles_and_calls(on_chat), _roles_and_calls(off_chat))


class ProofSingleFileTests(unittest.TestCase):
    """A from-scratch task never yields a candidate."""

    def test_single_file_workspace_records_none(self):
        root = make_workspace({"TASK.md": "t\n", "solution.py": "pass\n"})
        try:
            session, _, events = make_session(root, [
                reply(calls=[("shell", {"command": "python3 -c 'raise SystemExit(1)'"})]),
                reply(calls=[("write", {"path": "solution.py", "content": "x = 1\n"})]),
                reply("Done."),
            ], profile="eval")
            session.run_turn("go")
        finally:
            remove_workspace(root)
        self.assertEqual(events_of(events, "hotfix_neo_proof")[0]["status"], "none")


if __name__ == "__main__":
    unittest.main()
