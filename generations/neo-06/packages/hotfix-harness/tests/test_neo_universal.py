"""Universal 06 fixes: scratch folder wording, reply cap, and conductor prompt."""

import os
import tempfile
import unittest

from hotfix_harness.neo.context import load_prompt

from neo_fixtures import make_session, make_workspace, reply


class UniversalFixTests(unittest.TestCase):
    """The four universal fixes stay in the harness, not in a prompt sentence alone."""

    def test_outside_path_refusal_names_tmpdir(self):
        """A refused absolute path tells the agent to use a relative path or $TMPDIR."""
        root = make_workspace({"app.py": "x = 1\n"})
        scratch = tempfile.mkdtemp(prefix="neo-test-scratch-")
        old = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = scratch
        try:
            session, chat, events = make_session(
                root,
                [
                    reply(calls=[("shell", {"command": "cat /etc/passwd"})]),
                    reply("Could not read that path."),
                ],
                profile="eval",
            )
            session.run_turn("Read the password file")
            tool_text = ""
            for message in chat.requests[1]["messages"]:
                if message.get("role") == "tool":
                    tool_text += str(message.get("content") or "")
            self.assertIn("$TMPDIR", tool_text)
            self.assertIn("relative path", tool_text)
        finally:
            if old is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old

    def test_eval_allows_a_write_under_tmpdir(self):
        """Eval may write a scratch file under the private TMPDIR."""
        root = make_workspace({"app.py": "x = 1\n"})
        scratch = tempfile.mkdtemp(prefix="neo-test-scratch-")
        old = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = scratch
        try:
            session, chat, events = make_session(
                root,
                [
                    reply(calls=[("shell", {"command": "echo hi > \"$TMPDIR/scratch.txt\""})]),
                    reply("Wrote scratch."),
                ],
                profile="eval",
            )
            result = session.run_turn("Write a scratch file")
            self.assertTrue(os.path.isfile(os.path.join(scratch, "scratch.txt")))
            self.assertEqual(result["changed_files"], [])
        finally:
            if old is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old

    def test_eval_reply_cap_is_passed_on_the_model_call(self):
        """An eval session passes max_reply_tokens as the completion limit."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(root, [reply("Hello.")], profile="eval")
        session.run_turn("Say hello")
        self.assertEqual(chat.requests[0]["params"].get("max_tokens"), 10000)

    def test_interactive_reply_cap_is_unset(self):
        """An interactive session leaves the provider default in place."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(root, [reply("Hello.")], profile="interactive")
        session.run_turn("Say hello")
        self.assertFalse(chat.requests[0]["params"].get("max_tokens"))

    def test_conductor_prompt_does_not_teach_removed_plays(self):
        """The conductor frame no longer names race, scout, draft, or review as plays."""
        text = load_prompt("conductor").lower()
        self.assertNotIn("when to race", text)
        self.assertNotIn("when to scout", text)
        self.assertNotIn("when to draft", text)
        self.assertNotIn("play tools appear", text)


if __name__ == "__main__":
    unittest.main()
