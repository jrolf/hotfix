"""Workspace cache: breadth-first map, caps, and a turn that never waits."""

import os
import time
import unittest

from hotfix_harness.neo import workspace_cache
from hotfix_harness.neo.tools import tool_read
from hotfix_harness.neo.workspace_cache import WorkspaceCache, walk_workspace
from neo_fixtures import make_session, make_workspace, remove_workspace, reply


class WorkspaceCacheTests(unittest.TestCase):
    """The cache maps the top of the tree first and never blocks a turn."""

    def tearDown(self):
        """Drop any temp workspace created by a test."""
        root = getattr(self, "root", None)
        if root:
            remove_workspace(root)

    def test_breadth_first_records_a_top_level_file_before_a_nested_file(self):
        """Depth 0 is mapped before anything buried in a child folder."""
        self.root = make_workspace({
            "top.py": "top = 1\n",
            "nested/deep.py": "deep = 1\n",
        })
        cache = WorkspaceCache()
        cache.start(self.root)
        self.assertTrue(cache.wait(1.0))
        order = cache.paths()
        self.assertIn("top.py", order)
        self.assertIn("nested/deep.py", order)
        self.assertLess(order.index("top.py"), order.index("nested/deep.py"))
        cache.stop()

    def test_an_oversized_file_is_mapped_with_its_size_and_not_read(self):
        """A file of 10 MB or more stays on disk. The map still records the size."""
        self.root = make_workspace({"app.py": "x = 1\n"})
        huge = os.path.join(self.root, "blob.bin")
        size = workspace_cache.CACHE_FILE_BYTES
        with open(huge, "wb") as handle:
            handle.write(b"a" * size)
        found = walk_workspace(self.root)
        record = found["blob.bin"]
        self.assertTrue(record["oversized"])
        self.assertEqual(record["size"], size)
        self.assertIsNone(record["body"])
        self.assertEqual(found["app.py"]["body"], b"x = 1\n")

    def test_the_walk_stops_at_the_file_count_cap(self):
        """Once the memory-contributing file count is reached, later files are left unmapped."""
        self.root = make_workspace({
            "a.py": "a\n",
            "b.py": "b\n",
            "c.py": "c\n",
        })
        original = workspace_cache.CACHE_FILE_COUNT
        workspace_cache.CACHE_FILE_COUNT = 2
        try:
            status = {"complete": True, "stopped": ""}
            found = walk_workspace(self.root, status=status)
        finally:
            workspace_cache.CACHE_FILE_COUNT = original
        bodies = [rel for rel, record in found.items() if not record.get("oversized")]
        self.assertEqual(len(bodies), 2)
        self.assertFalse(status["complete"])
        self.assertEqual(status["stopped"], "file count")

    def test_the_walk_stops_at_the_byte_cap(self):
        """Once cached bodies reach the byte cap, the walk stops."""
        self.root = make_workspace({
            "a.py": "12345",
            "b.py": "67890",
        })
        original = workspace_cache.CACHE_TOTAL_BYTES
        workspace_cache.CACHE_TOTAL_BYTES = 6
        try:
            status = {"complete": True, "stopped": ""}
            found = walk_workspace(self.root, status=status)
        finally:
            workspace_cache.CACHE_TOTAL_BYTES = original
        bodies = [rel for rel, record in found.items() if not record.get("oversized")]
        self.assertEqual(len(bodies), 1)
        self.assertFalse(status["complete"])
        self.assertEqual(status["stopped"], "byte cap")

    def test_a_turn_returns_while_the_cache_walk_is_still_running(self):
        """A greeting does not wait for the cache thread."""
        self.root = make_workspace({"app.py": "x = 1\n"})
        original = workspace_cache.walk_workspace

        def slow_walk(root, cancel_event=None, on_file=None, status=None):
            time.sleep(0.4)
            return original(root, cancel_event=cancel_event, on_file=on_file, status=status)

        workspace_cache.walk_workspace = slow_walk
        session = None
        try:
            session, chat, events = make_session(
                self.root,
                [reply("Hello.")],
                profile="interactive",
                neo_profile="neo-06b",
            )
            started = time.time()
            result = session.run_turn("hello")
            elapsed = time.time() - started
            self.assertEqual(result["reply"], "Hello.")
            self.assertLess(elapsed, 0.35)
            self.assertFalse(session.workspace_cache.done)
        finally:
            workspace_cache.walk_workspace = original
            if session is not None:
                session.close()

    def test_file_read_works_when_the_cache_is_empty(self):
        """A cache miss reads the live file. Tools never wait for the map."""
        self.root = make_workspace({"app.py": "print(1)\n"})
        ctx = {
            "policy": {"confine_to_workspace": False, "name": "interactive"},
            "cwd": self.root,
            "agent": {"ledger": {"files_read": []}},
        }
        outcome = tool_read(ctx, {"path": "app.py"})
        self.assertFalse(outcome.get("is_error"))
        self.assertIn("print(1)", outcome.get("text") or "")

    def test_start_walks_the_new_folder_after_a_workspace_switch(self):
        """Pointing the cache at a new folder maps that folder, not the old one."""
        self.root = make_workspace({"old.py": "old\n"})
        other = make_workspace({"new.py": "new\n"})
        cache = WorkspaceCache()
        try:
            cache.start(self.root)
            self.assertTrue(cache.wait(1.0))
            self.assertIn("old.py", cache.paths())
            cache.start(other)
            self.assertTrue(cache.wait(1.0))
            self.assertEqual(cache.cwd, os.path.realpath(other))
            self.assertIn("new.py", cache.paths())
            self.assertNotIn("old.py", cache.paths())
        finally:
            cache.stop()
            remove_workspace(other)


if __name__ == "__main__":
    unittest.main()
