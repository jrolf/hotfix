"""Tests for live TFC version switching and the credentials backend (no UI, no network).

Covers ``tfc.config.list_tfc_harnesses`` / ``normalize_harness_id``, ``SessionEngine.switch_harness``
and the ``/harness`` slash command, the exec argv in ``tfc.__main__``, secret precedence
(``secrets.json`` beats the environment), ``$VAR`` discovery in ``mcp.json``, the redacted credential
rows, and web-search provider selection. The full-screen pickers are tested in ``test_v4b_interface``.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from tests.conversation_fixtures import CONVERSATION_SCRIPT, PLAN_SCRIPT, ScriptedConversationLLM, _make_repo, _make_session
from hotfix_harness.session_factory import switch_argv
from hotfix_harness.config import list_tfc_harnesses, normalize_harness_id
from hotfix_harness import HARNESS_ID
from hotfix_harness.generations import default_generation_id, load_registry


def _other_generation():
    """Return a registered generation that is neither running nor the default.

    The suite also runs inside each generation's own tree (the release gate
    tests every branch), so the target cannot be a fixed id like ``hfx-v7b``.
    """
    for row in load_registry()["generations"]:
        if row["id"] not in (HARNESS_ID, default_generation_id()):
            return row["id"]
    return "hfx-v7z"
from hotfix_harness.conversation import SessionEngine
from hotfix_harness.sovereignty.credentials import (
    clear_credential,
    credentials_help_text,
    describe_credentials,
    discover_mcp_slots,
    save_credential,
)
from hotfix_harness.sovereignty.secrets import get_secret, resolve_secret_with_source, set_secret
from hotfix_harness.tools.web import pick_search_provider


def _make_build(projects_dir, name, conversational=True):
    """Create a fake ``projects/<name>`` that looks runnable (launcher, venv python, TUI client)."""
    root = os.path.join(projects_dir, name)
    for rel in ("bin", os.path.join(".venv", "bin"), os.path.join("tfc", "tui"), "hotfix_coder"):
        os.makedirs(os.path.join(root, rel), exist_ok=True)
    launcher = os.path.join(root, "bin", "hotfix")
    with open(launcher, "w", encoding="utf-8") as handle:
        handle.write("#!/bin/sh\n")
    os.chmod(launcher, 0o755)
    open(os.path.join(root, ".venv", "bin", "python"), "w").close()
    if conversational:
        open(os.path.join(root, "hotfix_coder", "interface.py"), "w").close()
    return root


class HarnessDiscoveryTests(unittest.TestCase):
    def test_lists_only_conversational_builds_oldest_first_and_marks_active(self):
        with tempfile.TemporaryDirectory() as projects:
            _make_build(projects, "tf-coder-v4c")
            active = _make_build(projects, "tf-coder-v4b")
            _make_build(projects, "tf-coder-v3c", conversational=False)
            os.makedirs(os.path.join(projects, "mini-agent"))
            rows = list_tfc_harnesses(projects_dir=projects, active_root=active)
            self.assertEqual([row["id"] for row in rows], ["tfc-v4b", "tfc-v4c"])
            self.assertEqual([row["active"] for row in rows], [True, False])
            self.assertTrue(rows[1]["bin"].endswith("tf-coder-v4c/bin/hotfix"))

    def test_normalize_harness_id(self):
        self.assertEqual(normalize_harness_id("V4c"), "tfc-v4c")
        self.assertEqual(normalize_harness_id("tf-coder-v4b"), "tfc-v4b")
        self.assertEqual(normalize_harness_id("tfc-v4b"), "tfc-v4b")
        self.assertEqual(normalize_harness_id(""), default_generation_id())
        self.assertEqual(normalize_harness_id("LATEST"), default_generation_id())

    def test_switch_argv_resumes_only_a_saved_session(self):
        pending = {"bin": "/x/bin/hotfix", "session_id": "s1", "mode": "plan"}
        self.assertEqual(
            switch_argv(pending, "/w"),
            ["/x/bin/hotfix", "--cwd", "/w", "--session-mode", "plan", "--resume", "s1"],
        )
        pending["session_id"] = ""
        self.assertNotIn("--resume", switch_argv(pending, "/w"))


class EngineSwitchTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._repo = tempfile.TemporaryDirectory()
        self._saved_hotfix_home = os.environ.get("HOTFIX_HOME")
        self._saved_home = os.environ.get("TFC_HOME")
        os.environ["HOTFIX_HOME"] = self._home.name
        os.environ["TFC_HOME"] = self._home.name
        _make_repo(self._repo.name)

    def tearDown(self):
        if self._saved_hotfix_home is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self._saved_hotfix_home
        if self._saved_home is None:
            os.environ.pop("TFC_HOME", None)
        else:
            os.environ["TFC_HOME"] = self._saved_home
        self._home.cleanup()
        self._repo.cleanup()

    def _engine(self):
        llm = ScriptedConversationLLM(CONVERSATION_SCRIPT + PLAN_SCRIPT, builder_edit=("RATE = 1", "RATE = 2"))
        return SessionEngine(
            _make_session(self._repo.name, llm),
            sessions_dir=os.path.join(self._home.name, "sessions"),
        )

    def _settings(self):
        with open(os.path.join(self._home.name, "settings.json"), "r", encoding="utf-8") as handle:
            return json.load(handle)

    def _switch_with(self, engine, name, folder_bin="/gen/bin/hotfix", home_bin=""):
        """Switch ``engine`` to ``name`` with the generation folder and home launcher stubbed.

        ``home_bin`` non-empty stands in for a session running inside a
        generation folder, whose way out is that folder's ``bin/hotfix-home``.
        """
        row = {"id": "hotfix-v7b", "bin": folder_bin, "pythonpath": "/gen/src"}
        with mock.patch("hotfix_harness.generations.ensure_generation_folder", return_value={"ok": True, "row": row}), \
                mock.patch("hotfix_harness.generations.home_launcher", return_value=home_bin):
            return engine.switch_harness(name)

    def test_switch_saves_session_pins_generation_and_emits_event(self):
        engine = self._engine()
        engine.run_turn_sync("What does calc.py do?")
        events = []
        engine.add_listener(events.append)

        target = _other_generation()

        result = self._switch_with(engine, target.upper())

        self.assertTrue(result["switched"])
        self.assertEqual(engine.pending_switch["id"], target)
        self.assertEqual(engine.pending_switch["bin"], "/gen/bin/hotfix")
        self.assertEqual(engine.pending_switch["session_id"], engine.session.session_id)
        self.assertEqual(self._settings()["default_harness"], target)
        self.assertEqual([e["type"] for e in events if e["type"] == "harness_switch"], ["harness_switch"])
        self.assertTrue(engine.list_sessions(), "the conversation must be saved so the target can resume it")

    def test_switch_from_inside_a_folder_goes_through_the_installed_hotfix(self):
        engine = self._engine()

        target = _other_generation()

        self._switch_with(engine, target, home_bin="/folder/bin/hotfix-home")

        self.assertEqual(engine.pending_switch["bin"], "/folder/bin/hotfix-home")
        self.assertEqual(self._settings()["default_harness"], target)

    def test_slash_command_lists_switches_and_rejects_unknown_builds(self):
        engine = self._engine()
        listing = engine.handle_slash("/harness")["output"]
        self.assertIn("*", listing)
        self.assertIn("Unknown", engine.handle_slash("/harness v99z")["output"].replace("Could not switch: ", ""))
        self.assertIn("Unknown", engine.handle_slash("/harness hfx-v99")["output"])
        self.assertIsNone(engine.pending_switch)

    def test_switching_to_the_running_build_is_a_noop_that_still_pins_it(self):
        active = [row for row in list_tfc_harnesses() if row["active"]]
        if not active:
            self.skipTest("this build is not discoverable under workspace projects/")
        engine = self._engine()
        result = engine.switch_harness(active[0]["id"])
        self.assertFalse(result["switched"])
        self.assertIsNone(engine.pending_switch)
        self.assertEqual(self._settings()["default_harness"], active[0]["id"])

    def test_latest_pins_the_default_generation(self):
        engine = self._engine()
        engine.switch_harness("latest")
        self.assertEqual(self._settings()["default_harness"], default_generation_id())


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self.home = self._home.name

    def tearDown(self):
        self._home.cleanup()

    def test_secrets_file_beats_environment(self):
        set_secret("DEMO_TEST_KEY_ONLY", "from-file", home_dir=self.home)
        env = {"DEMO_TEST_KEY_ONLY": "from-env"}
        value, source = resolve_secret_with_source("DEMO_TEST_KEY_ONLY", env=env, home_dir=self.home, check_keychain=False)
        self.assertEqual((value, source), ("from-file", "secrets.json"))
        clear_credential("DEMO_TEST_KEY_ONLY", home_dir=self.home)
        value, source = resolve_secret_with_source("DEMO_TEST_KEY_ONLY", env=env, home_dir=self.home, check_keychain=False)
        self.assertEqual((value, source), ("from-env", "environment"))

    def test_mcp_placeholders_become_slots_and_values_stay_hidden(self):
        doc = {"mcpServers": {"search": {"url": "https://x/mcp", "headers": {"Authorization": "Bearer ${MY_MCP_TOKEN}"}, "env": {"K": "$OTHER_TOKEN_ZZ"}}}}
        with open(os.path.join(self.home, "mcp.json"), "w", encoding="utf-8") as handle:
            json.dump(doc, handle)
        self.assertEqual(sorted(discover_mcp_slots(home_dir=self.home)), ["MY_MCP_TOKEN", "OTHER_TOKEN_ZZ"])

        save_credential("MY_MCP_TOKEN", "tok_super_secret_123456", home_dir=self.home)
        save_credential("CUSTOM_THING", "custom_value_abcdef123", home_dir=self.home)
        rows = {row["name"]: row for row in describe_credentials(home_dir=self.home, env={})}
        self.assertTrue(rows["MY_MCP_TOKEN"]["configured"])
        self.assertEqual(rows["MY_MCP_TOKEN"]["source"], "secrets.json")
        self.assertEqual(rows["MY_MCP_TOKEN"]["category"], "MCP servers")
        self.assertFalse(rows["OTHER_TOKEN_ZZ"]["configured"])
        self.assertEqual(rows["CUSTOM_THING"]["category"], "Custom")
        dumped = json.dumps(list(rows.values())) + credentials_help_text(home_dir=self.home)
        self.assertNotIn("tok_super_secret_123456", dumped)
        self.assertNotIn("custom_value_abcdef123", dumped)

    def test_save_rejects_bad_names_and_empty_values(self):
        with self.assertRaises(ValueError):
            save_credential("bad name!", "x", home_dir=self.home)
        with self.assertRaises(ValueError):
            save_credential("OK_NAME", "   ", home_dir=self.home)

    def test_secrets_file_is_mode_600(self):
        save_credential("BRAVE_API_KEY", "brave_value_123456", home_dir=self.home)
        mode = os.stat(os.path.join(self.home, "secrets.json")).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_web_search_provider_follows_configured_keys(self):
        # With no search key the tool reports none rather than silently choosing an
        # endpoint that returns no organic results, so the caller can ask for the key.
        self.assertEqual(pick_search_provider(home_dir=self.home, env={})["provider"], "none")
        set_secret("EXA_API_KEY", "exa_key", home_dir=self.home)
        self.assertEqual(pick_search_provider(home_dir=self.home, env={})["provider"], "exa")
        set_secret("GOOGLE_SEARCH_API_KEY", "g_key", home_dir=self.home)
        set_secret("GOOGLE_SEARCH_CX", "g_cx", home_dir=self.home)
        # Exa still outranks Google.
        self.assertEqual(pick_search_provider(home_dir=self.home, env={})["provider"], "exa")
        set_secret("BRAVE_API_KEY", "brave_key", home_dir=self.home)
        picked = pick_search_provider(home_dir=self.home, env={})
        self.assertEqual((picked["provider"], picked["api_key"]), ("brave", "brave_key"))
        self.assertEqual(get_secret("BRAVE_API_KEY", env={}, home_dir=self.home, check_keychain=False), "brave_key")


if __name__ == "__main__":
    unittest.main()
