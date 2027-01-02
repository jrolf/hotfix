"""Chat files, queues, leases, reply splitting, and pipe messages."""

import tempfile
import unittest

from hotfix_server import chats


class ChatTests(unittest.TestCase):
    """Conversation files stay inside a temporary home."""

    def test_save_load_and_session_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            chat = chats.save_chat({
                "bot_id": "1",
                "chat_id": "9",
                "title": "Ada",
                "member": {"user_id": 42, "name": "Ada"},
            }, tmp)
            loaded = chats.load_chat("1", "9", tmp)
            self.assertEqual(loaded["title"], "Ada")
            self.assertEqual(chats.session_id(loaded), "tg-1-9-0")
            self.assertEqual(len(chats.list_chats("1", tmp)), 1)
            chats.append_message("1", "9", {"update_id": 1, "text": "hi"}, tmp)
            chats.append_turn("1", "9", {"ts": 50, "state": "succeeded"}, tmp)
            chats.append_turn("1", "9", {"ts": 150, "state": "failed"}, tmp)
            recent = chats.recent_turns("1", "9", 100, tmp)
            self.assertEqual(len(recent), 1)
            self.assertEqual(recent[0]["state"], "failed")

    def test_queue_depth_counts_waiting_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            from hotfix_server import bots

            bots.save_bot({"id": "1", "username": "b"}, tmp)
            chats.save_chat({"bot_id": "1", "chat_id": "9"}, tmp)
            chats.enqueue("1", "9", {"text": "a"}, 5, tmp)
            chats.enqueue("1", "9", {"text": "b"}, 5, tmp)
            self.assertEqual(chats.queue_depth(tmp), 2)

    def test_queue_respects_the_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(chats.enqueue("1", "9", {"text": "a"}, 2, tmp))
            self.assertTrue(chats.enqueue("1", "9", {"text": "b"}, 2, tmp))
            self.assertFalse(chats.enqueue("1", "9", {"text": "c"}, 2, tmp))
            self.assertEqual(chats.dequeue("1", "9", tmp)["text"], "a")
            self.assertEqual(len(chats.queue("1", "9", tmp)), 1)

    def test_lease_expires_after_sixty_seconds(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(chats.lease_holder("1", "9", 100, tmp), "server")
            chats.take_lease("1", "9", "coder:win", 100, tmp)
            self.assertEqual(chats.lease_holder("1", "9", 150, tmp), "coder:win")
            self.assertEqual(chats.lease_holder("1", "9", 161, tmp), "server")
            chats.release_lease("1", "9", tmp)
            self.assertEqual(chats.lease_holder("1", "9", 200, tmp), "server")

    def test_split_reply_uses_blank_lines_then_hard_cuts(self):
        parts = chats.split_reply("one\n\ntwo", limit=4096)
        self.assertEqual(parts, ["one\n\ntwo"])
        long_line = "x" * 20
        parts = chats.split_reply(long_line, limit=8, max_parts=10)
        self.assertEqual(parts, ["x" * 8, "x" * 8, "x" * 4])
        many = "\n\n".join(["paragraph-%s" % index for index in range(12)])
        parts = chats.split_reply(many, limit=16, max_parts=10)
        self.assertEqual(len(parts), 10)
        self.assertTrue(parts[-1].endswith(chats.CUT_LINE))

    def test_pipe_messages_have_the_named_shapes(self):
        turn = chats.turn_message("t1", "hello", 600, True)
        self.assertEqual(turn["kind"], "turn")
        self.assertTrue(turn["first"])
        self.assertEqual(chats.stop_message()["kind"], "stop")
        self.assertEqual(chats.exit_message()["kind"], "exit")
        result = chats.result_message("t1", "succeeded", "ok", "", 0.1, [], "m", "h")
        self.assertEqual(result["state"], "succeeded")
        self.assertFalse(result["reset_session"])
