"""Window actions the agent requests with ``hotfix app``, and file-manager helpers."""

import io
import os
import tempfile
import unittest
from unittest import mock

from hotfix_coder.app_actions import (
    APP_ACTION_IDS,
    request_action,
    run_app_cli,
    take_actions,
)


class AppActionFileTests(unittest.TestCase):
    """``request_action`` writes one file; ``take_actions`` reads and deletes it."""

    def test_request_then_take_returns_the_action_and_clears_the_folder(self):
        with tempfile.TemporaryDirectory() as home:
            path = request_action("win1", "save-chat", "", home_dir=home)
            self.assertTrue(os.path.isfile(path))
            rows = take_actions("win1", home_dir=home)
            self.assertEqual(rows, [{"id": "save-chat", "arg": ""}])
            self.assertEqual(take_actions("win1", home_dir=home), [])
            self.assertEqual(os.listdir(os.path.dirname(path)), [])

    def test_take_keeps_oldest_first_and_skips_a_damaged_file(self):
        with tempfile.TemporaryDirectory() as home:
            request_action("win1", "history", "", home_dir=home)
            request_action("win1", "theme", "arcade", home_dir=home)
            folder = os.path.join(home, "app-actions", "win1")
            bad = os.path.join(folder, "000-bad.json")
            with open(bad, "w", encoding="utf-8") as handle:
                handle.write("{")
            rows = take_actions("win1", home_dir=home)
            self.assertEqual(
                rows,
                [{"id": "history", "arg": ""}, {"id": "theme", "arg": "arcade"}],
            )


class AppCliTests(unittest.TestCase):
    """``hotfix app`` validates the id, writes a request, and prints one line."""

    def test_known_action_writes_a_request_and_exits_zero(self):
        with tempfile.TemporaryDirectory() as home:
            out = io.StringIO()
            err = io.StringIO()
            code = run_app_cli(
                ["rename", "Release notes"],
                home_dir=home,
                client_id="win1",
                out=out,
                err=err,
            )
            self.assertEqual(code, 0)
            self.assertEqual(out.getvalue(), "Requested rename Release notes.\n")
            self.assertEqual(
                take_actions("win1", home_dir=home),
                [{"id": "rename", "arg": "Release notes"}],
            )

    def test_unknown_action_prints_the_valid_ids_and_exits_two(self):
        out = io.StringIO()
        err = io.StringIO()
        code = run_app_cli(["not-a-real-action"], out=out, err=err)
        self.assertEqual(code, 2)
        self.assertIn("unknown action", err.getvalue())
        self.assertIn("save-chat", err.getvalue())

    def test_action_ids_match_the_menu_registry_plus_theme(self):
        from hotfix_coder.neo_v7.tokens import APP_ACTIONS

        registry = [row["id"] for row in APP_ACTIONS]
        self.assertEqual(set(APP_ACTION_IDS) - {"theme"}, set(registry))
        self.assertIn("theme", APP_ACTION_IDS)


class RevealFileTests(unittest.TestCase):
    """``reveal_in_file_manager`` starts the platform opener and returns False on failure."""

    def test_missing_path_returns_false(self):
        from hotfix_coder.neo_v7.kit import reveal_in_file_manager

        self.assertFalse(reveal_in_file_manager("/no/such/hotfix-file-xyz"))

    def test_macos_selects_the_file(self):
        from hotfix_coder.neo_v7 import kit

        with tempfile.NamedTemporaryFile() as handle:
            with mock.patch.object(kit.sys, "platform", "darwin"):
                with mock.patch.object(kit.subprocess, "Popen") as popen:
                    self.assertTrue(kit.reveal_in_file_manager(handle.name))
            popen.assert_called_once()
            args = popen.call_args[0][0]
            self.assertEqual(args[0], "open")
            self.assertEqual(args[1], "-R")
            self.assertEqual(args[2], os.path.abspath(handle.name))

    def test_full_file_path_joins_a_relative_name(self):
        from hotfix_coder.neo_v7.kit import full_file_path

        self.assertEqual(full_file_path("/tmp/notes.txt", "/work"), "/tmp/notes.txt")
        joined = full_file_path("notes.txt", "/work")
        self.assertTrue(joined.endswith("/notes.txt"))
        self.assertTrue(os.path.isabs(joined))


if __name__ == "__main__":
    unittest.main()
