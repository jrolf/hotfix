"""Doubt-triggered branching: when a second starts, and when it does not."""

import os
import unittest

from neo_fixtures import events_of, make_session, make_workspace, reply


def _play_events(events, phase=None):
    """Return branch play events, optionally filtered by phase."""
    found = []
    for event in events_of(events, "hotfix_play"):
        if event.get("play") != "branch":
            continue
        if phase and event.get("phase") != phase:
            continue
        found.append(event)
    return found


class NeoBranchTests(unittest.TestCase):
    """A question never branches. Real work branches by threshold."""

    def test_a_question_never_branches_on_blaze(self):
        """A turn that writes nothing stays one agent even on Blaze."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [reply("The answer is 4.")],
            profile="eval",
            neo_profile="neo-06c",
            attempt_script=[reply("should not run")],
        )
        session.run_turn("What is 2+2?")
        self.assertEqual(_play_events(events, "started"), [])

    def test_blaze_branches_at_the_first_write(self):
        """Threshold 0.05 starts a second once the turn changes a file."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06c",
            attempt_script=[
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 3"})]),
                reply("Attempt changed app.py."),
            ],
            referee_script=[reply("VERDICT: A\nREASON: the first change is enough.")],
        )
        session.run_turn("Change app.py")
        started = _play_events(events, "started")
        self.assertTrue(started)
        self.assertEqual(started[0]["attempt"], 2)
        self.assertIn("copy_seconds", started[0])
        self.assertGreaterEqual(float(started[0]["copy_seconds"]), 0.0)

    def test_base_never_branches(self):
        """The base threshold is above 1, so a write does not start a second."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06",
            attempt_script=[reply("should not run")],
        )
        session.run_turn("Change app.py")
        self.assertEqual(_play_events(events, "started"), [])

    def test_the_second_starts_from_pristine_files(self):
        """The copy is restored to the turn-start bytes even after the primary wrote."""
        root = make_workspace({"app.py": "x = 1\n"})
        seen = {"text": ""}

        def attempt_read(messages):
            path = os.path.join(root, "app.py")
            # The attempt must not see the primary's write. Read from the
            # isolated copy by asking the attempt to report the file.
            return reply(calls=[("file_read", {"path": "app.py"})])

        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06c",
            attempt_script=[
                attempt_read,
                reply("saw the file"),
            ],
            referee_script=[reply("VERDICT: unsure\nREASON: checking the copy.")],
        )
        session.run_turn("Change app.py")
        started = _play_events(events, "started")
        self.assertTrue(started)
        attempt_chat = chat.attempt if hasattr(chat, "attempt") else None
        self.assertIsNotNone(attempt_chat)
        texts = []
        for request in attempt_chat.requests:
            for message in request["messages"]:
                texts.append(str(message.get("content") or ""))
        blob = "\n".join(texts)
        self.assertIn("x = 1", blob)
        self.assertNotIn("x = 2", blob)

    def test_the_second_does_not_change_the_real_workspace_while_it_runs(self):
        """An attempt write lands in the copy, not in the real tree, until reconcile."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06c",
            attempt_script=[
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 9"})]),
                reply("Attempt wrote 9."),
            ],
            referee_script=[reply("VERDICT: unsure\nREASON: keep the first.")],
        )
        session.run_turn("Change app.py")
        with open(os.path.join(root, "app.py"), "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("x = 2", text)
        self.assertNotIn("x = 9", text)

    def test_the_token_gate_blocks_a_branch(self):
        """When too little of the token budget remains, the branch is recorded as not affordable."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06c",
            trial_token_budget=50,
            attempt_script=[reply("should not run")],
        )
        session.run_turn("Change app.py")
        self.assertEqual(_play_events(events, "started"), [])
        self.assertTrue(_play_events(events, "not_affordable"))

    def test_sequential_branch_waits_until_the_primary_stops(self):
        """When branch_parallel is off, the second starts only after the primary finishes."""
        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})]),
                reply("Changed app.py."),
            ],
            profile="eval",
            neo_profile="neo-06c",
            neo_branch_parallel=False,
            attempt_script=[
                reply(calls=[("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 3"})]),
                reply("Attempt changed app.py."),
            ],
            referee_script=[reply("VERDICT: A\nREASON: the first change is enough.")],
        )
        session.run_turn("Change app.py")
        started = _play_events(events, "started")
        self.assertTrue(started)
        last_owner_at = None
        attempt_at = None
        for index, event in enumerate(events):
            if event.get("type") != "message_update":
                continue
            if event.get("agent_id") == "owner":
                last_owner_at = index
            if event.get("agent_id") == "attempt-2" and attempt_at is None:
                attempt_at = index
        self.assertIsNotNone(last_owner_at)
        self.assertIsNotNone(attempt_at)
        self.assertLess(last_owner_at, attempt_at)

    def test_an_unscoped_workspace_is_not_snapshotted(self):
        """A home-folder launch must not read the workspace into memory."""
        import hotfix_harness.plays.branch as branch

        root = make_workspace({"Pictures/huge.bin": "x" * 100})
        original = branch.is_unscoped_workspace
        branch.is_unscoped_workspace = lambda cwd=None: True
        try:
            self.assertEqual(branch.snapshot_block_reason(root), "unscoped workspace")
            self.assertIsNone(branch._snapshot(root))
        finally:
            branch.is_unscoped_workspace = original

    def test_attach_skips_the_snapshot_when_the_workspace_is_unscoped(self):
        """A greeting in an unscoped workspace leaves branching off and reads no files."""
        import hotfix_harness.plays.branch as branch

        root = make_workspace({"app.py": "x = 1\n"})
        session, chat, events = make_session(
            root,
            [reply("Hello.")],
            profile="interactive",
            neo_profile="neo-06b",
        )
        original = branch.is_unscoped_workspace
        branch.is_unscoped_workspace = lambda cwd=None: True
        try:
            result = session.run_turn("hello")
        finally:
            branch.is_unscoped_workspace = original
        started = _play_events(events, "started")
        self.assertEqual(started, [])
        self.assertEqual(result["reply"], "Hello.")

    def test_a_file_past_the_snapshot_cap_is_not_read_whole(self):
        """One oversized file makes the snapshot refuse rather than allocate it."""
        import hotfix_harness.plays.branch as branch

        root = make_workspace({"app.py": "x = 1\n"})
        huge = os.path.join(root, "blob.bin")
        with open(huge, "wb") as handle:
            handle.write(b"a" * (branch.SNAPSHOT_FILE_BYTES + 1))
        self.assertIsNone(branch._snapshot(root))


if __name__ == "__main__":
    unittest.main()
