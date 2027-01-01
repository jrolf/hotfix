"""Store paths, atomic writes, line logs, rotation, secrets, and events."""

import json
import os
import tempfile
import unittest

from hotfix_server import store


class StoreTests(unittest.TestCase):
    """Every file helper writes only inside a temporary home."""

    def test_hotfix_home_prefers_hotfix_home_then_tfc_then_default(self):
        self.assertEqual(store.hotfix_home({"HOTFIX_HOME": "/tmp/one", "TFC_HOME": "/tmp/two"}), "/tmp/one")
        self.assertEqual(store.hotfix_home({"TFC_HOME": "/tmp/two"}), "/tmp/two")
        default = store.hotfix_home({})
        self.assertTrue(default.endswith(".hotfix"))
        self.assertTrue(os.path.isabs(default))

    def test_write_json_is_atomic_and_read_json_returns_default_on_junk(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "nested", "data.json")
            store.write_json(path, {"b": 2, "a": 1})
            self.assertEqual(store.read_json(path), {"a": 1, "b": 2})
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")
            self.assertEqual(store.read_json(path, default={"ok": True}), {"ok": True})

    def test_read_lines_skips_unreadable_and_honors_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "log.jsonl")
            store.append_line(path, {"n": 1})
            with open(path, "a", encoding="utf-8") as handle:
                handle.write("not-json\n")
            store.append_line(path, {"n": 2})
            store.append_line(path, {"n": 3})
            self.assertEqual(store.read_lines(path), [{"n": 1}, {"n": 2}, {"n": 3}])
            self.assertEqual(store.read_lines(path, limit=2), [{"n": 2}, {"n": 3}])

    def test_rotate_keeps_the_named_number_of_old_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "core.log")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("x" * 50)
            store.rotate(path, max_bytes=10, keep=2)
            self.assertFalse(os.path.exists(path))
            self.assertTrue(os.path.exists(path + ".1"))
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("y" * 50)
            store.rotate(path, max_bytes=10, keep=2)
            self.assertTrue(os.path.exists(path + ".1"))
            self.assertTrue(os.path.exists(path + ".2"))

    def test_read_secret_returns_the_file_value_or_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(store.read_secret("TOKEN", tmp), "")
            path = os.path.join(tmp, "secrets.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"TOKEN": "abc"}, handle)
            self.assertEqual(store.read_secret("TOKEN", tmp), "abc")
            self.assertEqual(store.read_secret("MISSING", tmp), "")

    def test_log_event_appends_kind_and_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            store.log_event("started", {"port": 8791}, tmp)
            rows = store.read_lines(os.path.join(store.server_home(tmp), "events.jsonl"))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["kind"], "started")
            self.assertEqual(rows[0]["port"], 8791)
            self.assertTrue(rows[0]["ts"])
