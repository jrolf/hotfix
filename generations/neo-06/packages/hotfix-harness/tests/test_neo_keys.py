"""Keys: pasted, typed, stored in files, and sent to services, without the model seeing one."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from hotfix_harness.extras import keys
from hotfix_harness.session_factory import build_session
from hotfix_harness.sovereignty import vault
from hotfix_harness.sovereignty.redact import clear_redactions

from tests.neo_fixtures import ScriptedChat, builder_for, make_workspace, remove_workspace, reply


KEY = "ghp_" + "Ab12" * 9
SERVICES = [{
    "id": "github",
    "name": "GitHub",
    "secrets": ["GITHUB_TOKEN"],
    "key_pattern": "\\bghp_[A-Za-z0-9]{36}\\b",
    "hosts": ["api.github.com"],
    "verify": {"method": "GET", "url": "https://api.github.com/user", "header": "Authorization", "scheme": "Bearer"},
}]


class _Response:
    """A minimal ``urlopen`` response."""

    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit=None):
        return b'{"login": "someone"}'


class KeyTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({".env": "GITHUB_TOKEN=%s\n" % KEY})
        self.home = tempfile.mkdtemp(prefix="neo-test-home-")
        vault.clear_vault()
        clear_redactions()

    def tearDown(self):
        vault.clear_vault()
        clear_redactions()
        remove_workspace(self.root)
        shutil.rmtree(self.home, ignore_errors=True)

    def _session(self, script):
        chat = ScriptedChat(script)
        config = {"profile": "interactive", "neo_profile": "neo-06", "services": [dict(row) for row in SERVICES]}
        session = build_session(self.root, config, home_dir=self.home)
        session.llm_builder = builder_for(chat)
        self.addCleanup(session.close)
        return session, chat

    def test_manifest_C2_keys_in_files_and_output_are_hidden(self):
        script = [
            reply(calls=[("file_read", {"path": ".env"})]),
            reply(calls=[("shell", {"command": "cat .env"})]),
            reply("done"),
        ]
        session, chat = self._session(script)
        session.run_turn("check the env file")
        self.assertNotIn(KEY, str(chat.requests))
        self.assertIn("hfx-secret-", str(chat.requests[-1]["messages"]))

    def test_editing_a_file_with_a_hidden_key_keeps_the_real_value(self):
        ref = vault.vault_put(KEY, "github")
        args = {"path": ".env", "old": "GITHUB_TOKEN=%s" % ref, "new": "TOKEN=%s" % ref}
        self.assertEqual(keys.before_tool("file_edit", args), "")
        self.assertEqual(args["new"], "TOKEN=%s" % KEY)
        self.assertIn("cannot be used", keys.before_tool("shell", {"command": "echo %s" % ref}))

    def test_manifest_C3_typed_key_is_saved_and_never_reaches_memory(self):
        script = [reply(calls=[("request_secret", {"name": "GITHUB_TOKEN"})]), reply("Saved.")]
        session, chat = self._session(script)
        first = session.run_turn("connect github")
        self.assertTrue(first["suspended"])
        with mock.patch("urllib.request.urlopen", return_value=_Response()):
            session.run_turn(KEY)
        self.assertNotIn(KEY, str(chat.requests))
        self.assertNotIn(KEY, session.memory.to_json())
        with open(os.path.join(self.home, "secrets.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["GITHUB_TOKEN"], KEY)

    def test_service_request_asks_before_a_write_and_never_shows_the_key(self):
        session, _chat = self._session([])
        owner = {"agent": {"depth": 0}}
        args = {"service": "github", "method": "DELETE", "path": "/repos/a/b"}
        sent = []

        def _opener(request, timeout=0):
            sent.append(request)
            return _Response()

        first = keys.service_request(session, owner, args, opener=_opener)
        self.assertTrue(first["suspend"])
        self.assertEqual(sent, [])
        keys.resume_service_write(session, session.memory.get_suspension()["pending"], "Allow")
        with mock.patch.object(keys, "get_secret", return_value=KEY):
            result = keys.service_request(session, owner, args, opener=_opener)
        self.assertEqual(sent[0].get_header("Authorization"), "Bearer " + KEY)
        self.assertNotIn(KEY, result)
        refused = keys.service_request(session, owner, {"service": "github", "path": "https://evil.example/x"})
        self.assertIn("not listed", refused)

    def test_broad_key_shapes_leave_long_identifiers_alone(self):
        patterns = keys.secret_patterns()
        text = "the api key lives in config_loader_settings_module"
        self.assertEqual(vault.mask_text(text, patterns)[0], text)


if __name__ == "__main__":
    unittest.main()
