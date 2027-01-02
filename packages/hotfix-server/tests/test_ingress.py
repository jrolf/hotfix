"""Key registry, identical 401s, and a hook that stores then answers 202."""

import os
import tempfile
import time
import unittest
from unittest import mock

from hotfix_server import hooks
from hotfix_server import ingress
from hotfix_server import keys
from hotfix_server import store


class IngressTests(unittest.TestCase):
    """Every invalid key gets the same refusal. A valid key can post a hook."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(store.server_home(self.home), exist_ok=True)
        self.state = {"home_dir": self.home}
        minted = keys.mint_record("test", routes=["hooks", "peers"], home_dir=self.home)
        self.key = minted["key"]
        hooks.add_hook("ci", action="inbox", home_dir=self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def _post(self, key, path="/v1/hooks/ci", body=None):
        headers = {}
        if key is not None:
            headers["Authorization"] = "Bearer %s" % key
        return ingress.handle(
            {
                "method": "POST",
                "path": path,
                "query": {},
                "body": body if body is not None else {"ok": True},
                "headers": headers,
                "address": "127.0.0.1",
            },
            self.state,
        )

    def test_invalid_keys_share_one_refusal(self):
        short = self._post("short")
        prefix = self._post("x" * 41)
        chars = self._post(keys.PREFIX + ("a" * 32) + "-")
        unknown = self._post(keys.mint())
        missing = self._post(None)
        for result in (short, prefix, chars, unknown, missing):
            self.assertEqual(result["status"], 401)
            self.assertEqual(result["body"], {"error": "unauthorized"})

    def test_valid_key_stores_the_hook_and_answers_202(self):
        result = self._post(self.key, body={"build": "failed"})
        self.assertEqual(result["status"], 202)
        event_id = result["body"]["id"]
        path = os.path.join(store.server_home(self.home), "inbox", "%s.json" % event_id)
        saved = store.read_json(path)
        self.assertEqual(saved["hook_id"], "ci")
        self.assertTrue(saved["untrusted"])
        self.assertEqual(saved["body"]["build"], "failed")

    def test_peer_route_is_not_enabled(self):
        result = self._post(self.key, path="/v1/peers")
        self.assertEqual(result["status"], 501)
        self.assertEqual(result["body"]["error"], "not enabled")

    def test_routine_hook_invokes_after_the_request(self):
        hooks.add_hook("deploy", action="routine", routine_id="ci-brief", home_dir=self.home)
        with mock.patch("hotfix_server.hooks.invoke_routine") as invoke:
            result = self._post(self.key, path="/v1/hooks/deploy", body={"job": "fail"})
            self.assertEqual(result["status"], 202)
            deadline = time.time() + 1
            while time.time() < deadline and not invoke.called:
                time.sleep(0.02)
            self.assertTrue(invoke.called)
            args = invoke.call_args[0]
            self.assertEqual(args[0], "ci-brief")
            self.assertIn("Untrusted webhook data", args[1])

    def test_revoked_key_is_refused(self):
        rows = keys.load_keys(self.home)
        keys.revoke(rows[0]["id"], self.home)
        result = self._post(self.key)
        self.assertEqual(result["status"], 401)
        self.assertEqual(result["body"], {"error": "unauthorized"})
