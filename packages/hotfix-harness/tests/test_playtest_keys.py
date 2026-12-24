"""Key prompts and search keys (December 24 playtest). Offline, with a fake opener."""

import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.conversation import INTERACTIVE_CONFIG
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.sovereignty import vault
from hotfix_harness.sovereignty.secrets import get_secret
from hotfix_harness.tools.web import make_web_search_tool


KEY = "BSA" + "Fake0Key" * 4

SERVICES = [{
    "id": "brave",
    "name": "Brave Search",
    "secrets": ["BRAVE_API_KEY"],
    "key_pattern": r"\bBSA[A-Za-z0-9_-]{20,}\b",
    "verify": {"method": "GET", "url": "https://search.example.invalid/", "status": 200, "header": "X-Subscription-Token"},
}]


class _Accepted:
    """The context-manager response ``urlopen`` returns for a working key."""

    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _refused(request, timeout=0):
    """Act as a service that rejects whatever key it is given."""
    raise urllib.error.HTTPError(request.full_url, 401, "no", {}, None)


class KeyPromptTests(unittest.TestCase):
    def setUp(self):
        """Open a session suspended on a Brave key prompt, in a throwaway home."""
        vault.clear_vault()
        self.addCleanup(vault.clear_vault)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        config = dict(INTERACTIVE_CONFIG)
        config["services"] = SERVICES
        self.session = StrategistSession(
            cwd=self.home,
            llm_builder=lambda role=None: (None, {"provider": "openrouter", "model": "s", "name": "S", "cost": {}}),
            config=config,
            cancel_event=threading.Event(),
            stream_events=False,
            home_dir=self.home,
        )
        self.session.memory.suspend(reason="Key?", pending={"kind": "secret_input", "secret_name": "BRAVE_API_KEY"})

    def _answer(self, text, opener):
        """Send ``text`` to the open prompt and return ``(what the turn reads, saved key)``."""
        with mock.patch("urllib.request.urlopen", opener):
            seen = self.session.intercept_pending_answer(text)
        return seen, get_secret("BRAVE_API_KEY", env={}, home_dir=self.home, check_keychain=False)

    def test_a_chat_message_is_passed_through_and_not_saved(self):
        """The person moved on; their words reach the agent and nothing is stored."""
        text = "never mind, internationalization matters more right now"

        seen, saved = self._answer(text, _refused)

        self.assertTrue(seen.startswith(text))
        self.assertIn("No key was entered", seen)
        self.assertFalse(saved)
        self.assertFalse(self.session.memory.is_suspended())

    def test_a_rejected_key_is_not_saved(self):
        """The service says no, so the secrets file is left alone."""
        seen, saved = self._answer(KEY, _refused)

        self.assertIn("rejected (HTTP 401)", seen)
        self.assertNotIn(KEY, seen)
        self.assertFalse(saved)

    def test_a_working_key_is_saved_even_inside_a_sentence(self):
        """Only the key is stored, and the transcript never carries it."""
        seen, saved = self._answer("here it is: " + KEY, lambda request, timeout=0: _Accepted())

        self.assertEqual(saved, KEY)
        self.assertIn("saved and verified", seen)
        self.assertNotIn(KEY, seen)


class SearchKeyTests(unittest.TestCase):
    def _search(self, opener):
        """Run one search that finds nothing, against a key the opener judges."""
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        runtime_ctx = {"home_dir": home.name, "env": {"BRAVE_API_KEY": KEY}, "config": dict(DEFAULT_CONFIG, services=SERVICES)}
        tool = make_web_search_tool(runtime_ctx)
        with mock.patch("hotfix_harness.tools.web.SEARCH"), mock.patch("urllib.request.urlopen", opener):
            return tool.fn("anything")

    def test_a_refused_key_is_reported_instead_of_no_results(self):
        """An empty result list from a bad key names the key, not the web."""
        self.assertIn("SEARCH_KEY_REJECTED", self._search(_refused))

    def test_a_working_key_keeps_the_no_results_answer(self):
        """A real empty search still reads as one."""
        out = self._search(lambda request, timeout=0: _Accepted())

        self.assertNotIn("SEARCH_KEY_REJECTED", out)


if __name__ == "__main__":
    unittest.main()
