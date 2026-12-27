"""The ``extras`` seam: added tools, suspension, checkpoints, and old tool names."""

import os
import unittest

from hotfix_harness.neo.context import build_system_prefix

from tests.neo_fixtures import make_session, make_workspace, remove_workspace, reply


def _entry(name, run, mutating=False):
    """Return one extra tool entry in the seam's shape."""
    schema = {
        "type": "function",
        "function": {"name": name, "description": name, "parameters": {"type": "object", "properties": {}}},
    }
    return {"schema": schema, "run": run, "mutating": mutating}


def _ok(text, **more):
    """Return a successful tool outcome with any extra keys."""
    outcome = {"text": text, "is_error": False, "error_code": "", "exit_code": None, "job_id": ""}
    outcome.update(more)
    return outcome


class SeamTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"a.py": "A = 1\n"})

    def tearDown(self):
        remove_workspace(self.root)

    def _source(self):
        """Return the current text of ``a.py``."""
        with open(os.path.join(self.root, "a.py"), encoding="utf-8") as handle:
            return handle.read()

    def test_extra_tools_follow_the_kernel_tools_and_read_only_modes_drop_mutating_ones(self):
        entries = [_entry("lookup", lambda ctx, args: _ok("found")), _entry("change", lambda ctx, args: _ok("ok"), True)]
        session, chat, _events = make_session(self.root, [reply("a"), reply("b")])
        session.extras["tools"] = lambda agent, mode: entries
        session.run_turn("x")
        session.set_mode("ask")
        session.run_turn("y")
        self.assertEqual(chat.requests[0]["tools"][-2:], ["lookup", "change"])
        self.assertEqual(chat.requests[1]["tools"][-1], "lookup")
        self.assertNotIn("change", chat.requests[1]["tools"])

    def test_suspending_tool_ends_the_turn_and_the_answer_resumes_it(self):
        ask = _entry("ask_user", lambda ctx, args: _ok("Asked.", suspend=True, question="Which color?"))

        def _run(ctx, args):
            session.memory.suspend("question", {"kind": "question"})
            return ask["run"](ctx, args)

        session, chat, _events = make_session(self.root, [reply(calls=[("ask_user", {})]), reply("Painted.")])
        session.extras["tools"] = lambda agent, mode: [dict(ask, run=_run)]
        session.extras["resume"] = lambda text: "answer: " + text
        first = session.run_turn("Paint it")
        self.assertTrue(first["suspended"])
        self.assertNotIn("Stopped before finishing", first["reply"])
        second = session.run_turn("blue")
        self.assertFalse(second["suspended"])
        self.assertFalse(session.memory.is_suspended())
        sent = [message["content"] for message in chat.requests[-1]["messages"]]
        self.assertIn("I asked: Which color?", sent)
        self.assertEqual(sent[-1], "answer: blue")

    def test_checkpoint_runs_once_before_the_first_change(self):
        calls = []
        script = [
            reply(calls=[("file_read", {"path": "a.py"})]),
            reply(calls=[("file_edit", {"path": "a.py", "old": "A = 1", "new": "A = 2"})]),
            reply(calls=[("file_edit", {"path": "a.py", "old": "A = 2", "new": "A = 3"})]),
            reply("done"),
        ]
        session, _chat, _events = make_session(self.root, script)
        session.extras["checkpoint"] = lambda reason: calls.append(self._source())
        session.run_turn("x")
        self.assertEqual(calls, ["A = 1\n"])

    def test_old_tool_names_still_work(self):
        script = [reply(calls=[("edit", {"path": "a.py", "old": "A = 1", "new": "A = 2"})]), reply("done")]
        session, chat, _events = make_session(self.root, script)
        session.run_turn("x")
        self.assertEqual(self._source(), "A = 2\n")
        sent = chat.requests[-1]["messages"]
        names = [call["function"]["name"] for message in sent for call in message.get("tool_calls") or []]
        self.assertEqual(names, ["file_edit"])

    def test_both_instruction_files_are_read_and_a_cut_file_says_so(self):
        with open(os.path.join(self.root, "AGENTS.md"), "w", encoding="utf-8") as handle:
            handle.write("alpha " * 5000)
        with open(os.path.join(self.root, "CLAUDE.md"), "w", encoding="utf-8") as handle:
            handle.write("beta")
        prefix = build_system_prefix(self.root)
        self.assertIn("Project instructions (CLAUDE.md)", prefix)
        self.assertIn("[truncated at 24000 of 30000 characters", prefix)


if __name__ == "__main__":
    unittest.main()
